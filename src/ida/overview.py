"""Overview dashboard projection (spec 004 revision 3, slice 1).

One Python service builds every filtered result and both delivery stages from
A's complete, verified snapshot: the first-view summary at `/overview/data`
(view version 2) and the query-independent, lossless observation projection at
`/overview/observations`. Slice 1 fills C1, C6 and C7; slice 2 adds C2, C3 and
C5; slice 3 adds the minimal C4 SC/IV comparison. Later slices add the
remaining delivery without changing this computation.
The shell at `/overview` never loads or aggregates A.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ida.data_v2 import ProjectedRow, Snapshot

#: Frozen first-view schema version.
VIEW_VERSION = 2

#: Frozen observation-schema version.
OBSERVATION_VERSION = 1

#: Reset target for every overview recovery link.
RESET_URL = "/overview"

#: Canonical parameter order; the query object and chips follow it.
PARAM_ORDER: tuple[str, ...] = (
    "indication",
    "route",
    "modality",
    "species",
    "randomized",
    "year",
    "ada_bin",
    "baseline",
    "has_assay",
    "hide_small",
    "scale",
)

#: Category facets whose values come from the unfiltered snapshot.
FACET_PARAMS: tuple[str, ...] = (
    "indication",
    "route",
    "modality",
    "species",
    "randomized",
    "year",
)

#: The `ada_bin` vocabulary, in display order.
ADA_BINS: tuple[str, ...] = (
    "zero",
    "0-10",
    "10-20",
    "20-30",
    "30-40",
    "40-50",
    "50-60",
    "60-70",
    "70-80",
    "80-90",
    "90-100",
)

#: Parameters validated without a snapshot.
STATIC_CHOICES: dict[str, tuple[str, ...]] = {
    "ada_bin": ADA_BINS,
    "baseline": ("0", "1"),
    "has_assay": ("0", "1"),
    "hide_small": ("0", "1"),
    "scale": ("linear", "log"),
}

#: Explicit defaults: a value equal to one is omitted from the canonical query.
DEFAULTS: dict[str, str] = {
    "baseline": "0",
    "has_assay": "",
    "hide_small": "0",
    "scale": "linear",
}

#: The special token for a blank or unavailable category value.
MISSING = "~missing"

#: Display names for query chips.
PARAM_LABELS: dict[str, str] = {
    "indication": "Indication",
    "route": "Route",
    "modality": "Protein modality",
    "species": "Species",
    "randomized": "Randomized",
    "year": "Trial start year",
    "ada_bin": "ADA frequency class",
    "baseline": "Baseline",
    "has_assay": "Assay description",
    "hide_small": "Small cohorts",
}

#: C6 field order and display names.
GAP_FIELDS: tuple[str, ...] = (
    "assay_description",
    "assay_sensitivity",
    "nab",
    "titers",
    "pk_impact",
    "efficacy_impact",
    "hypersensitivity",
)

#: Ordered state keys per completeness family.
GAP_STATES: dict[str, tuple[str, ...]] = {
    "assay_description": ("reported", "not_tested", "not_reported"),
    "assay_sensitivity": ("reported", "not_tested", "not_reported"),
    "nab": ("reported", "zero_positive", "not_tested", "not_reported"),
    "titers": ("reported", "not_tested", "not_reported"),
    "pk_impact": (
        "documented",
        "investigated_without_effect",
        "inconclusive",
        "not_reported",
    ),
    "efficacy_impact": (
        "documented",
        "investigated_without_effect",
        "inconclusive",
        "not_reported",
    ),
    "hypersensitivity": ("reported", "not_tested", "not_reported"),
}

#: Source-row diagnostic order.
DIAGNOSTIC_KEYS: tuple[str, ...] = (
    "missing_ada_n",
    "excluded_exposure",
    "null_cohort_key",
    "discrepancy_over_0_5_through_2_pp",
    "discrepancy_over_2_pp",
)

#: The frozen IDC selection rule label.
RULE_LABEL = "Highest reported value per cohort (IDC rule)"

#: The exact source-link matchers of spec 004.
_NCT = re.compile(r"NCT[0-9]{8}")
_EUDRACT = re.compile(r"[0-9]{4}-[0-9]{6}-[0-9]{2}")
_DOI = re.compile(r"10\.[0-9]{4,9}/[-A-Za-z0-9._;()/+:]+")
_YEAR = re.compile(r"(?:19|20)[0-9]{2}")

_NCT_SOURCE = "Clinicaltrials.gov"
_EUDRACT_SOURCE = "EU Clinical Trials Register"
_DOI_SOURCE = "Journal Article"

_HALF = Fraction(1, 2)
_TWO = Fraction(2)

#: Text columns carried by the observation response, in wire order.
OBSERVATION_TEXT_COLUMNS: tuple[str, ...] = (
    "trial_id",
    "arm_id",
    "ada_target",
    "inn",
    "source_type",
    "source_identifier",
    "source_href",
    "exposure",
)

#: Every observation column, in the frozen wire order.
OBSERVATION_COLUMNS: tuple[str, ...] = (
    "source_index",
    "x",
    "n",
    *OBSERVATION_TEXT_COLUMNS,
    "rate_pct",
    "wilson_lo_pct",
    "wilson_hi_pct",
    "source_rate_pct",
    "discrepancy_pp",
    "small",
)


class InvalidFiltersError(ValueError):
    """One or more query fields are unknown, repeated or not accepted."""

    def __init__(self, fields: Iterable[str]) -> None:
        self.fields = sorted(set(fields))
        super().__init__("invalid overview filters: " + ", ".join(self.fields))


class InvalidObservationRequestError(ValueError):
    """The observation request does not carry exactly one usable version."""


@dataclass(frozen=True)
class OverviewFilters:
    """The canonical, validated query of one overview request."""

    params: dict[str, str]

    @property
    def baseline(self) -> bool:
        return self.params.get("baseline") == "1"

    @property
    def hide_small(self) -> bool:
        return self.params.get("hide_small") == "1"

    @property
    def exploratory(self) -> bool:
        return any(name != "scale" for name in self.params)


def _split_query(items: Sequence[tuple[str, str]]) -> tuple[dict[str, str], set[str]]:
    """Collect first values and every structural defect name.

    Unknown keys, repeated keys and nonempty invalid static values are contract
    errors. Empty values are how a native form leaves a control unselected, so
    they normalize to omission.
    """
    values: dict[str, str] = {}
    fields: set[str] = set()
    for name, value in items:
        if name not in PARAM_ORDER:
            fields.add(name)
            continue
        if name in values:
            fields.add(name)
            continue
        values[name] = value
    for name, value in values.items():
        if value and name in STATIC_CHOICES and value not in STATIC_CHOICES[name]:
            fields.add(name)
    return {name: value for name, value in values.items() if value}, fields


def parse_structure(items: Sequence[tuple[str, str]]) -> tuple[dict[str, str], set[str]]:
    """Validate snapshot-independent query syntax.

    Returns the nonempty values and the structural defect names, so a caller
    can combine them with category errors before answering 422.
    """
    return _split_query(items)


def resolve_query(raw: Mapping[str, str], snapshot: Snapshot) -> OverviewFilters:
    """Validate category values against the unfiltered vocabulary and canonicalize."""
    vocabulary = facet_vocabulary(snapshot)
    fields = [name for name in FACET_PARAMS if name in raw and raw[name] not in vocabulary[name]]
    if fields:
        raise InvalidFiltersError(fields)

    params: dict[str, str] = {}
    for name in PARAM_ORDER:
        if name not in raw:
            continue
        value = raw[name]
        if value == DEFAULTS.get(name):
            continue
        params[name] = value
    return OverviewFilters(params=params)


def parse_observation_query(items: Sequence[tuple[str, str]]) -> str:
    """Require exactly one nonempty `dataset_version` and no other key."""
    versions = [value for name, value in items if name == "dataset_version"]
    keys = [name for name, _ in items]
    if keys != ["dataset_version"] or len(versions) != 1 or not versions[0]:
        raise InvalidObservationRequestError("invalid observation request")
    return versions[0]


def _facet_source(row: ProjectedRow, facet: str) -> str:
    """The exact raw value of one facet for a row, blank when unavailable."""
    clinical = row.clinical
    if facet == "indication":
        return clinical["Disease Indication Category"]
    if facet == "route":
        return clinical["Therapeutic Route of Administration"]
    if facet == "randomized":
        return clinical["Randomized or Not Randomized"]
    if facet == "modality":
        return "" if row.therapeutic is None else row.therapeutic["Protein Modality"]
    if facet == "species":
        return "" if row.therapeutic is None else row.therapeutic["Species"]
    if facet == "year":
        return trial_year(clinical["Trial Start Date"])
    raise ValueError(f"Unknown facet: {facet}")


def _facet_value(row: ProjectedRow, facet: str) -> str:
    """The facet key, mapping blank or unavailable values to `~missing`."""
    value = _facet_source(row, facet)
    return MISSING if not value.strip() else value


def trial_year(value: str) -> str:
    """A four-digit year from the first four characters, or `~missing`."""
    prefix = value[:4]
    return prefix if _YEAR.fullmatch(prefix) else MISSING


def _ordered(values: Iterable[str]) -> list[str]:
    """Code-point order with the `~missing` sentinel last when offered."""
    unique = set(values)
    return sorted(unique - {MISSING}) + ([MISSING] if MISSING in unique else [])


def facet_vocabulary(snapshot: Snapshot) -> dict[str, list[str]]:
    """The accepted category values offered by the complete unfiltered snapshot."""
    vocabulary: dict[str, list[str]] = {}
    for facet in FACET_PARAMS:
        vocabulary[facet] = _ordered(_facet_value(row, facet) for row in snapshot.rows)
    return vocabulary


def ada_bin(rate_pct: Fraction) -> str:
    """The histogram class of an unrounded count-derived percentage."""
    if rate_pct == 0:
        return "zero"
    index = min(int(rate_pct // 10), 9)
    if index == 0:
        return "0-10"
    return f"{index * 10}-{(index + 1) * 10}"


def _matches(row: ProjectedRow, filters: OverviewFilters, *, diagnostics: bool = False) -> bool:
    """Apply view filters; source diagnostics ignore ADA-bin and small-cohort filters."""
    params = filters.params
    for facet in FACET_PARAMS:
        if facet in params and _facet_value(row, facet) != params[facet]:
            return False
    if "has_assay" in params:
        expected = params["has_assay"] == "1"
        if bool(row.derived["has_assay_description"]) is not expected:
            return False
    if diagnostics:
        return True
    if "ada_bin" in params:
        exact_rate = _exact_rate(row)
        assert exact_rate is not None
        if ada_bin(exact_rate) != params["ada_bin"]:
            return False
    if filters.hide_small:
        n = row.derived["ada_n"]
        assert isinstance(n, int)
        if n < 10:
            return False
    return True


def _selected_rows(
    snapshot: Snapshot, filters: OverviewFilters, exposure: str, *, diagnostics: bool = False
) -> list[ProjectedRow]:
    """Selected rows of one exposure partition in source order."""
    return [
        row
        for row in snapshot.rows
        if row.derived["selected_timepoint"]
        and row.derived["exposure"] == exposure
        and _matches(row, filters, diagnostics=diagnostics)
    ]


def _exact_rate(row: ProjectedRow) -> Fraction | None:
    """The exact count-derived percentage of a row, or None for an unusable pair."""
    if row.derived["count_issue"] is not None:
        return None
    x = row.derived["ada_x"]
    n = row.derived["ada_n"]
    assert isinstance(x, int)
    assert isinstance(n, int)
    return Fraction(100 * x, n)


def _exact_difference(row: ProjectedRow) -> Fraction | None:
    """The exact absolute source-minus-count difference in percentage points."""
    exact_rate = _exact_rate(row)
    source_percent = row.derived["source_ada_percent"]
    if exact_rate is None or not isinstance(source_percent, Decimal):
        return None
    return abs(exact_rate - Fraction(source_percent))


def _fraction_to_decimal(value: Fraction) -> Decimal:
    """Render an exact fraction; nonterminating values round once to 12 places."""
    numerator, denominator = value.numerator, value.denominator
    residual = denominator
    twos = fives = 0
    while residual % 2 == 0:
        residual //= 2
        twos += 1
    while residual % 5 == 0:
        residual //= 5
        fives += 1
    places = max(twos, fives)
    if residual == 1:
        scaled = numerator * (10**places // denominator)
        sign, digits, exponent = Decimal(scaled).as_tuple()
        return Decimal((sign, digits, exponent - places))
    places = 12
    scaled_numerator = numerator * 10**places
    sign = -1 if scaled_numerator < 0 else 1
    quotient, remainder = divmod(abs(scaled_numerator), denominator)
    twice = 2 * remainder
    if twice > denominator or (twice == denominator and quotient % 2 == 1):
        quotient += 1
    sign_digits, digits, exponent = Decimal(sign * quotient).as_tuple()
    return Decimal((sign_digits, digits, exponent - places))


def _rate_decimal(row: ProjectedRow) -> Decimal:
    exact_rate = _exact_rate(row)
    assert exact_rate is not None
    return _fraction_to_decimal(exact_rate)


def _share(available: int, eligible: int) -> dict[str, object]:
    """A `Share` object; the percentage is null exactly when nothing is eligible."""
    return {
        "available": available,
        "eligible": eligible,
        "percent": None
        if eligible == 0
        else _fraction_to_decimal(Fraction(100 * available, eligible)),
    }


def _source(clinical: Mapping[str, str]) -> dict[str, str | None]:
    """Project the exact source fields, linking only through fixed templates."""
    source_type = clinical["Trial External Source"]
    identifier = clinical["External Source Identifier"]
    type_out = None if not source_type.strip() else source_type
    identifier_out = None if not identifier.strip() else identifier

    href: str | None = None
    if type_out is not None and identifier_out is not None:
        if type_out == _NCT_SOURCE and _NCT.fullmatch(identifier_out):
            href = f"https://clinicaltrials.gov/study/{identifier_out}"
        elif type_out == _EUDRACT_SOURCE and _EUDRACT.fullmatch(identifier_out):
            href = "https://www.clinicaltrialsregister.eu/ctr-search/search?query=" + quote(
                identifier_out, safe=""
            )
        elif type_out == _DOI_SOURCE and _doi_is_linkable(identifier_out):
            href = "https://doi.org/" + "/".join(
                quote(segment, safe="") for segment in identifier_out.split("/")
            )
    return {"type": type_out, "identifier": identifier_out, "href": href}


def _doi_is_linkable(identifier: str) -> bool:
    """A bare DOI without empty, `.` or `..` slash-delimited segments."""
    if _DOI.fullmatch(identifier) is None:
        return False
    return all(segment not in {"", ".", ".."} for segment in identifier.split("/"))


def _c1(rows: Sequence[ProjectedRow]) -> dict[str, object]:
    """KPI tiles over the selected exposed rows of the current view."""
    trials = {row.clinical["Trial ID"].strip() for row in rows} - {""}
    inns = {row.clinical["Molecule Assessed for ADA INN Name"].strip() for row in rows} - {""}
    return {
        "trials": len(trials),
        "inns": len(inns),
        "cohorts": len(rows),
        "patients_analyzed": sum(
            row.derived["ada_n"] for row in rows if isinstance(row.derived["ada_n"], int)
        ),
        "assay_description": _share(
            sum(bool(row.derived["has_assay_description"]) for row in rows), len(rows)
        ),
        "nab_data": _share(sum(bool(row.derived["has_nab"]) for row in rows), len(rows)),
    }


def _c2(rows: Sequence[ProjectedRow], filters: OverviewFilters) -> dict[str, object]:
    """ADA histogram over the selected exposed rows; every class stays present."""
    buckets: dict[str, list[ProjectedRow]] = {key: [] for key in ADA_BINS}
    for row in rows:
        exact_rate = _exact_rate(row)
        assert exact_rate is not None
        buckets[ada_bin(exact_rate)].append(row)
    bins = []
    for key in ADA_BINS:
        members = buckets[key]
        small = 0
        for row in members:
            n = row.derived["ada_n"]
            assert isinstance(n, int)
            if n < 10:
                small += 1
        bins.append(
            {
                "key": key,
                "cohorts": len(members),
                "small_cohorts": small,
                "observations": [row.source_index for row in members],
            }
        )
    return {
        "scale": filters.params.get("scale", "linear"),
        "zero_positive": len(buckets["zero"]),
        "bins": bins,
    }


#: C3 facet keys, in frozen order.
CONTEXT_FACETS: tuple[str, ...] = ("indication", "route", "modality", "species")

#: Display label for a missing category value.
MISSING_LABEL = "Not reported"


def _spelling_variants(values: Sequence[str]) -> list[list[str]]:
    """Pairs of labels in one facet that differ only by letter case."""
    real = [value for value in values if value != MISSING]
    pairs = [
        sorted([left, right])
        for position, left in enumerate(real)
        for right in real[position + 1 :]
        if left != right and left.casefold() == right.casefold()
    ]
    pairs.sort()
    return pairs


def _c3(rows: Sequence[ProjectedRow]) -> dict[str, object]:
    """Exact, case-distinct context groups with missing last and variant notes."""
    facets = []
    for facet in CONTEXT_FACETS:
        buckets: dict[str, list[ProjectedRow]] = {}
        for row in rows:
            buckets.setdefault(_facet_value(row, facet), []).append(row)
        groups = [
            {
                "value": value,
                "label": MISSING_LABEL if value == MISSING else value,
                "cohorts": len(members),
                "observations": [row.source_index for row in members],
            }
            for value, members in buckets.items()
        ]
        groups.sort(key=lambda group: (str(group["label"]), str(group["value"])))
        groups = [group for group in groups if group["value"] != MISSING] + [
            group for group in groups if group["value"] == MISSING
        ]
        facets.append(
            {
                "key": facet,
                "groups": groups,
                "spelling_variants": _spelling_variants([group["value"] for group in groups]),
            }
        )
    return {"facets": facets}


def _median(values: Sequence[Fraction]) -> Fraction:
    """Median of exact values; the mean of the middle two for an even count."""
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _c5(rows: Sequence[ProjectedRow]) -> dict[str, object]:
    """Cohort counts and exact medians per trial start year, unknown last."""
    buckets: dict[str, list[ProjectedRow]] = {}
    for row in rows:
        buckets.setdefault(_facet_value(row, "year"), []).append(row)
    years = []
    for year in _ordered(buckets):
        members = buckets[year]
        median: Decimal | None = None
        if year != MISSING and len(members) >= 10:
            rates: list[Fraction] = []
            for row in members:
                exact_rate = _exact_rate(row)
                assert exact_rate is not None
                rates.append(exact_rate)
            median = _fraction_to_decimal(_median(rates))
        years.append(
            {
                "year": year,
                "cohorts": len(members),
                "median_pct": median,
                "observations": [row.source_index for row in members],
            }
        )
    return {"years": years}


#: The only two routes C4's matching accepts.
ROUTE_SC = "Subcutaneous"
ROUTE_IV = "Intravenous"


def _row_route(row: ProjectedRow) -> str:
    """The exact raw route text; the combined label is never an eligible route."""
    return row.clinical["Therapeutic Route of Administration"]


def _row_inn(row: ProjectedRow) -> str:
    """The exact trimmed assessed INN, blank when unavailable."""
    return row.clinical["Molecule Assessed for ADA INN Name"].strip()


def _arm_id(row: ProjectedRow) -> str:
    cohort_key = row.derived["cohort_key"]
    assert isinstance(cohort_key, list)
    return str(cohort_key[1])


def _cohort_key(row: ProjectedRow) -> list[str]:
    cohort_key = row.derived["cohort_key"]
    assert isinstance(cohort_key, list)
    return [str(part) for part in cohort_key]


def _conflicting_arm_keys(
    source_rows: Sequence[ProjectedRow],
) -> set[tuple[str, str, str]]:
    """Exposed cohort keys whose source rows disagree on route or assessed INN.

    The check runs over every exposed source row, including rows that timepoint
    selection did not pick and rows the current filters hide, and ignores
    filters entirely. A key is `(trial, parsed arm ID, ADA target)` from the
    derived cohort key. Blank route or INN values are missing, not
    disagreements. A single non-exact route is merely ineligible, not a
    conflict.
    """
    seen: dict[tuple[str, str, str], tuple[set[str], set[str]]] = {}
    for row in source_rows:
        if row.derived["exposure"] != "exposed":
            continue
        cohort_key = row.derived["cohort_key"]
        if not isinstance(cohort_key, list):
            continue
        key = (str(cohort_key[0]), str(cohort_key[1]), str(cohort_key[2]))
        routes, inns = seen.setdefault(key, (set(), set()))
        route = _row_route(row).strip()
        if route:
            routes.add(route)
        inn = _row_inn(row)
        if inn:
            inns.add(inn)
    return {key for key, (routes, inns) in seen.items() if len(routes) > 1 or len(inns) > 1}


def _c4(
    rows: Sequence[ProjectedRow], conflicting_keys: set[tuple[str, str, str]]
) -> dict[str, object]:
    """Minimal SC/IV comparison: across-study membership and matched contrasts.

    `rows` are the selected exposed rows after filters and provide both the
    across-study sides and the comparison inputs. `conflicting_keys` comes from
    all exposed source rows, so a route or INN disagreement excludes its arm
    from matching even when the disagreeing row is unselected or hidden by the
    current filters. Both across-study sides require an exact SC or IV route,
    independent of conflicts, so a non-exact-route arm never appears there and
    never matches; it is merely ineligible and is not counted as a conflict.
    """
    across_sc = [row for row in rows if _row_route(row) == ROUTE_SC]
    across_iv = [row for row in rows if _row_route(row) == ROUTE_IV]

    buckets: dict[tuple[str, str], list[ProjectedRow]] = {}
    for row in rows:
        cohort_key = row.derived["cohort_key"]
        assert isinstance(cohort_key, list)
        buckets.setdefault((str(cohort_key[0]), str(cohort_key[2])), []).append(row)

    contrasts: list[dict[str, object]] = []
    for trial_target in sorted(buckets):
        bucket = buckets[trial_target]
        eligible = [
            row
            for row in bucket
            if tuple(_cohort_key(row)) not in conflicting_keys
            and _row_route(row) in {ROUTE_SC, ROUTE_IV}
        ]
        for inn in sorted({_row_inn(row) for row in eligible if _row_inn(row)}):
            sc = [row for row in eligible if _row_route(row) == ROUTE_SC and _row_inn(row) == inn]
            iv = [row for row in eligible if _row_route(row) == ROUTE_IV and _row_inn(row) == inn]
            if not sc or not iv:
                continue
            sc.sort(key=lambda row: (_rate_of(row), _arm_id(row)))
            iv.sort(key=lambda row: (_rate_of(row), _arm_id(row)))
            sc_median = _median([_rate_of(row) for row in sc])
            iv_median = _median([_rate_of(row) for row in iv])
            contrasts.append(
                {
                    "trial_id": trial_target[0],
                    "inn": inn,
                    "ada_target": trial_target[1],
                    "sc": [row.source_index for row in sc],
                    "iv": [row.source_index for row in iv],
                    "sc_median_pct": _fraction_to_decimal(sc_median),
                    "iv_median_pct": _fraction_to_decimal(iv_median),
                    "difference_pp": _fraction_to_decimal(sc_median - iv_median),
                    "all_small": all(
                        isinstance(row.derived["ada_n"], int) and row.derived["ada_n"] < 10
                        for row in sc + iv
                    ),
                }
            )

    contrasts.sort(key=lambda entry: (entry["trial_id"], entry["inn"], entry["ada_target"]))
    return {
        "across_studies": {
            "sc": [row.source_index for row in across_sc],
            "iv": [row.source_index for row in across_iv],
        },
        "contrasts": contrasts,
        "matched_trials": len({entry["trial_id"] for entry in contrasts}),
        "matched_inns": len({entry["inn"] for entry in contrasts}),
        "excluded_conflicting_arms": len(conflicting_keys),
    }


def _rate_of(row: ProjectedRow) -> Fraction:
    """The exact count-derived rate an eligible C4 arm contributes."""
    exact_rate = _exact_rate(row)
    assert exact_rate is not None
    return exact_rate


def _assay_sensitivity_state(row: ProjectedRow) -> str:
    text = row.clinical["ADA assay sensitivity or calculation"].strip().casefold()
    if text == "not tested":
        return "not_tested"
    if text in {"", "not reported"}:
        return "not_reported"
    return "reported"


def _titer_state(row: ProjectedRow) -> str:
    if row.derived["has_titer"]:
        return "reported"
    explicit = {
        row.clinical["Average ADA titers"].strip().casefold(),
        row.clinical["Average nADA's titers"].strip().casefold(),
    }
    return "not_tested" if "not tested" in explicit else "not_reported"


def _hypersensitivity_state(row: ProjectedRow) -> str:
    text = (
        row.clinical["Frequency of patients with hypersensitivity or injection site reactions"]
        .strip()
        .casefold()
    )
    if text == "not tested":
        return "not_tested"
    if text in {"", "not reported"}:
        return "not_reported"
    return "reported"


def _gap_state(row: ProjectedRow, field: str) -> str:
    if field == "assay_description":
        return str(row.derived["assay_reporting"])
    if field == "assay_sensitivity":
        return _assay_sensitivity_state(row)
    if field == "nab":
        return str(row.derived["nab_reporting"])
    if field == "titers":
        return _titer_state(row)
    if field == "pk_impact":
        return str(row.derived["pk_impact"])
    if field == "efficacy_impact":
        return str(row.derived["efficacy_impact"])
    if field == "hypersensitivity":
        return _hypersensitivity_state(row)
    raise ValueError(f"Unknown gap field: {field}")


def _available(state_counts: Mapping[str, int]) -> int:
    """Available means any state other than explicitly untested or not reported."""
    return sum(
        count for key, count in state_counts.items() if key not in {"not_tested", "not_reported"}
    )


def _c6(
    rows: Sequence[ProjectedRow], diagnostics: Sequence[dict[str, object]]
) -> dict[str, object]:
    completeness = []
    for field in GAP_FIELDS:
        counts = dict.fromkeys(GAP_STATES[field], 0)
        for row in rows:
            counts[_gap_state(row, field)] += 1
        completeness.append(
            {
                "key": field,
                "share": _share(_available(counts), len(rows)),
                "states": [{"key": key, "cohorts": counts[key]} for key in GAP_STATES[field]],
            }
        )
    return {"completeness": completeness, "source_rows": dict(diagnostics)}


def _source_diagnostics(snapshot: Snapshot, filters: OverviewFilters) -> dict[str, int]:
    """Source-row totals before timepoint selection, excluding view-only filters."""
    totals = dict.fromkeys(DIAGNOSTIC_KEYS, 0)
    for row in snapshot.rows:
        if not _matches(row, filters, diagnostics=True):
            continue
        derived = row.derived
        if derived["count_issue"] == "missing_n":
            totals["missing_ada_n"] += 1
        if derived["exposure"] == "excluded":
            totals["excluded_exposure"] += 1
        if derived["cohort_key"] is None:
            totals["null_cohort_key"] += 1
        if derived["exposure"] != "exposed":
            continue
        difference = _exact_difference(row)
        if difference is None or difference <= _HALF:
            continue
        if difference > _TWO:
            totals["discrepancy_over_2_pp"] += 1
        else:
            totals["discrepancy_over_0_5_through_2_pp"] += 1
    return totals


def _chip(name: str, value: str) -> dict[str, str]:
    if name == "baseline":
        label = "Therapeutic-naive baseline"
    elif name == "hide_small":
        label = "Hide small cohorts"
    elif name == "has_assay":
        label = "Assay description reported" if value == "1" else "No assay description"
    else:
        shown = "Unknown" if value == MISSING and name == "year" else value
        shown = "Not reported" if value == MISSING and name != "year" else shown
        label = f"{PARAM_LABELS[name]}: {shown}"
    return {"param": name, "value": value, "label": label}


def _c7(filters: OverviewFilters, naive: Sequence[ProjectedRow]) -> dict[str, object]:
    return {
        "exploratory": filters.exploratory,
        "chips": [
            _chip(name, filters.params[name])
            for name in PARAM_ORDER
            if name != "scale" and name in filters.params
        ],
        "reset_url": RESET_URL,
        "baseline": None
        if not filters.baseline
        else {"cohorts": len(naive), "observations": [row.source_index for row in naive]},
    }


def _observations_url(dataset_version: str) -> str:
    return f"/overview/observations?dataset_version={quote(dataset_version, safe='')}"


def build_payload(snapshot: Snapshot, filters: OverviewFilters) -> dict[str, object]:
    """Build the complete `/overview/data` first-view success object."""
    exposed = _selected_rows(snapshot, filters, "exposed")
    naive = _selected_rows(snapshot, filters, "naive") if filters.baseline else []
    c1 = _c1(exposed)
    conflicting_keys = _conflicting_arm_keys(snapshot.rows)
    return {
        "view_version": VIEW_VERSION,
        "dataset_version": snapshot.dataset_version,
        "observation_version": OBSERVATION_VERSION,
        "observations_url": _observations_url(snapshot.dataset_version),
        "query": dict(filters.params),
        "state": "ready" if c1["cohorts"] else "empty",
        "vocabulary": facet_vocabulary(snapshot),
        "plot_points": {
            "ref": [row.source_index for row in exposed],
            "rate_pct": [_rate_decimal(row) for row in exposed],
            "small": [
                bool(isinstance(row.derived["ada_n"], int) and row.derived["ada_n"] < 10)
                for row in exposed
            ],
        },
        "panels": {
            "c1": c1,
            "c2": _c2(exposed, filters),
            "c3": _c3(exposed),
            "c4": _c4(exposed, conflicting_keys),
            "c5": _c5(exposed),
            "c6": _c6(exposed, _source_diagnostics(snapshot, filters)),
            "c7": _c7(filters, naive),
        },
    }


def _observation_values(row: ProjectedRow) -> dict[str, object]:
    """One selected row as typed values, before column dictionaries."""
    derived = row.derived
    cohort_key = derived["cohort_key"]
    assert isinstance(cohort_key, list)
    n = derived["ada_n"]
    x = derived["ada_x"]
    wilson = derived["wilson95"]
    assert isinstance(n, int)
    assert isinstance(x, int)
    assert isinstance(wilson, list) and len(wilson) == 2
    inn = row.clinical["Molecule Assessed for ADA INN Name"].strip()
    source = _source(row.clinical)
    difference = _exact_difference(row)
    flagged = difference is not None and difference > _HALF
    return {
        "source_index": row.source_index,
        "x": x,
        "n": n,
        "trial_id": cohort_key[0],
        "arm_id": cohort_key[1],
        "ada_target": cohort_key[2],
        "inn": inn or None,
        "source_type": source["type"],
        "source_identifier": source["identifier"],
        "source_href": source["href"],
        "exposure": derived["exposure"],
        "rate_pct": _rate_decimal(row),
        "wilson_lo_pct": wilson[0],
        "wilson_hi_pct": wilson[1],
        "source_rate_pct": derived["source_ada_percent"] if flagged else None,
        "discrepancy_pp": _fraction_to_decimal(difference) if flagged else None,
        "small": n < 10,
    }


def build_observation_payload(snapshot: Snapshot) -> dict[str, object]:
    """Build the query-independent `/overview/observations` snapshot."""
    rows = [
        row
        for row in snapshot.rows
        if row.derived["selected_timepoint"] and row.derived["exposure"] in {"exposed", "naive"}
    ]
    rows.sort(key=lambda row: row.source_index)
    values = [_observation_values(row) for row in rows]

    dictionaries: dict[str, list[str]] = {}
    columns: dict[str, list[int | None]] = {}
    for column in OBSERVATION_TEXT_COLUMNS:
        texts = [value[column] if isinstance(value[column], str) else None for value in values]
        # Observation text dictionaries use ordinary Unicode code-point order.
        # The `~missing`-last rule belongs only to the facet vocabulary.
        dictionary = sorted({text for text in texts if text is not None})
        index = {text: position for position, text in enumerate(dictionary)}
        dictionaries[column] = dictionary
        columns[column] = [None if text is None else index[text] for text in texts]

    for column in (
        "source_index",
        "x",
        "n",
        "rate_pct",
        "wilson_lo_pct",
        "wilson_hi_pct",
        "source_rate_pct",
        "discrepancy_pp",
        "small",
    ):
        columns[column] = [value[column] for value in values]

    return {
        "observation_version": OBSERVATION_VERSION,
        "dataset_version": snapshot.dataset_version,
        "rows": len(values),
        "dictionaries": dictionaries,
        "columns": {name: columns[name] for name in OBSERVATION_COLUMNS},
    }


#: The installed directory of the built overview assets.
OVERVIEW_STATIC_DIR = Path(__file__).parent / "static" / "overview"

#: The same-origin URL prefix of the built overview assets.
OVERVIEW_URL_PREFIX = "/assets/overview"

#: The stable manifest entry key of the overview dashboard.
OVERVIEW_ENTRY_KEY = "src/main.ts"

#: The owner-approved final decoded production JavaScript cap, including lazy chunks.
OVERVIEW_JS_BUDGET = 640 * 1024

#: The owner-approved final build-gzip production JavaScript cap (spec 004 revision 4).
OVERVIEW_JS_GZIP_BUDGET = 224 * 1024

#: The owner-approved decoded production CSS cap on the overview.
OVERVIEW_CSS_BUDGET = 48 * 1024

#: Build-time measurement of the installed overview JavaScript, written by the
#: pinned Node build (`frontend/overview/scripts/bundle-metrics.mjs`).
OVERVIEW_BUNDLE_METRICS_FILE = "bundle-metrics.json"


class OverviewBundleError(RuntimeError):
    """The built overview artifact is missing or inconsistent."""


def overview_static_dir() -> Path:
    """The installed `ida/static/overview/` directory of the current package."""
    return OVERVIEW_STATIC_DIR


def read_overview_manifest(directory: Path | None = None) -> dict[str, dict[str, Any]]:
    """Read the Vite build manifest from the installed overview directory."""
    manifest_path = (directory or OVERVIEW_STATIC_DIR) / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise OverviewBundleError(f"cannot read the overview manifest: {manifest_path}") from error
    if not isinstance(manifest, dict) or OVERVIEW_ENTRY_KEY not in manifest:
        raise OverviewBundleError("the overview manifest has no dashboard entry")
    return manifest


def _manifest_closure(
    manifest: Mapping[str, Mapping[str, Any]], *, include_dynamic: bool
) -> set[str]:
    """Manifest keys reachable from the entry over the requested edge kinds."""
    seen: set[str] = set()
    stack = [OVERVIEW_ENTRY_KEY]
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        record = manifest.get(key)
        if not isinstance(record, Mapping):
            raise OverviewBundleError(f"dangling manifest reference: {key}")
        seen.add(key)
        for next_key in record.get("imports", []):
            stack.append(str(next_key))
        if include_dynamic:
            for next_key in record.get("dynamicImports", []):
                stack.append(str(next_key))
    return seen


def _emitted_kind(file: str) -> str | None:
    """Classify an emitted artifact by extension; other assets are not counted."""
    if file.endswith((".js", ".mjs")):
        return "js"
    if file.endswith(".css"):
        return "css"
    return None


def overview_bundle(directory: Path | None = None) -> dict[str, Any]:
    """Resolve the entry and every reachable chunk, including lazy ones.

    The manifest is the single source of truth for emitted files. A static
    import edge keeps a chunk eager even when a lazy dynamic edge also reaches
    it (eager wins), and each emitted URL is counted exactly once whichever
    manifest key references it. JavaScript and CSS are measured separately so
    referenced CSS never inflates the early JavaScript total.
    """
    root = directory or OVERVIEW_STATIC_DIR
    manifest = read_overview_manifest(root)
    entry = manifest[OVERVIEW_ENTRY_KEY]

    eager = _manifest_closure(manifest, include_dynamic=False)
    reachable = _manifest_closure(manifest, include_dynamic=True)

    by_file: dict[str, dict[str, Any]] = {}
    for key in sorted(reachable):
        record = manifest[key]
        key_lazy = key not in eager
        candidates = [record.get("file"), *record.get("css", [])]
        for file in candidates:
            if not isinstance(file, str):
                continue
            kind = _emitted_kind(file)
            if kind is None:
                continue
            path = root / file
            if not path.is_file():
                raise OverviewBundleError(f"missing emitted chunk: {file}")
            existing = by_file.get(file)
            if existing is None:
                by_file[file] = {
                    "key": key,
                    "file": file,
                    "url": f"{OVERVIEW_URL_PREFIX}/{file}",
                    "kind": kind,
                    "bytes": path.stat().st_size,
                    "lazy": key_lazy,
                }
            elif not key_lazy:
                # Eager wins when one file is reached over both edge kinds.
                existing["lazy"] = False

    items = [by_file[file] for file in sorted(by_file)]
    chunks = [item for item in items if item["kind"] == "js"]
    styles = [item for item in items if item["kind"] == "css"]
    entry_file = entry.get("file")
    if not isinstance(entry_file, str):
        raise OverviewBundleError("the overview entry has no emitted file")
    return {
        "entry": OVERVIEW_ENTRY_KEY,
        "entry_file": entry_file,
        "entry_url": f"{OVERVIEW_URL_PREFIX}/{entry_file}",
        "chunks": chunks,
        "css": styles,
        "decoded_js_bytes": sum(int(chunk["bytes"]) for chunk in chunks),
        "decoded_css_bytes": sum(int(style["bytes"]) for style in styles),
        "budget_bytes": OVERVIEW_JS_BUDGET,
        "gzip_budget_bytes": OVERVIEW_JS_GZIP_BUDGET,
        "css_budget_bytes": OVERVIEW_CSS_BUDGET,
    }


def _metric_int(record: Mapping[str, Any], field: str) -> int:
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise OverviewBundleError(f"overview metrics field {field} is not a byte count")
    return value


def _metric_text(record: Mapping[str, Any], field: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value:
        raise OverviewBundleError(f"overview metrics field {field} is missing")
    return value


def overview_build_metrics(directory: Path | None = None) -> dict[str, Any]:
    """Verify the shipped build-time JavaScript metrics against installed bytes.

    The pinned Node build writes ``bundle-metrics.json`` next to the bundle: the
    entry, every distinct reachable JavaScript URL, each file's decoded and
    ``node:zlib`` level-6 gzip bytes and SHA-256, the two totals, the frozen
    caps and the built module inventory. This function re-reads the installed
    files and rejects metrics that do not describe exactly those bytes, so the
    recorded gate can only pass on the artifact the image actually ships.
    """
    root = directory or OVERVIEW_STATIC_DIR
    metrics_path = root / OVERVIEW_BUNDLE_METRICS_FILE
    try:
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise OverviewBundleError(f"cannot read the build metrics: {metrics_path}") from error
    if not isinstance(metrics, Mapping):
        raise OverviewBundleError("the overview build metrics are not an object")

    expected_caps = {
        "decodedJsBytes": OVERVIEW_JS_BUDGET,
        "gzipJsBytes": OVERVIEW_JS_GZIP_BUDGET,
        "decodedCssBytes": OVERVIEW_CSS_BUDGET,
    }
    if metrics.get("caps") != expected_caps:
        raise OverviewBundleError(
            f"the build metrics caps {metrics.get('caps')!r} do not match {expected_caps!r}"
        )

    for field in ("node", "zlib", "entry_file"):
        _metric_text(metrics, field)

    files = metrics.get("files")
    if not isinstance(files, list) or not files:
        raise OverviewBundleError("the build metrics carry no JavaScript inventory")
    modules = metrics.get("modules")
    if not isinstance(modules, list) or not all(isinstance(item, str) for item in modules):
        raise OverviewBundleError("the build metrics carry no module inventory")

    seen: set[str] = set()
    decoded = 0
    gzipped = 0
    for record in files:
        if not isinstance(record, Mapping):
            raise OverviewBundleError("the build metrics have a malformed file record")
        file = _metric_text(record, "file")
        url = _metric_text(record, "url")
        sha256 = _metric_text(record, "sha256")
        if file in seen:
            raise OverviewBundleError(f"the build metrics count {file} more than once")
        seen.add(file)
        if url != f"{OVERVIEW_URL_PREFIX}/{file}":
            raise OverviewBundleError(f"the build metrics URL for {file} is not same-origin")
        path = root / file
        if not path.is_file():
            raise OverviewBundleError(f"the metrics name a missing installed file: {file}")
        data = path.read_bytes()
        size = _metric_int(record, "bytes")
        if size != len(data):
            raise OverviewBundleError(f"the metrics size for {file} does not match installed bytes")
        if hashlib.sha256(data).hexdigest() != sha256:
            raise OverviewBundleError(f"the metrics hash for {file} does not match installed bytes")
        decoded += size
        gzipped += _metric_int(record, "gzipBytes")

    if _metric_int(metrics, "decodedJsBytes") != decoded:
        raise OverviewBundleError(
            "the recorded decoded total is not the sum of the installed files"
        )
    if _metric_int(metrics, "gzipJsBytes") != gzipped:
        raise OverviewBundleError("the recorded gzip total is not the sum of the installed files")
    return dict(metrics)


def overview_entry_url(directory: Path | None = None) -> str:
    """The same-origin URL of the manifest-selected overview entry."""
    return str(overview_bundle(directory)["entry_url"])
