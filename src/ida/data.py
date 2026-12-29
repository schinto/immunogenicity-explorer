"""Loading and filtering cohorts from the IDC dataset.

The CSV file contains line breaks inside fields, so it is read with pandas'
CSV parser, never line by line. Column names are used exactly as in the dataset.
"""

from __future__ import annotations

import decimal
import math
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, TypeVar

import pandas as pd

from ida.models import Cohort

#: Plain decimal number syntax accepted from the source CSV. Underscores, spaces
#: and other syntax that `Decimal` would interpret loosely are rejected.
_NUMBER_SYNTAX = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")

#: Number syntax of an assessment horizon that can supply a sort key.
_HORIZON_SYNTAX = re.compile(r"[0-9]+(?:\.[0-9]+)?")

#: Number of items on one page of the table and the JSON interface.
PAGE_SIZE = 50

COL_ROW_ID = "IDC Row identifier"
COL_TRIAL_ID = "Trial ID"
COL_INN_NAME = "Molecule Assessed for ADA INN Name"
COL_INDICATION = "Disease Indication Category"
COL_ROUTE = "Therapeutic Route of Administration"
COL_N_ANALYZED = "Number of Patients analyzed for ADA"
COL_N_ADA_POSITIVE = "Number of ADA+ patients"
COL_FREQUENCY = "Frequency of ADA+ patients"

#: Optional display-context columns. They never change eligibility or the legacy
#: contract; a missing or repeated optional header yields a missing value.
COL_TRIAL_ARM = "Trial Arm Description"
COL_TIMEPOINT = "Trial Arm Timepoint Description"
COL_ASSESSMENT_HORIZON = "Immunogenicity Assessment Reported Up To (Days)"
COL_DOSING = "Dosing Description"
COL_ASSAY = "ADA detection assay used"

OPTIONAL_CONTEXT_COLUMNS = (
    COL_TRIAL_ARM,
    COL_TIMEPOINT,
    COL_ASSESSMENT_HORIZON,
    COL_DOSING,
    COL_ASSAY,
)

#: Columns the application reads. A file without one of them is not usable.
REQUIRED_COLUMNS = (
    COL_ROW_ID,
    COL_TRIAL_ID,
    COL_INN_NAME,
    COL_INDICATION,
    COL_ROUTE,
    COL_N_ANALYZED,
    COL_N_ADA_POSITIVE,
    COL_FREQUENCY,
)


class MissingColumnError(ValueError):
    """Raised when the CSV file lacks a required column."""

    def __init__(self, column: str) -> None:
        self.column = column
        super().__init__(f"Missing required column: {column!r}")


def _text(value: object) -> str | None:
    """Return a stripped string, or `None` for a missing value."""
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    return text or None


class DataFormatError(ValueError):
    """Raised when a measured row holds a value that does not follow the number rules.

    The message names the row identifier and the column, nothing else. It never
    contains the offending cell, so it is safe to log (see the data access
    contract in the spec).
    """

    def __init__(self, row_id: str | None, column: str) -> None:
        self.row_id = row_id
        self.column = column
        super().__init__(f"Invalid value in column {column!r} for row {row_id!r}")


def _to_decimal(value: object, *, row_id: str | None, column: str) -> decimal.Decimal | None:
    """Parse a finite decimal from the source text without rounding, or raise.

    Validation happens on the exact source decimal; only validated values are
    converted to `int` or `float` afterwards. The source text must match a strict
    plain-number syntax: `Decimal` accepts underscores as digit separators (it
    follows Python's numeric literal rules), which would silently turn `1__0`
    into `10`; those cells are rejected instead.
    """
    text = _text(value)
    if text is None:
        return None
    if not _NUMBER_SYNTAX.fullmatch(text):
        raise DataFormatError(row_id, column)
    try:
        number = decimal.Decimal(text)
    except (decimal.InvalidOperation, ValueError) as error:
        raise DataFormatError(row_id, column) from error
    if not number.is_finite():
        raise DataFormatError(row_id, column)
    return number


def _to_whole(value: object, *, row_id: str | None, column: str) -> int | None:
    """Parse a whole number >= 0; `25` and `25.0` both load as the exact `int` 25."""
    number = _to_decimal(value, row_id=row_id, column=column)
    if number is None:
        return None
    if number < 0 or number != number.to_integral_value():
        raise DataFormatError(row_id, column)
    return int(number)


def _to_count(value: object, *, row_id: str | None, column: str) -> int | float | None:
    """Parse a count >= 0; a whole value loads as exact `int`, a non-whole one as `float`."""
    number = _to_decimal(value, row_id=row_id, column=column)
    if number is None:
        return None
    if number < 0:
        raise DataFormatError(row_id, column)
    if number == number.to_integral_value():
        return int(number)
    result = float(number)
    if not math.isfinite(result) or (number > 0 and result == 0.0):
        raise DataFormatError(row_id, column)
    return result


