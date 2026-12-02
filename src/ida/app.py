"""FastAPI application.

`GET /` renders the cohort table, `GET /api/cohorts` serves the same filtered
cohorts as JSON, `/health` is the liveness signal. The cohort data is loaded
lazily on the first request and only a successful result is kept in the
module-level cache (see the data access contract of spec 001).
"""

from __future__ import annotations

import logging
import mimetypes
import os
from dataclasses import asdict
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ida import __version__
from ida.api_v2 import _snapshot as _verified_v2_snapshot
from ida.api_v2 import router as api_v2_router
from ida.data import (
    PAGE_SIZE,
    DataFormatError,
    MissingColumnError,
    filter_cohorts,
    load_cohorts,
    paginate,
)
from ida.data_v2 import DataSnapshotError, encode_json
from ida.models import Cohort
from ida.overview import (
    ADA_BINS,
    GAP_LABELS,
    MISSING,
    RESET_URL,
    STATE_LABELS,
    build_payload,
    facet_vocabulary,
    parse_structure,
    resolve_query,
)
from ida.overview import RULE_LABEL as OVERVIEW_RULE_LABEL
from ida.overview import InvalidFiltersError as OverviewInvalidFiltersError

logger = logging.getLogger(__name__)

#: Templates are found relative to `src/ida/`, not the working directory.
TEMPLATE_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

DEFAULT_DATA_DIR = "data/idc"
DATA_FILE_NAME = "clinical_trials.csv"

#: Path of the JSON interface; its 503 body is JSON, not an HTML page.
API_PATH = "/api/cohorts"

#: The dash for a missing value (U+2013), never `0`, `None` or `nan`.
DASH = "\u2013"

#: No interactive API documentation: `/docs` and `/redoc` would be HTML pages
#: without the footer and context notice that every page must carry, so both
#: routes and the Swagger OAuth redirect are disabled. `/openapi.json` remains.
app = FastAPI(
    title="Immunogenicity Explorer",
    version=__version__,
    docs_url=None,
    redoc_url=None,
    swagger_ui_oauth2_redirect_url=None,
)

#: Successful load result, kept for the lifetime of the process.
_cohorts_cache: list[Cohort] | None = None

#: The font container type is not known to every Python the application runs
#: on (the production image's Python 3.13 reports `application/octet-stream`),
#: so register it explicitly. Spec 003 AC7 requires the stylesheet's faces to
#: be served as `font/woff2` from the installed package.
mimetypes.add_type("font/woff2", ".woff2")

#: One mount for the checked-in package assets, served from the installed
#: `ida/static/` directory. `html=False` disables the directory HTML fallback, so
#: a missing asset stays a 404 instead of becoming an index page.
app.mount(
    "/assets",
    StaticFiles(directory=Path(__file__).parent / "static", html=False),
    name="assets",
)

#: Read-only v2 routes; they must not change v1, the HTML pages or `/health`.
app.include_router(api_v2_router)


class DataUnavailableError(RuntimeError):
    """Raised when the cohort data cannot be loaded."""


def reset_cohorts_cache() -> None:
    """Empty the cohort cache; tests call it so every test starts fresh."""
    global _cohorts_cache
    _cohorts_cache = None


def _log_load_failure(error: Exception) -> None:
    """Log the exception type; its message only for the two safe error types.

    `MissingColumnError` and `DataFormatError` messages hold nothing but a
    column name and a row identifier. Every other message could contain row
    data, so only the type is logged.
    """
    if isinstance(error, (MissingColumnError, DataFormatError)):
        logger.error("Loading cohort data failed: %s: %s", type(error).__name__, error)
    else:
        logger.error("Loading cohort data failed: %s", type(error).__name__)


def get_cohorts() -> list[Cohort]:
    """Return the cohorts with a measured ADA value, loading them on first use.

    The file is `<IDA_DATA_DIR>/clinical_trials.csv`, with `IDA_DATA_DIR`
    defaulting to `data/idc`. Nothing is read at import time, and a failed load
    is not cached: the next request tries again.
    """
    global _cohorts_cache
    if _cohorts_cache is None:
        data_dir = Path(os.environ.get("IDA_DATA_DIR", DEFAULT_DATA_DIR))
        try:
            cohorts = load_cohorts(data_dir / DATA_FILE_NAME)
        except Exception as error:  # noqa: BLE001 - any load failure means 503
            _log_load_failure(error)
            raise DataUnavailableError("The cohort data is not available.") from error
        _cohorts_cache = cohorts
    return _cohorts_cache


def _or_dash(value: object) -> str:
    """Render a text cell; a missing value is the dash."""
    return DASH if value is None else str(value)


def _format_count(value: int | float | None) -> str:
    """Render a count: whole values as integers, non-whole ones with one decimal."""
    if value is None:
        return DASH
    if isinstance(value, float):
        return format(value, ".1f")
    return str(value)


def _format_rate(value: float | None) -> str:
    """Render an ADA rate in percent with one decimal, or the dash if missing."""
    return DASH if value is None else format(value, ".1f")


templates.env.filters["dash"] = _or_dash
templates.env.filters["count"] = _format_count
templates.env.filters["rate"] = _format_rate


def _format_fixed2(value: object) -> str:
    """Render an overview number to two decimal places, or an explicit dash."""
    return DASH if value is None else format(value, ".2f")


templates.env.filters["fixed2"] = _format_fixed2


@app.exception_handler(DataUnavailableError)
def data_unavailable(request: Request, exc: DataUnavailableError) -> Response:
    """Answer 503 for unavailable data.

    The JSON interface gets the object `{"detail": "Data not available"}`;
    `/` gets an HTML page that carries footer and context notice. A JSON
    response is not a page and carries neither.
    """
    if request.url.path == API_PATH:
        return JSONResponse({"detail": "Data not available"}, status_code=503)
    return templates.TemplateResponse(
        request,
        "base.html",
        {"message": "Data not available"},
        status_code=503,
    )


