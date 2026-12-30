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
import re
from dataclasses import asdict
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qsl, urlencode

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ida import __version__
from ida.api_v2 import _accept_encoding, _accepts_gzip, _etag, _gzip, _if_none_match_matches
from ida.api_v2 import _snapshot as _verified_v2_snapshot
from ida.api_v2 import router as api_v2_router
from ida.data import (
    PAGE_SIZE,
    CohortPresentation,
    CohortTable,
    DataFormatError,
    MissingColumnError,
    filter_cohorts,
    load_cohorts,
    paginate,
    sort_cohorts_for_html,
)
from ida.data_v2 import DataSnapshotError, Snapshot, encode_json
from ida.models import Cohort
from ida.overview import InvalidFiltersError as OverviewInvalidFiltersError
from ida.overview import (
    InvalidObservationRequestError,
    OverviewBundleError,
    build_observation_payload,
    build_payload,
    overview_bundle,
    parse_observation_query,
    parse_structure,
    resolve_query,
)
from ida.therapeutics import (
    FOCUS_PARAMS,
    IdentityIndex,
    InvalidDetailFilters,
    PublishedAggregates,
    PublishedAggregatesError,
    build_identity_index,
    build_therapeutic_data,
    detail_controls,
    detail_focus,
    detail_state,
    load_published_aggregates,
    parse_detail_query,
    parse_focus,
    selected_rows,
)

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


def _format_context(value: str | None) -> str:
    """Render a presentation-context value; absence is explicit, never a zero.

    Nonblank text is kept exactly as read, including its leading or trailing
    whitespace; only absent or whitespace-only input becomes `Missing`.
    """
    if value is None or not value.strip():
        return "Missing"
    return value


templates.env.filters["dash"] = _or_dash
templates.env.filters["count"] = _format_count
templates.env.filters["rate"] = _format_rate
templates.env.filters["context"] = _format_context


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


def _identity_index_or_none() -> IdentityIndex | None:
    """Return the shared identity index, or none when the snapshot is unavailable.

    The cohort table keeps its existing destination and query semantics: a
    missing or failed E snapshot only removes the optional evidence links; it
    never changes the root status.
    """
    try:
        snapshot = _verified_v2_snapshot()
    except DataSnapshotError as error:
        logger.error("Therapeutic identity unavailable: %s", type(error).__name__)
        return None
    return build_identity_index(snapshot)


def _inn_evidence_links(cohorts: list[Cohort]) -> dict[str, str]:
    """Map each rendered INN to its canonical evidence URL, when one exists."""
    index = _identity_index_or_none()
    if index is None:
        return {}
    links: dict[str, str] = {}
    for cohort in cohorts:
        href = index.href_for_inn(cohort.inn_name)
        if href is not None and cohort.inn_name is not None:
            links[cohort.inn_name] = href
    return links


def _therapeutic_link_context() -> dict[str, str]:
    """The bounded INN-to-evidence map embedded in the overview shell.

    It is the same authoritative resolver output the cohort table uses: one
    canonical same-origin URL per linkable assessed INN, no label variants and no
    overview wire field. An unavailable snapshot only removes the optional links;
    the shell still renders and the dashboard's own error path is unchanged.
    """
    index = _identity_index_or_none()
    if index is None:
        return {}
    return {entry.inn: entry.href for entry in index.entries}


def _therapeutic_snapshot() -> tuple[Snapshot | None, JSONResponse | None]:
    """Load the shared verified snapshot; a failure is the route's 503 JSON."""
    try:
        return _verified_v2_snapshot(), None
    except DataSnapshotError as error:
        logger.error("Therapeutic snapshot unavailable: %s", type(error).__name__)
        return None, _overview_error(503, "therapeutic_evidence_unavailable")


def _published_aggregates(snapshot: Snapshot) -> PublishedAggregates | None:
    """Load E8's separately declared input; any failure is E8-local only.

    The digest pins the source commit and successful verification is memoized.
    A missing file, wrong digest or structural failure returns none so the E
    page stays usable and shows only `Published IDC aggregates unavailable`.
    """
    try:
        data_dir = Path(os.environ.get("IDA_DATA_DIR", DEFAULT_DATA_DIR))
        return load_published_aggregates(snapshot, data_dir)
    except (PublishedAggregatesError, OSError) as error:
        logger.error("Published IDC aggregates unavailable: %s", type(error).__name__)
        return None