def _to_frequency(value: object, *, row_id: str | None, column: str) -> float | None:
    """Parse an ADA rate in percent: a finite number between 0 and 100 inclusive."""
    number = _to_decimal(value, row_id=row_id, column=column)
    if number is None:
        return None
    if not decimal.Decimal(0) <= number <= decimal.Decimal(100):
        raise DataFormatError(row_id, column)
    result = float(number)
    if number > 0 and result == 0.0:
        raise DataFormatError(row_id, column)
    return result


def _context_text(value: object) -> str | None:
    """Return the literal source text of a context cell, or `None` when blank.

    Only a missing or whitespace-only cell is missing; nonblank text is kept
    exactly as parsed, including internal line breaks.
    """
    if value is None or pd.isna(value):
        return None
    text = str(value)
    return text if text.strip() else None


def _single_occurrence_columns(columns: Iterable[object]) -> set[str]:
    """Return the optional context headers that occur exactly once.

    pandas suffixes repeated header names with `.1`, `.2`, and so on, so a
    repeated optional header is visible without reading the file a second time.
    A missing or repeated optional header yields missing for that field.
    """
    names = [str(column) for column in columns]
    available: set[str] = set()
    for column in OPTIONAL_CONTEXT_COLUMNS:
        pattern = re.compile(rf"^{re.escape(column)}(?:\.\d+)?$")
        matches = [name for name in names if pattern.fullmatch(name)]
        if matches == [column]:
            available.add(column)
    return available


@dataclass(frozen=True)
class CohortPresentation:
    """Private presentation context of one source record; never serialized."""

    trial_arm: str | None
    timepoint: str | None
    assessment_horizon: str | None
    dosing_description: str | None
    assay: str | None
    source_ordinal: int


class CohortTable(list[Cohort]):
    """Loaded cohorts plus the private source projection aligned by position."""

    __slots__ = ("presentations",)

    def __init__(
        self,
        cohorts: Iterable[Cohort] = (),
        presentations: Iterable[CohortPresentation] = (),
    ) -> None:
        super().__init__(cohorts)
        self.presentations: tuple[CohortPresentation, ...] = tuple(presentations)


def load_cohorts(path: str | Path) -> CohortTable:
    """Load the cohorts with a measured ADA value from a `clinical_trials.csv` file.

    Rows without a value in `Number of Patients analyzed for ADA` are not a
    cohort with a measured value and are dropped before any validation. The
    returned table also carries each record's private presentation context and
    its 1-based ordinal among all records emitted by the legacy CSV read, before
    eligibility filtering.
    """
    frame = pd.read_csv(
        path,
        dtype=str,
        keep_default_na=False,
        na_values=[],
        encoding="utf-8",
    )

    for column in REQUIRED_COLUMNS:
        if column not in frame.columns:
            raise MissingColumnError(column)

    context_columns = _single_occurrence_columns(frame.columns)
    measured_mask = (frame[COL_N_ANALYZED].str.strip() != "").tolist()

    cohorts: list[Cohort] = []
    presentations: list[CohortPresentation] = []
    for ordinal, ((_, row), is_measured) in enumerate(
        zip(frame.iterrows(), measured_mask, strict=True), start=1
    ):
        if not is_measured:
            continue
        row_id = _text(row[COL_ROW_ID])
        cohorts.append(
            Cohort(
                row_id=row_id,
                trial_id=_text(row[COL_TRIAL_ID]),
                inn_name=_text(row[COL_INN_NAME]),
                indication_category=_text(row[COL_INDICATION]),
                route=_text(row[COL_ROUTE]),
                n_analyzed=_to_whole(row[COL_N_ANALYZED], row_id=row_id, column=COL_N_ANALYZED),
                n_ada_positive=_to_count(
                    row[COL_N_ADA_POSITIVE], row_id=row_id, column=COL_N_ADA_POSITIVE
                ),
                ada_frequency_percent=_to_frequency(
                    row[COL_FREQUENCY], row_id=row_id, column=COL_FREQUENCY
                ),
            )
        )
        presentations.append(
            CohortPresentation(
                trial_arm=(
                    _context_text(row[COL_TRIAL_ARM]) if COL_TRIAL_ARM in context_columns else None
                ),
                timepoint=(
                    _context_text(row[COL_TIMEPOINT]) if COL_TIMEPOINT in context_columns else None
                ),
                assessment_horizon=(
                    _context_text(row[COL_ASSESSMENT_HORIZON])
                    if COL_ASSESSMENT_HORIZON in context_columns
                    else None
                ),
                dosing_description=(
                    _context_text(row[COL_DOSING]) if COL_DOSING in context_columns else None
                ),
                assay=_context_text(row[COL_ASSAY]) if COL_ASSAY in context_columns else None,
                source_ordinal=ordinal,
            )
        )
    return CohortTable(cohorts, presentations)