def _navigation_query(filters: dict[str, str], destination: int) -> str:
    """Build a navigation link's query string from non-empty filters plus the page.

    `urlencode` keeps values with spaces, `&` or `#` intact; blank filters are
    left out, so only the page changes between the links.
    """
    params = {name: value for name, value in filters.items() if value}
    params["page"] = destination
    return "?" + urlencode(params)


@app.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    cohorts: Annotated[list[Cohort], Depends(get_cohorts)],
    inn: str = "",
    indication: str = "",
    route: str = "",
    page: int = Query(1, ge=1),
) -> HTMLResponse:
    """Render one page of the filtered cohort table."""
    filters = {
        "inn": inn.strip(),
        "indication": indication.strip(),
        "route": route.strip(),
    }
    filtered = filter_cohorts(cohorts, inn=inn, indication=indication, route=route)
    result = paginate(filtered, page)
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "page": result,
            "filters": filters,
            "previous_url": _navigation_query(filters, page - 1) if page > 1 else None,
            "next_url": (
                _navigation_query(filters, page + 1) if page * PAGE_SIZE < result.total else None
            ),
        },
    )


@app.get(API_PATH)
def cohorts_json(
    cohorts: Annotated[list[Cohort], Depends(get_cohorts)],
    inn: str = "",
    indication: str = "",
    route: str = "",
    page: int = Query(1, ge=1),
) -> dict[str, object]:
    """Serve one page of the filtered cohorts as JSON.

    Same filter rules and pages as `/`, but the numbers are served as loaded,
    without the HTML rounding, and every missing value is `null`. `page_size`
    is always the fixed `PAGE_SIZE`: it is not a parameter of this endpoint, so
    a client-supplied value cannot change it.
    """
    filtered = filter_cohorts(cohorts, inn=inn, indication=indication, route=route)
    result = paginate(filtered, page)
    return {
        "total": result.total,
        "page": result.page,
        "page_size": result.page_size,
        "items": [asdict(cohort) for cohort in result.items],
    }


@app.get("/overview", response_class=HTMLResponse)
def overview_page(request: Request) -> Response:
    """Render the native overview; never a partial result when the source fails."""
    try:
        raw = parse_structure(request.query_params.multi_items())
    except OverviewInvalidFiltersError as error:
        return _overview_invalid(request, error)
    try:
        snapshot = _verified_v2_snapshot()
    except DataSnapshotError as error:
        logger.error("Overview snapshot unavailable: %s", type(error).__name__)
        return _overview_unavailable(request)
    try:
        filters = resolve_query(raw, snapshot)
    except OverviewInvalidFiltersError as error:
        return _overview_invalid(request, error)

    payload = build_payload(snapshot, filters)
    return templates.TemplateResponse(
        request,
        "overview.html",
        {
            "overview": payload,
            "filters": filters.params,
            "options": _overview_options(facet_vocabulary(snapshot)),
            "rule_label": OVERVIEW_RULE_LABEL,
            "gap_labels": GAP_LABELS,
            "state_labels": STATE_LABELS,
        },
    )


@app.get("/overview/data")
def overview_data(request: Request) -> Response:
    """Serve the data-only overview projection built by the same service."""
    try:
        raw = parse_structure(request.query_params.multi_items())
    except OverviewInvalidFiltersError as error:
        return JSONResponse({"error": "invalid_filters", "fields": error.fields}, status_code=422)
    try:
        snapshot = _verified_v2_snapshot()
    except DataSnapshotError as error:
        logger.error("Overview snapshot unavailable: %s", type(error).__name__)
        return JSONResponse({"error": "overview_unavailable"}, status_code=503)
    try:
        filters = resolve_query(raw, snapshot)
    except OverviewInvalidFiltersError as error:
        return JSONResponse({"error": "invalid_filters", "fields": error.fields}, status_code=422)

    return Response(
        content=encode_json(build_payload(snapshot, filters)),
        media_type="application/json",
    )


def _overview_invalid(request: Request, error: OverviewInvalidFiltersError) -> Response:
    """The recognized 422, with the offending field names and no raw values."""
    return templates.TemplateResponse(
        request,
        "overview.html",
        {"invalid_fields": error.fields},
        status_code=422,
    )


def _overview_unavailable(request: Request) -> Response:
    """The unavailable state with a same-query Retry link and no internals."""
    query = request.url.query
    retry_url = RESET_URL + (f"?{query}" if query else "")
    return templates.TemplateResponse(
        request,
        "overview.html",
        {"unavailable": True, "retry_url": retry_url},
        status_code=503,
    )


def _overview_options(vocabulary: dict[str, list[str]]) -> dict[str, list[tuple[str, str]]]:
    """Labeled native control options built from the unfiltered vocabulary."""
    options: dict[str, list[tuple[str, str]]] = {}
    for facet in ("indication", "route", "modality", "species", "randomized", "year"):
        values = sorted(value for value in vocabulary[facet] if value != MISSING)
        entries = [("", "All")]
        entries.extend((value, value) for value in values)
        if MISSING in vocabulary[facet]:
            entries.append((MISSING, "Unknown year" if facet == "year" else "Not reported"))
        options[facet] = entries
    options["ada_bin"] = [("", "All")] + [(value, value) for value in ADA_BINS]
    options["has_assay"] = [("", "All"), ("1", "Has description"), ("0", "No description")]
    options["hide_small"] = [("", "Show all"), ("1", "Hide small cohorts")]
    return options


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness signal for operations and acceptance tests."""
    return {"status": "ok", "version": __version__}