def _same_origin_with_query(request: Request) -> str:
    """The current same-origin path plus its raw query, for a Retry link.

    Relative to the request path, so it can never leave the origin. The raw
    query is carried only in the link target (HTML-escaped by Jinja) so the
    user's requested state is recovered; the page never renders it as text.
    """
    query = request.url.query
    return f"{request.url.path}?{query}" if query else request.url.path


def _therapeutic_recovery(
    request: Request,
    message: str,
    href: str,
    label: str,
    status_code: int,
    recovery_id: str = "recovery-link",
    invalid_fields: list[str] | None = None,
) -> Response:
    """Render one HTML error page with an accessible, named recovery action."""
    return templates.TemplateResponse(
        request,
        "base.html",
        {
            "message": message,
            "recovery_url": href,
            "recovery_label": label,
            "recovery_id": recovery_id,
            "invalid_fields": invalid_fields or [],
        },
        status_code=status_code,
    )


@app.get("/therapeutics", response_class=HTMLResponse)
def therapeutics_directory(request: Request, q: str = "") -> Response:
    """Render the server-owned directory ordered by exact INN.

    Search is a trimmed case-folded substring over INN and assessed trade
    names. The excluded diagnostics are independent of the query; excluded
    INNs are listed as text because they have no unambiguous canonical URL.
    """
    # A native search form submits its field even when it is blank. Canonicalise
    # a blank or whitespace-only `q` away so the address bar and shared links
    # describe only a real search, and the bare directory stays bookmarkable.
    raw_values = request.query_params.getlist("q")
    if raw_values and all(value.strip() == "" for value in raw_values):
        return RedirectResponse("/therapeutics", status_code=303)
    snapshot, error = _therapeutic_snapshot()
    if error is not None or snapshot is None:
        return _therapeutic_recovery(
            request,
            "The therapeutic directory is not available.",
            _same_origin_with_query(request),
            "Retry",
            503,
        )
    index = build_identity_index(snapshot)
    return templates.TemplateResponse(
        request,
        "therapeutics_index.html",
        {
            "q": q.strip(),
            "results": index.search(q),
            "diagnostics": index.diagnostics,
            "excluded": index.excluded,
        },
    )


@app.get("/therapeutics/{slug}/data")
def therapeutic_data(request: Request, slug: str) -> Response:
    """Serve the complete frozen `view_version: 1` data-only contract.

    A valid ready or empty request is answered with the full aggregation the
    native page renders; filters are validated and canonical, focus is a
    transient selection, and a snapshot failure, unknown slug or invalid filter
    keeps its exact typed body. No partial success body exists.
    """
    snapshot, error = _therapeutic_snapshot()
    if error is not None or snapshot is None:
        return (
            error if error is not None else _overview_error(503, "therapeutic_evidence_unavailable")
        )
    entry = build_identity_index(snapshot).resolve_slug(slug)
    if entry is None:
        return _overview_error(404, "unknown_therapeutic")
    try:
        filters = parse_detail_query(request.query_params.multi_items(), entry, snapshot)
        focus = parse_focus(request.query_params.multi_items(), entry, snapshot)
    except InvalidDetailFilters as invalid:
        return _overview_error(422, "invalid_filters", fields=invalid.fields)
    payload = build_therapeutic_data(
        entry,
        snapshot,
        filters,
        focus,
        _published_aggregates(snapshot),
    )
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


#: Native form transport fields: they describe the state the form was rendered
#: from and are never canonical filters. A POST whose submitted state equals
#: this marker is a no-op and answers 204, so the browser keeps the current
#: document, URL and history entry instead of pushing a duplicate one.
FORM_STATE_PARAMS: tuple[str, ...] = ("applied", "focus_applied_kind", "focus_applied_value")

#: The native general year-range helper fields. They are form transport only:
#: they are folded into one frozen `focus_kind=year`/`focus_value=FROM..TO`
#: pair before validation and never become scientific filters.
RANGE_FORM_PARAMS: tuple[str, ...] = ("focus_year_from", "focus_year_to")