def _normalized(value: str | None) -> str | None:
    """Strip a filter parameter; an empty result means "no filter"."""
    if value is None:
        return None
    text = value.strip()
    return text or None


def filter_cohorts(
    cohorts: list[Cohort],
    inn: str | None = None,
    indication: str | None = None,
    route: str | None = None,
) -> list[Cohort]:
    """Filter cohorts, keeping the input order and combining all filters with AND.

    `inn` matches as a case-insensitive substring, `indication` and `route`
    match exactly and case-sensitively. A cohort whose field is missing never
    matches an active filter on that field.
    """
    inn_needle = _normalized(inn)
    inn_needle = inn_needle.lower() if inn_needle is not None else None
    indication_value = _normalized(indication)
    route_value = _normalized(route)

    def matches(cohort: Cohort) -> bool:
        if inn_needle is not None and (
            cohort.inn_name is None or inn_needle not in cohort.inn_name.lower()
        ):
            return False
        if indication_value is not None and cohort.indication_category != indication_value:
            return False
        return route_value is None or cohort.route == route_value

    if isinstance(cohorts, CohortTable):
        kept_cohorts: list[Cohort] = []
        kept_presentations: list[CohortPresentation] = []
        for cohort, presentation in zip(cohorts, cohorts.presentations, strict=True):
            if matches(cohort):
                kept_cohorts.append(cohort)
                kept_presentations.append(presentation)
        return CohortTable(kept_cohorts, kept_presentations)
    return [cohort for cohort in cohorts if matches(cohort)]


def _normalized_sort_text(value: str | None) -> tuple[int, str]:
    """Trim, NFC-normalize and casefold a text sort field; missing sorts last."""
    if value is None:
        return (1, "")
    text = unicodedata.normalize("NFC", value.strip()).casefold()
    if not text:
        return (1, "")
    return (0, text)


def _horizon_sort_key(value: str | None) -> tuple[int, decimal.Decimal]:
    """Exact nonnegative decimal horizon; blank and nonnumeric sort last."""
    if value is not None:
        text = value.strip()
        if _HORIZON_SYNTAX.fullmatch(text):
            return (0, decimal.Decimal(text))
    return (1, decimal.Decimal(0))


def _html_sort_key(
    cohort: Cohort, presentation: CohortPresentation
) -> tuple[
    tuple[int, str],
    tuple[int, str],
    tuple[int, str],
    tuple[int, decimal.Decimal],
    int,
]:
    """The complete HTML default sort key of spec 007, section D."""
    return (
        _normalized_sort_text(cohort.inn_name),
        _normalized_sort_text(cohort.trial_id),
        _normalized_sort_text(presentation.trial_arm),
        _horizon_sort_key(presentation.assessment_horizon),
        presentation.source_ordinal,
    )


def sort_cohorts_for_html(cohorts: list[Cohort]) -> list[Cohort]:
    """Return the cohorts in the HTML-only default order.

    The caller filters first and paginates the result. Only this HTML path uses
    the order; loaded tables carry their source ordinal and context, while a
    plain cohort list without a projection uses its input position.
    """
    if isinstance(cohorts, CohortTable):
        pairs = list(zip(cohorts, cohorts.presentations, strict=True))
    else:
        pairs = [
            (cohort, CohortPresentation(None, None, None, None, None, ordinal))
            for ordinal, cohort in enumerate(cohorts, start=1)
        ]
    return [cohort for cohort, _ in sorted(pairs, key=lambda pair: _html_sort_key(*pair))]


T = TypeVar("T")


@dataclass(frozen=True)
class Page(Generic[T]):
    """One page of items plus the total number of items before pagination."""

    total: int
    page: int
    page_size: int
    items: list[T]


def paginate(items: list[T], page: int) -> Page[T]:
    """Return the 1-based `page` of `items`, `PAGE_SIZE` items per page.

    A page beyond the last one holds an empty `items` list and the real `total`.
    """
    if page < 1:
        raise ValueError(f"page must be >= 1, got {page}")
    start = (page - 1) * PAGE_SIZE
    return Page(
        total=len(items),
        page=page,
        page_size=PAGE_SIZE,
        items=list(items[start : start + PAGE_SIZE]),
    )
