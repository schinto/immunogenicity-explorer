"""Overview dashboard projection (spec 004, slice 1).

One Python service builds every filtered result from A's complete, verified
snapshot. Both `GET /overview` (Jinja) and `GET /overview/data` (JSON) call the
same functions, so the native and data paths cannot drift. This slice exposes
C1, C6, the canonical query/chips state and the shared observation projection;
later slices phase in the remaining panels without changing this computation.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from urllib.parse import quote

from ida.data_v2 import ProjectedRow, Snapshot

#: Frozen success-schema version.
VIEW_VERSION = 1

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

#: Display names for query chips and native controls.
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
GAP_LABELS: dict[str, str] = {
    "assay_description": "Assay description",
    "assay_sensitivity": "Assay sensitivity or calculation",
    "nab": "NAb data",
    "titers": "Titers",
    "pk_impact": "PK impact",
    "efficacy_impact": "Efficacy impact",
    "hypersensitivity": "Hypersensitivity or injection site reactions",
}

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

#: Human-readable state labels (R7/R8 must stay distinct).
STATE_LABELS: dict[str, str] = {
    "reported": "Reported",
    "zero_positive": "0 positive",
    "not_tested": "Not tested",
    "not_reported": "Not reported",
    "documented": "Documented",
    "investigated_without_effect": "Investigated without effect",
    "inconclusive": "Inconclusive",
}

#: Source-row diagnostic order and display names.
DIAGNOSTIC_LABELS: tuple[tuple[str, str], ...] = (
    ("missing_ada_n", "Source rows without an ADA denominator"),
    ("excluded_exposure", "Source rows with excluded exposure status"),
    ("null_cohort_key", "Source rows without a cohort key"),
    ("discrepancy_over_0_5_through_2_pp", "Exposed rows with a discrepancy over 0.5 to 2 pp"),
    ("discrepancy_over_2_pp", "Exposed rows with a discrepancy over 2 pp"),
)

#: The frozen IDC selection rule label.
RULE_LABEL = "Highest reported value per cohort (IDC rule)"

#: The exact source-link matchers of spec 004 revision 2.
_NCT = re.compile(r"NCT[0-9]{8}")
_EUDRACT = re.compile(r"[0-9]{4}-[0-9]{6}-[0-9]{2}")
_DOI = re.compile(r"10\.[0-9]{4,9}/[-A-Za-z0-9._;()/+:]+")
_YEAR = re.compile(r"(?:19|20)[0-9]{2}")

#: Exact source types that may produce a link.
_NCT_SOURCE = "Clinicaltrials.gov"
_EUDRACT_SOURCE = "EU Clinical Trials Register"
_DOI_SOURCE = "Journal Article"


class InvalidFiltersError(ValueError):
    """One or more query fields are unknown, repeated or not accepted."""

    def __init__(self, fields: Iterable[str]) -> None:
        self.fields = sorted(set(fields))
        super().__init__("invalid overview filters: " + ", ".join(self.fields))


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


def parse_structure(items: Sequence[tuple[str, str]]) -> dict[str, str]:
    """Validate snapshot-independent query syntax and return nonempty values.

    Unknown keys, repeated keys and invalid static values are contract errors.
    Empty values are how a native form leaves a control unselected, so they are
    normalized to omission. Category values are validated later against the
    unfiltered snapshot.
    """
    seen: dict[str, str] = {}
    fields: set[str] = set()
    for name, value in items:
        if name not in PARAM_ORDER:
            fields.add(name)
            continue
        if name in seen:
            fields.add(name)
            continue
        seen[name] = value
    for name, value in seen.items():
        if value and name in STATIC_CHOICES and value not in STATIC_CHOICES[name]:
            fields.add(name)
    if fields:
        raise InvalidFiltersError(fields)

    return {name: value for name, value in seen.items() if value}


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


def facet_vocabulary(snapshot: Snapshot) -> dict[str, list[str]]:
    """The accepted category values offered by the complete unfiltered snapshot."""
    vocabulary: dict[str, list[str]] = {}
    for facet in FACET_PARAMS:
        values: set[str] = set()
        for row in snapshot.rows:
            values.add(_facet_value(row, facet))
        vocabulary[facet] = sorted(values)
    return vocabulary


def ada_bin(rate_pct: Decimal) -> str:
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
        rate = row.derived["ada_rate_percent"]
        assert isinstance(rate, Decimal)
        if ada_bin(rate) != params["ada_bin"]:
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


def _observation(row: ProjectedRow) -> dict[str, object]:
    """Project one selected row onto the frozen `Observation` shape."""
    derived = row.derived
    cohort_key = derived["cohort_key"]
    assert isinstance(cohort_key, list)
    n = derived["ada_n"]
    x = derived["ada_x"]
    rate = derived["ada_rate_percent"]
    wilson = derived["wilson95"]
    assert isinstance(n, int)
    assert isinstance(x, int)
    assert isinstance(rate, Decimal)
    assert isinstance(wilson, list)
    inn = row.clinical["Molecule Assessed for ADA INN Name"].strip()
    flagged = derived["ada_discrepancy_flag"] is True
    return {
        "source_index": row.source_index,
        "cohort_key": list(cohort_key),
        "inn": inn or None,
        "x": x,
        "n": n,
        "rate_pct": rate,
        "wilson95_pct": list(wilson),
        "source_rate_pct": derived["source_ada_percent"] if flagged else None,
        "discrepancy_pp": derived["ada_discrepancy_pp"] if flagged else None,
        "small": n < 10,
        "source": _source(row.clinical),
    }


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
    totals = dict.fromkeys(
        (
            "missing_ada_n",
            "excluded_exposure",
            "null_cohort_key",
            "discrepancy_over_0_5_through_2_pp",
            "discrepancy_over_2_pp",
        ),
        0,
    )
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
        if derived["exposure"] != "exposed" or derived["count_issue"] is not None:
            continue
        if derived["ada_discrepancy_flag"] is not True:
            continue
        difference = derived["ada_discrepancy_pp"]
        assert isinstance(difference, Decimal)
        if difference > 2:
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


def build_payload(snapshot: Snapshot, filters: OverviewFilters) -> dict[str, object]:
    """Build the complete `/overview/data` success object (slice-1 panels)."""
    exposed = _selected_rows(snapshot, filters, "exposed")
    naive = _selected_rows(snapshot, filters, "naive") if filters.baseline else []
    observations = [
        _observation(row) for row in sorted([*exposed, *naive], key=lambda row: row.source_index)
    ]
    c1 = _c1(exposed)
    return {
        "view_version": VIEW_VERSION,
        "dataset_version": snapshot.dataset_version,
        "query": dict(filters.params),
        "state": "ready" if c1["cohorts"] else "empty",
        "observations": observations,
        "panels": {
            "c1": c1,
            "c6": _c6(exposed, _source_diagnostics(snapshot, filters)),
            "c7": _c7(filters, naive),
        },
    }