def _form_state(pairs: list[tuple[str, str]], name: str) -> str | None:
    """Return the single value of one transient form field, empty included."""
    values = [value for key, value in pairs if key == name]
    return values[0] if len(values) == 1 else None


@app.get("/therapeutics/{slug}", response_class=HTMLResponse)
def therapeutic_detail(request: Request, slug: str) -> Response:
    """Render the identity state of one canonical therapeutic detail page."""
    pairs = [(str(key), str(value)) for key, value in request.query_params.multi_items()]
    return _therapeutic_detail(request, slug, pairs)


@app.post("/therapeutics/{slug}", response_class=HTMLResponse)
async def therapeutic_detail_submit(request: Request, slug: str) -> Response:
    """Apply one native form submission without leaving a duplicate history entry."""
    body = await request.body()
    pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True)
    return _therapeutic_detail(request, slug, pairs)


def _therapeutic_detail(request: Request, slug: str, pairs: list[tuple[str, str]]) -> Response:
    """Render or canonicalise one detail request from query or form fields."""
    snapshot, error = _therapeutic_snapshot()
    if error is not None or snapshot is None:
        return _therapeutic_recovery(
            request,
            "The therapeutic evidence is not available.",
            _same_origin_with_query(request),
            "Retry",
            503,
        )
    entry = build_identity_index(snapshot).resolve_slug(slug)
    if entry is None:
        return _therapeutic_recovery(
            request,
            "Unknown therapeutic.",
            "/therapeutics",
            "Back to the therapeutic directory",
            404,
        )
    # The POST transport fields describe the state the form was rendered from.
    # A POST always strips them (they are never canonical filters); a GET must
    # keep them so the frozen public grammar sees them as the unknown keys they
    # are, exactly like the range helpers below. Stripping them on GET would let
    # a shared link bypass validation, or even clear focus, on the HTML route
    # while the JSON route rejects the identical query.
    state_pairs = [
        (key, value)
        for key, value in pairs
        if request.method != "POST" or key not in FORM_STATE_PARAMS
    ]
    # The general year-range helper is POST transport only: a GET carrying one
    # keeps the frozen public grammar, where the key is unknown and rejected by
    # `parse_detail_query` like any other unaccepted query field.
    range_helpers = [key for key, _ in state_pairs if key in RANGE_FORM_PARAMS]
    if range_helpers and request.method == "POST":
        repeated = sorted({key for key in range_helpers if range_helpers.count(key) > 1})
        focus_fields = sorted({key for key, _ in state_pairs if key in FOCUS_PARAMS})
        # The range form itself carries one `focus_kind=year`. Any other focus
        # field alongside the helper is ambiguous: reject it by name instead of
        # deleting or overriding the submitted focus state.
        allowed = [value for key, value in state_pairs if key == "focus_kind"] == [
            "year"
        ] and "focus_value" not in focus_fields
        conflicting = [] if allowed else focus_fields
        invalid = sorted(set(repeated) | set(conflicting))
        if invalid:
            return _therapeutic_recovery(
                request,
                "The filters are not valid.",
                entry.href,
                "Reset",
                422,
                recovery_id="therapeutic-reset",
                invalid_fields=invalid,
            )
        range_from = _form_state(state_pairs, "focus_year_from")
        range_to = _form_state(state_pairs, "focus_year_to")
        # Fold one unambiguous pair into the frozen focus grammar, then let the
        # existing validation decide.
        state_pairs = [
            (key, value)
            for key, value in state_pairs
            if key not in RANGE_FORM_PARAMS and key not in FOCUS_PARAMS
        ]
        state_pairs.append(("focus_kind", "year"))
        state_pairs.append(("focus_value", f"{range_from or ''}..{range_to or ''}"))
    try:
        filters = parse_detail_query(state_pairs, entry, snapshot)
        focus = parse_focus(state_pairs, entry, snapshot)
    except InvalidDetailFilters as invalid:
        return _therapeutic_recovery(
            request,
            "The filters are not valid.",
            entry.href,
            "Reset",
            422,
            recovery_id="therapeutic-reset",
            invalid_fields=invalid.fields,
        )
    canonical = filters.as_query()
    applied = _form_state(pairs, "applied")
    applied_focus = None
    applied_kind = _form_state(pairs, "focus_applied_kind")
    applied_value = _form_state(pairs, "focus_applied_value")
    if applied_kind is not None and applied_value is not None:
        applied_focus = {"kind": applied_kind, "value": applied_value}

    def canonical_target() -> str:
        query = urlencode(canonical)
        return entry.href + ("?" + query if query else "")

    # Reactivating the focus token the form was rendered from clears it.
    if focus is not None and applied_focus == focus:
        return RedirectResponse(canonical_target(), status_code=303)
    # An unchanged native Apply leaves the document, URL, focus and history
    # untouched. The marker is rendered from the page's own canonical state, so
    # only a submission that really restates that state answers 204.
    if (
        request.method == "POST"
        and applied is not None
        and applied == urlencode(canonical)
        and focus is None
        and applied_focus is None
    ):
        return Response(status_code=204)
    if request.method == "POST":
        # A committed form change uses post/redirect/get, so the visited entry
        # is the canonical GET state and Back/Forward re-request exactly it.
        redirect_state = dict(canonical)
        if focus is not None:
            redirect_state["focus_kind"] = focus["kind"]
            redirect_state["focus_value"] = focus["value"]
        query = urlencode(redirect_state)
        return RedirectResponse(entry.href + ("?" + query if query else ""), status_code=303)
    # A native GET form submits every field, including blank defaults. Send the
    # request to the canonical omitted-default URL so the address bar and any
    # shared link describe only permitted active state. The transient focus
    # pair is preserved on that redirect but never enters the canonical query.
    incoming: dict[str, str] = {}
    needs_redirect = False
    for key, value in state_pairs:
        if key in FOCUS_PARAMS:
            continue
        if value == "":
            needs_redirect = True
        else:
            incoming[key] = value
    if incoming != canonical:
        needs_redirect = True
    if needs_redirect:
        redirect_state = dict(canonical)
        if focus is not None:
            redirect_state["focus_kind"] = focus["kind"]
            redirect_state["focus_value"] = focus["value"]
        query = urlencode(redirect_state)
        target = entry.href + ("?" + query if query else "")
        return RedirectResponse(target, status_code=303)
    rows = selected_rows(snapshot, entry, filters)
    focus_view = detail_focus(entry, snapshot, filters, focus)
    focus_refs: set[int] = set()
    if focus_view["selected"] is not None:
        kind = focus_view["selected"]["kind"]
        value = focus_view["selected"]["value"]
        for item in focus_view["entries"]:
            if item["kind"] != kind:
                continue
            if kind == "year":
                low, high = (int(part) for part in value.split(".."))
                if low <= int(item["value"]) <= high:
                    focus_refs.update(item["observations"])
            elif item["value"] == value:
                focus_refs.update(item["observations"])
    return templates.TemplateResponse(
        request,
        "therapeutics_detail.html",
        {
            "entry": entry,
            "filters": filters,
            "controls": detail_controls(entry, snapshot, filters, _published_aggregates(snapshot)),
            "state": detail_state(rows),
            "exploratory": filters.has_active_filters,
            "focus": focus_view,
            "focus_refs": focus_refs,
            "dataset_version": snapshot.dataset_version,
        },
    )


#: ASCII C0 controls and DEL are never valid in a redirect `Location`; if the
#: HTTP layer passes them through the raw query, answer 400 without a header.
_CONTROL_QUERY_BYTES = frozenset({*range(0x00, 0x20), 0x7F})


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> Response:
    """Serve Home for a bare root, or redirect a legacy query to `/cohorts`.

    A request that reaches the application with an empty query (including a
    trailing bare `?`) renders the static Home page and never loads cohort data.
    Any nonempty query is transported unchanged to the canonical cohort URL in
    one 307 hop: the raw query octets follow `/cohorts?`, no scheme, authority
    or fragment is added, and the query is never parsed, rebuilt or validated
    here. A literal ASCII control or DEL byte that reaches the application is a
    transport error (400) with no `Location`; percent-encoded forms pass intact.
    """
    raw = request.scope.get("query_string", b"")
    if raw:
        if any(byte in _CONTROL_QUERY_BYTES for byte in raw):
            return Response(status_code=400)
        return Response(
            status_code=307,
            headers={"location": "/cohorts?" + raw.decode("latin-1")},
        )
    return templates.TemplateResponse(request, "home.html", {})


def _presentations_by_identity(cohorts: list[Cohort]) -> dict[int, CohortPresentation]:
    """Map each loaded cohort object to its private presentation context.

    The projection is aligned by object identity, not by value, so two records
    with identical displayed values still keep their own ordinal and details.
    A plain cohort list without a projection yields an empty map.
    """
    if not isinstance(cohorts, CohortTable):
        return {}
    return {
        id(cohort): presentation
        for cohort, presentation in zip(cohorts, cohorts.presentations, strict=True)
    }


def _distinct_values(cohorts: list[Cohort], attribute: str) -> list[str]:
    """Return the sorted distinct nonblank values of one field, in full.

    The filter offers come from the whole measured set, never from the current
    page or the current selection.
    """
    values = {
        getattr(cohort, attribute).strip()
        for cohort in cohorts
        if getattr(cohort, attribute) is not None and getattr(cohort, attribute).strip()
    }
    return sorted(values)


def _select_options(cohorts: list[Cohort], attribute: str, selected: str) -> list[dict[str, str]]:
    """Return the native options of one select, plus a legacy direct value.

    A trimmed direct URL value that is not one of the measured offers stays
    selected as an escaped `Current URL value: …` option, so an old URL means
    exactly what it meant before and never silently broadens the results.
    """
    options = [{"value": value, "label": value} for value in _distinct_values(cohorts, attribute)]
    if selected and selected not in {option["value"] for option in options}:
        options.insert(
            0,
            {"value": selected, "label": f"Current URL value: {selected}", "legacy": "1"},
        )
    return options


@app.get("/cohorts", response_class=HTMLResponse)
def cohorts_page(
    request: Request,
    cohorts: Annotated[list[Cohort], Depends(get_cohorts)],
    inn: str = "",
    indication: str = "",
    route: str = "",
    page: int = Query(1, ge=1),
) -> HTMLResponse:
    """Render one page of the filtered cohort table at the canonical URL."""
    filters = {
        "inn": inn.strip(),
        "indication": indication.strip(),
        "route": route.strip(),
    }
    presentations = _presentations_by_identity(cohorts)
    filtered = filter_cohorts(cohorts, inn=inn, indication=indication, route=route)
    ordered = sort_cohorts_for_html(filtered)
    result = paginate(ordered, page)
    if presentations:
        rows = [(cohort, presentations[id(cohort)]) for cohort in result.items]
    else:
        # A dependency-injected plain list carries no source projection; give
        # each displayed row a distinct ordinal so disclosure names stay unique.
        rows = [
            (cohort, CohortPresentation(None, None, None, None, None, ordinal))
            for ordinal, cohort in enumerate(result.items, start=1)
        ]
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "page": result,
            "rows": rows,
            "filters": filters,
            "previous_url": _navigation_query(filters, page - 1) if page > 1 else None,
            "next_url": (
                _navigation_query(filters, page + 1) if page * PAGE_SIZE < result.total else None
            ),
            "inn_links": _inn_evidence_links(result.items),
            "substances": _distinct_values(cohorts, "inn_name"),
            "indications": _select_options(cohorts, "indication_category", filters["indication"]),
            "routes": _select_options(cohorts, "route", filters["route"]),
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


def _overview_body(request: Request, payload: object) -> Response:
    """Encode one data route body with identity/gzip negotiation."""
    encoded = encode_json(payload)
    gzip_encoded = _accepts_gzip(_accept_encoding(request))
    body = _gzip(encoded) if gzip_encoded else encoded
    headers = {"Vary": "Accept-Encoding"}
    if gzip_encoded:
        headers["Content-Encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=headers)


def _overview_error(status_code: int, error: str, **extra: object) -> JSONResponse:
    """A fixed, non-persisted JSON error body; never a partial result."""
    return JSONResponse(
        {"error": error, **extra},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


@app.get("/overview", response_class=HTMLResponse)
def overview_page(request: Request) -> Response:
    """Serve the JS-first shell and its short no-JS notice.

    The shell retains the URL but never validates it, loads A, or renders
    dashboard results, filters, detail tables or source-dependent status. When
    the built overview artifact is installed, the template's entry and
    stylesheet tokens are resolved from the Vite manifest at request time, so
    the source tree and the production image serve the same manifest-selected,
    content-addressed files without hardcoding a chunk name. Without a built
    artifact both tags are dropped and only the no-JS notice remains.
    """
    template = templates.get_template("overview.html")
    html = template.render({"request": request, "therapeutic_links": _therapeutic_link_context()})
    try:
        bundle = overview_bundle()
    except OverviewBundleError:
        bundle = None
    entry = None
    stylesheet = None
    if bundle is not None:
        entry = bundle["entry_file"]
        styles = bundle["css"]
        if styles:
            stylesheet = styles[0]["file"]
    html = _resolve_overview_asset(html, "__OVERVIEW_ENTRY_FILE__", entry, "script")
    html = _resolve_overview_asset(html, "__OVERVIEW_CSS_FILE__", stylesheet, "link")
    return HTMLResponse(html)


def _resolve_overview_asset(html: str, token: str, value: str | None, tag: str) -> str:
    """Replace one asset token, or drop the whole tag that carries it."""
    if value is not None:
        return html.replace(token, value)
    return re.sub(rf"(?m)^[ \t]*<{tag}\b[^>]*{re.escape(token)}[^>]*>(?:</{tag}>)?\n", "", html)


@app.get("/about/methods", response_class=HTMLResponse)
def methods_page(request: Request) -> Response:
    """Serve the standalone, server-rendered methods page.

    It works on direct load and without scripts, carries the shared shell,
    scope notice and attribution, and never loads the dashboard enhancement or
    requires cohort data.
    """
    return templates.TemplateResponse(request, "methods.html", {})


@app.get("/overview/data")
def overview_data(request: Request) -> Response:
    """Serve the first-view summary built by the overview service."""
    values, structural = parse_structure(request.query_params.multi_items())
    try:
        snapshot = _verified_v2_snapshot()
    except DataSnapshotError as error:
        logger.error("Overview snapshot unavailable: %s", type(error).__name__)
        if structural:
            return _overview_error(422, "invalid_filters", fields=sorted(structural))
        return _overview_error(503, "overview_unavailable")
    try:
        filters = resolve_query(values, snapshot)
    except OverviewInvalidFiltersError as error:
        return _overview_error(
            422, "invalid_filters", fields=sorted(structural | set(error.fields))
        )
    if structural:
        return _overview_error(422, "invalid_filters", fields=sorted(structural))
    return _overview_body(request, build_payload(snapshot, filters))


@app.get("/overview/observations")
def overview_observations(request: Request) -> Response:
    """Serve the query-independent, versioned observation projection."""
    try:
        requested_version = parse_observation_query(request.query_params.multi_items())
    except InvalidObservationRequestError:
        return _overview_error(422, "invalid_observation_request")
    try:
        snapshot = _verified_v2_snapshot()
    except DataSnapshotError as error:
        logger.error("Overview snapshot unavailable: %s", type(error).__name__)
        return _overview_error(503, "overview_unavailable")
    if requested_version != snapshot.dataset_version:
        return _overview_error(409, "overview_dataset_updated")

    encoded = encode_json(build_observation_payload(snapshot))
    gzip_encoded = _accepts_gzip(_accept_encoding(request))
    body = _gzip(encoded) if gzip_encoded else encoded
    etag = _etag(body)
    headers = {
        "ETag": etag,
        "Vary": "Accept-Encoding",
        "Cache-Control": "private, no-cache",
    }
    if gzip_encoded:
        headers["Content-Encoding"] = "gzip"
    if_none_match = ", ".join(request.headers.getlist("if-none-match"))
    if _if_none_match_matches(if_none_match, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness signal for operations and acceptance tests."""
    return {"status": "ok", "version": __version__}
