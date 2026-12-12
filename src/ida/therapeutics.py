"""Shared therapeutic identity, state and native evidence service (spec 005).

One server-owned resolver builds the assessed-INN index from A's verified
snapshot and serves the directory, the detail routes and the cohort-table
evidence links. Slice 3 adds E4 reference/biosimilar pairs and E6's reuse of C4's
matching; panel E8, the successful `/data` body and the enhanced view remain
later slices and are deliberately absent here.

The index is metadata about the assessed INN: it is independent of filters,
exposure partitions, ADA availability and the success of the therapeutic join.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote, urlencode

from ida import idc_manifest

#: The 002 projection helpers are private to the data layer by convention but
#: are the single frozen rule set; E reuses them instead of growing a second
#: parser for counts, percentages, NAb and titer reporting.
from ida.data_v2 import (
    _TITER_RESULT,
    ProjectedRow,
    Snapshot,
    _parse_ascii_count,
    _parse_source_percent,
    _parse_strict_csv,
    read_verified_bytes,
)

#: C's frozen trial-year rule lives in the overview service; E reuses it by
#: reference so a four-digit year means exactly the same thing on both pages.
from ida.overview import (
    _c4 as _overview_c4,
)
from ida.overview import (
    _conflicting_arm_keys,
    _exact_rate,
    _fraction_to_decimal,
    _hypersensitivity_state,
    _source,
    trial_year,
)

#: Sentinel for a missing facet value, matching C's frozen convention.
MISSING = "~missing"

#: The only display label for a missing category value.
MISSING_LABEL = "Not reported"

#: Canonical detail query names and their default omission rules.
PARAM_ORDER: tuple[str, ...] = (
    "product",
    "indication",
    "route",
    "baseline",
    "hide_small",
    "year_from",
    "year_to",
    "comparison",
)

#: Comparison modes are presentation state; `both` is the default and is omitted.
COMPARISON_MODES: tuple[str, ...] = ("head-to-head", "originator-only", "both")
DEFAULT_COMPARISON = "both"

#: ASCII four-digit years, inclusive bounds of the frozen contract.
_YEAR = re.compile(r"[0-9]{4}")
YEAR_LOW = 1900
YEAR_HIGH = 2099

#: Small-cohort threshold of C's disclosure rule.
SMALL_COHORT = 10


def inn_slug(value: str) -> str:
    """Return the frozen slug: ASCII lowercase, non-`[a-z0-9]` runs to `-`.

    Only `A`-`Z` are lowercased; other letters remain non-ASCII and become a
    separator. Boundary separators are trimmed and an empty result stays empty.
    """
    lowered = "".join(chr(ord(char) + 32) if "A" <= char <= "Z" else char for char in value)
    slug = "".join(char if ("a" <= char <= "z" or "0" <= char <= "9") else "-" for char in lowered)
    return "-".join(part for part in slug.split("-") if part)


@dataclass(frozen=True)
class TherapeuticProduct:
    """One assessed product ID of an INN, with its assessed trade-name spellings."""

    product_id: str
    trade_names: tuple[str, ...]

    @property
    def label(self) -> str:
        """A stable human label without inventing a trade name."""
        if self.trade_names:
            return f"{self.product_id} \u2014 {self.trade_names[0]}"
        return self.product_id


@dataclass(frozen=True)
class TherapeuticIdentity:
    """One distinct assessed INN and its canonical directory/detail URL."""

    inn: str
    labels: tuple[str, ...]
    slug: str
    products: tuple[TherapeuticProduct, ...]
    trade_names: tuple[str, ...]

    @property
    def href(self) -> str:
        """The canonical detail URL of this identity."""
        return f"/therapeutics/{self.slug}"


@dataclass(frozen=True)
class ExcludedIdentity:
    """An assessed INN that has no unambiguous canonical URL."""

    inn: str
    labels: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class IdentityIndex:
    """The assessed-INN index shared by the directory, detail and cohort links."""

    entries: tuple[TherapeuticIdentity, ...]
    excluded: tuple[ExcludedIdentity, ...]
    _by_slug: dict[str, TherapeuticIdentity] = field(repr=False, compare=False)
    _by_inn: dict[str, TherapeuticIdentity | None] = field(repr=False, compare=False)

    @property
    def diagnostics(self) -> dict[str, int]:
        """Distinct excluded INNs, counted separately by reason, never by search."""
        empty = sum(1 for item in self.excluded if item.reason == "empty-slug")
        colliding = sum(1 for item in self.excluded if item.reason == "colliding-slug")
        return {"empty_slug_inns": empty, "colliding_inns": colliding}

    def entry_for_inn(self, inn: str | None) -> TherapeuticIdentity | None:
        """Resolve an exact-case assessed INN, or `None` when it has no URL."""
        if inn is None:
            return None
        return self._by_inn.get(inn.strip())

    def href_for_inn(self, inn: str | None) -> str | None:
        """Return the canonical detail URL of a linkable assessed INN."""
        entry = self.entry_for_inn(inn)
        return None if entry is None else entry.href

    def resolve_slug(self, slug: str) -> TherapeuticIdentity | None:
        """Resolve an exact canonical slug; colliding, empty or other slugs miss."""
        return self._by_slug.get(slug)

    def search(self, query: str | None) -> tuple[TherapeuticIdentity, ...]:
        """Filter the linked INNs once each by a trimmed, case-folded substring."""
        needle = (query or "").strip().casefold()
        if not needle:
            return self.entries
        matches = []
        for entry in self.entries:
            if needle in entry.inn.casefold():
                matches.append(entry)
                continue
            if any(needle in name.casefold() for name in entry.trade_names):
                matches.append(entry)
        return tuple(matches)


def build_identity_index(snapshot: Snapshot) -> IdentityIndex:
    """Build the index from every source row, before any filter or partition.

    The key is the boundary-trimmed assessed INN, compared case exactly. The
    original source spelling is kept as a label. Product IDs are keys within one
    INN only, so sharing an ID never merges two assessed INNs. Blank INN cells
    are not an identity and are skipped.
    """
    labels: dict[str, set[str]] = {}
    products: dict[str, dict[str, set[str]]] = {}
    for row in snapshot.rows:
        raw = row.clinical.get("Molecule Assessed for ADA INN Name", "")
        inn = raw.strip()
        if not inn:
            continue
        labels.setdefault(inn, set()).add(raw)
        # The product ID is a key and is boundary-trimmed. The trade label is
        # display text: keep the literal nonblank source spelling (including any
        # surrounding whitespace) and normalize only for search.
        product_id = row.clinical.get("Therapeutic Assessed for ADA ID", "").strip()
        trade_name = row.clinical.get("Therapeutic Assessed for ADA Trade name", "")
        product_set = products.setdefault(inn, {}).setdefault(product_id, set())
        if trade_name.strip():
            product_set.add(trade_name)

    slug_groups: dict[str, list[str]] = {}
    empty: list[str] = []
    for inn in labels:
        slug = inn_slug(inn)
        if not slug:
            empty.append(inn)
        else:
            slug_groups.setdefault(slug, []).append(inn)

    excluded: list[ExcludedIdentity] = []
    for inn in empty:
        excluded.append(
            ExcludedIdentity(inn=inn, labels=tuple(sorted(labels[inn])), reason="empty-slug")
        )
    for inns in slug_groups.values():
        if len(inns) > 1:
            for inn in inns:
                excluded.append(
                    ExcludedIdentity(
                        inn=inn,
                        labels=tuple(sorted(labels[inn])),
                        reason="colliding-slug",
                    )
                )

    entries: list[TherapeuticIdentity] = []
    by_slug: dict[str, TherapeuticIdentity] = {}
    by_inn: dict[str, TherapeuticIdentity | None] = {}
    for inn in sorted(labels):
        slug = inn_slug(inn)
        if not slug or len(slug_groups[slug]) > 1:
            by_inn[inn] = None
            continue
        product_map = products.get(inn, {})
        product_entries = tuple(
            TherapeuticProduct(
                product_id=product_id,
                trade_names=tuple(sorted(product_map[product_id])),
            )
            for product_id in sorted(product_map)
            if product_id
        )
        trade_names = tuple(sorted({name for names in product_map.values() for name in names}))
        entry = TherapeuticIdentity(
            inn=inn,
            labels=tuple(sorted(labels[inn])),
            slug=slug,
            products=product_entries,
            trade_names=trade_names,
        )
        entries.append(entry)
        by_slug[slug] = entry
        by_inn[inn] = entry
    for inn in labels:
        by_inn.setdefault(inn, None)

    excluded.sort(key=lambda item: (item.reason, item.inn))
    return IdentityIndex(
        entries=tuple(entries),
        excluded=tuple(excluded),
        _by_slug=by_slug,
        _by_inn=by_inn,
    )


def facet_key(value: str | None) -> str:
    """The exact facet key, mapping blank or unavailable values to `~missing`."""
    return MISSING if not (value or "").strip() else str(value)


def facet_values(snapshot: Snapshot, inn: str, field: str) -> tuple[str, ...]:
    """Unfiltered, code-point ordered vocabulary with `~missing` last."""
    values: set[str] = set()
    for row in snapshot.rows:
        if row.clinical.get("Molecule Assessed for ADA INN Name", "").strip() != inn:
            continue
        values.add(facet_key(row.clinical.get(field)))
    return tuple(sorted(values - {MISSING})) + ((MISSING,) if MISSING in values else ())


def year_key(row: ProjectedRow) -> str:
    """Reuse C's trial-year rule: first four characters of `Trial Start Date`.

    The rule does not trim the field and accepts only a literal `19xx`/`20xx`
    prefix; anything else is the shared `~missing` sentinel. Delegating keeps E
    and C identical instead of maintaining a second year parser.
    """
    return trial_year(row.clinical.get("Trial Start Date", ""))


@dataclass(frozen=True)
class DetailFilters:
    """One validated detail query in canonical form."""

    product: str | None = None
    indication: str | None = None
    route: str | None = None
    baseline: bool = False
    hide_small: bool = False
    year_from: str | None = None
    year_to: str | None = None
    comparison: str = DEFAULT_COMPARISON

    @property
    def has_active_filters(self) -> bool:
        """Whether any scientific filter is active, so R11's banner must show.

        Comparison mode is presentation state and never triggers R11 alone; a
        nondefault mode is rejected outright until E4 exists, so it is excluded
        here rather than silently treated as a filter.
        """
        return any(
            (
                self.product,
                self.indication,
                self.route,
                self.baseline,
                self.hide_small,
                self.year_from,
                self.year_to,
            )
        )

    def as_query(self) -> dict[str, str]:
        """Return only non-default values, in the frozen parameter order."""
        values: dict[str, str] = {}
        if self.product:
            values["product"] = self.product
        if self.indication:
            values["indication"] = self.indication
        if self.route:
            values["route"] = self.route
        if self.baseline:
            values["baseline"] = "1"
        if self.hide_small:
            values["hide_small"] = "1"
        if self.year_from:
            values["year_from"] = self.year_from
        if self.year_to:
            values["year_to"] = self.year_to
        if self.comparison != DEFAULT_COMPARISON:
            values["comparison"] = self.comparison
        return {name: values[name] for name in PARAM_ORDER if name in values}


class InvalidDetailFilters(ValueError):
    """Structural or vocabulary validation rejected a detail query."""

    def __init__(self, fields: list[str]) -> None:
        self.fields = fields
        super().__init__("Invalid therapeutic filters")


#: The five linked-focus kinds in frozen entry order (spec 005, `Focus`).
FOCUS_KINDS: tuple[str, ...] = ("trial", "product", "indication", "route", "year")
#: The transient native form fields of one focus pair; never canonical state.
FOCUS_PARAMS: tuple[str, ...] = ("focus_kind", "focus_value")
_FOCUS_YEAR_RANGE = re.compile(r"([0-9]{4})\.\.([0-9]{4})")


def _invalid_year(value: str) -> bool:
    """True unless the value is exactly a four-digit ASCII year in range."""
    return not (_YEAR.fullmatch(value) and YEAR_LOW <= int(value) <= YEAR_HIGH)


def parse_detail_query(
    pairs: list[tuple[str, str]] | tuple[tuple[str, str], ...],
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
) -> DetailFilters:
    """Validate a detail query against the INN's unfiltered vocabulary.

    Unknown keys, repeated keys and invalid non-empty values are rejected with
    distinct field names only. Blank optional form fields mean unset, so a
    submitted form with empty selects is the default state. Non-default
    comparison modes are accepted vocabulary; hiding them for INNs without E4
    belongs to the evidence slice.
    """
    invalid: set[str] = set()
    seen: set[str] = set()
    values: dict[str, str] = {}
    for key, value in pairs:
        if key in FOCUS_PARAMS:
            # Transient linked-focus fields are validated separately and never
            # part of the canonical query; they are not scientific filters.
            continue
        if key not in PARAM_ORDER:
            invalid.add(key)
            continue
        if key in seen:
            invalid.add(key)
        seen.add(key)
        values[key] = value

    product = values.get("product", "").strip()
    if product and product not in {item.product_id for item in entry.products}:
        invalid.add("product")

    indications = facet_values(snapshot, entry.inn, "Disease Indication Category")
    indication = values.get("indication", "")
    if indication.strip() and indication not in indications:
        invalid.add("indication")

    routes = facet_values(snapshot, entry.inn, "Therapeutic Route of Administration")
    route = values.get("route", "")
    if route.strip() and route not in routes:
        invalid.add("route")

    flags: dict[str, bool] = {}
    for name in ("baseline", "hide_small"):
        raw = values.get(name, "").strip()
        if raw and raw != "1":
            invalid.add(name)
        flags[name] = raw == "1"

    years: dict[str, str | None] = {}
    for name in ("year_from", "year_to"):
        raw = values.get(name, "").strip()
        if raw and _invalid_year(raw):
            invalid.add(name)
        years[name] = raw or None

    if years["year_from"] and years["year_to"] and years["year_from"] > years["year_to"]:
        invalid.update({"year_from", "year_to"})

    comparison = values.get("comparison", "").strip() or DEFAULT_COMPARISON
    if comparison not in COMPARISON_MODES:
        invalid.add("comparison")
    elif comparison != DEFAULT_COMPARISON and not _e4_eligible(entry, snapshot):
        # Without eligible E4 the page shows none and only the default
        # presentation is accepted; a mode-only change never reaches the page.
        invalid.add("comparison")

    if invalid:
        raise InvalidDetailFilters(sorted(invalid))
    return DetailFilters(
        product=product or None,
        indication=indication or None,
        route=route or None,
        baseline=flags["baseline"],
        hide_small=flags["hide_small"],
        year_from=years["year_from"],
        year_to=years["year_to"],
        comparison=comparison,
    )


def selected_rows(
    snapshot: Snapshot, entry: TherapeuticIdentity, filters: DetailFilters
) -> list[ProjectedRow]:
    """Rows of one INN in the visible partition after the active facets.

    AND across active facets; selected timepoint only; exposed by default and
    exposed plus naive with `baseline=1`. A year bound omits unknown-year rows.
    """
    rows: list[ProjectedRow] = []
    exposures = {"exposed", "naive"} if filters.baseline else {"exposed"}
    for row in snapshot.rows:
        if row.clinical.get("Molecule Assessed for ADA INN Name", "").strip() != entry.inn:
            continue
        if not row.derived.get("selected_timepoint"):
            continue
        if row.derived.get("exposure") not in exposures:
            continue
        if filters.product and row.clinical.get("Therapeutic Assessed for ADA ID", "").strip() != (
            filters.product
        ):
            continue
        if filters.indication and (
            facet_key(row.clinical.get("Disease Indication Category")) != filters.indication
        ):
            continue
        if filters.route and (
            facet_key(row.clinical.get("Therapeutic Route of Administration")) != filters.route
        ):
            continue
        n = row.derived.get("ada_n")
        if filters.hide_small and isinstance(n, int) and n < SMALL_COHORT:
            continue
        if filters.year_from or filters.year_to:
            year = year_key(row)
            if year == MISSING:
                continue
            if filters.year_from and year < filters.year_from:
                continue
            if filters.year_to and year > filters.year_to:
                continue
        rows.append(row)
    return rows


def detail_state(rows: list[ProjectedRow]) -> str:
    """The native state name: `empty` only when no selected cohort remains."""
    return "empty" if not rows else "ready"


def canonical_query(filters: DetailFilters) -> dict[str, str]:
    """The canonical, default-omitting query of one validated detail state."""
    return filters.as_query()


def detail_url(entry: TherapeuticIdentity, filters: DetailFilters | None = None) -> str:
    """A canonical detail URL, with only non-default parameters."""
    if filters is None:
        return entry.href
    query = filters.as_query()
    if not query:
        return entry.href
    return f"{entry.href}?{urlencode(query)}"


def filter_chips(entry: TherapeuticIdentity, filters: DetailFilters) -> list[dict[str, str]]:
    """One removable chip per active filter, in canonical order.

    The start/end years are a single removable range chip: removing it drops
    both bounds while every other active filter (and any permitted presentation
    state) stays in the canonical target URL.
    """
    labels: list[tuple[str, tuple[str, ...]]] = []
    for item in entry.products:
        if item.product_id == filters.product:
            labels.append((item.label, ("product",)))
            break
    for name, label in (
        ("indication", "Indication"),
        ("route", "Route"),
    ):
        value = getattr(filters, name)
        if value:
            shown = MISSING_LABEL if value == MISSING else value
            labels.append((f"{label}: {shown}", (name,)))
    if filters.baseline:
        labels.append(("Therapeutic-naive baseline", ("baseline",)))
    if filters.hide_small:
        labels.append(("Hide small cohorts", ("hide_small",)))
    if filters.year_from and filters.year_to:
        labels.append(
            (f"Years: {filters.year_from}\u2013{filters.year_to}", ("year_from", "year_to"))
        )
    elif filters.year_from:
        labels.append((f"Years: from {filters.year_from}", ("year_from", "year_to")))
    elif filters.year_to:
        labels.append((f"Years: to {filters.year_to}", ("year_from", "year_to")))
    chips = []
    for label, names in labels:
        query = filters.as_query()
        for name in names:
            query.pop(name, None)
        href = entry.href + ("?" + urlencode(query) if query else "")
        chips.append(
            {
                "name": names[0] if len(names) == 1 else "year",
                "label": label,
                "remove_href": href,
            }
        )
    return chips


def _text(value: str | None) -> str | None:
    """Original source text when present, otherwise null; never trimmed in output."""
    return value if value is not None and value.strip() else None


def _trimmed(value: str | None) -> str | None:
    """The exact trimmed key, or null when the field is blank."""
    if value is None:
        return None
    text = value.strip()
    return text or None


def _number(value: object) -> object:
    """A JSON-compatible finite number for a projected Decimal/None."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, list):
        return [_number(item) for item in value]
    return value


def _horizon_days(raw: str) -> int | None:
    """Nonnegative whole days from the reported-up-to field; anything else null."""
    text = raw.strip()
    if not text.isascii() or not text.isdigit():
        return None
    return int(text)


def _titer_object(row: ProjectedRow, denominator_field: str, average_field: str) -> dict[str, Any]:
    """One titer field pair using A's reporting rule, never a derived titer."""
    average = row.clinical.get(average_field, "")
    raw = average.strip()
    if raw and _TITER_RESULT.fullmatch(raw) is not None:
        state = "reported"
    elif raw.casefold() == "not tested":
        state = "not_tested"
    else:
        state = "not_reported"
    return {
        "state": state,
        "n": _parse_ascii_count(row.clinical.get(denominator_field, "")),
        "average_text": _text(average),
    }


def _impact_object(row: ProjectedRow, field: str, key: str) -> dict[str, Any]:
    return {
        "state": str(row.derived.get(key) or "not_reported"),
        "source_text": _text(row.clinical.get(field)),
    }


def observation_panel(row: ProjectedRow) -> dict[str, Any]:
    """The frozen Observation table for one source row (native and wire shape)."""
    clinical = row.clinical
    derived = row.derived
    flagged = derived.get("ada_discrepancy_flag") is True
    # NAb counts are their own source fields. Parse each independently with A's
    # ASCII integer rule; a missing or invalid denominator never borrows the ADA
    # or titer denominator, and an absent value is null, never zero.
    nab_n = _parse_ascii_count(clinical.get("Number of patients analyzed for nADA", ""))
    nab_x = _parse_ascii_count(clinical.get("Number of patients with nADAs", ""))
    bounds = derived.get("wilson95")
    wilson = bounds if isinstance(bounds, list) else [None, None]
    ada_n = derived.get("ada_n")
    return {
        "source_index": row.source_index,
        "x": derived.get("ada_x"),
        "n": derived.get("ada_n"),
        "rate_pct": _number(derived.get("ada_rate_percent")),
        "wilson_lo_pct": _number(wilson[0]),
        "wilson_hi_pct": _number(wilson[1]),
        "cohort_key": derived.get("cohort_key"),
        "exposure": derived.get("exposure"),
        "product_id": _trimmed(clinical.get("Therapeutic Assessed for ADA ID")),
        "trade_name": _text(clinical.get("Therapeutic Assessed for ADA Trade name")),
        "trial_id": _trimmed(clinical.get("Trial ID")),
        "trial_start_date": _text(clinical.get("Trial Start Date")),
        "start_year": year_key(row),
        "arm_description": _text(clinical.get("Trial Arm Description")),
        "timepoint_text": _text(clinical.get("Trial Arm Timepoint Description")),
        "horizon_days": _horizon_days(
            clinical.get("Immunogenicity Assessment Reported Up To (Days)", "")
        ),
        "indication": facet_key(clinical.get("Disease Indication Category")),
        "route": facet_key(clinical.get("Therapeutic Route of Administration")),
        "indication_description": _text(clinical.get("Disease Indication Description")),
        "population": _text(clinical.get("Patient Population")),
        "dose_text": _text(clinical.get("Dosing Description")),
        "schedule_text": _text(clinical.get("Therapeutic Dosing Schedule Description")),
        "co_medication": _text(clinical.get("Co-administered drugs")),
        "assay_description": _text(clinical.get("ADA detection assay used")),
        "assay_sensitivity": _text(clinical.get("ADA assay sensitivity or calculation")),
        "small": None if not isinstance(ada_n, int) else ada_n < 10,
        "source": _source(clinical),
        "source_rate_pct": _number(derived.get("source_ada_percent")) if flagged else None,
        "discrepancy_pp": _number(derived.get("ada_discrepancy_pp")) if flagged else None,
        "assay_state": str(derived.get("assay_reporting") or "not_reported"),
        "nab": {
            "state": str(derived.get("nab_reporting") or "not_reported"),
            "x": nab_x,
            "n": nab_n,
            "source_pct": _number(
                _parse_source_percent(clinical.get("Frequency nADA+ patients reported", ""))
            ),
            "detection_text": _text(clinical.get("nADAs detected")),
        },
        "ada_titer": _titer_object(
            row, "Number of patients analyzed for ADA titers", "Average ADA titers"
        ),
        "nab_titer": _titer_object(
            row, "Number of patients analyzed for nADAs titers", "Average nADA's titers"
        ),
        "hypersensitivity": {
            "state": _hypersensitivity_state(row),
            "source_pct": _number(
                _parse_source_percent(
                    clinical.get(
                        "Frequency of patients with hypersensitivity or injection site reactions",
                        "",
                    )
                )
            ),
        },
        "pk_impact": _impact_object(row, "ADA interpreted to impact PK", "pk_impact"),
        "efficacy_impact": _impact_object(
            row, "ADA interpreted to impact Efficacy", "efficacy_impact"
        ),
    }


#: Display order of the E1 product attributes and their joined A headers.
E1_ATTRIBUTES: tuple[tuple[str, str], ...] = (
    ("modality", "Protein Modality"),
    ("species", "Species"),
    ("backbone", "Antibody Backbone"),
    ("fc_modifications", "Fc Modifications"),
    ("conjugate_modification", "Conjugate Modification"),
    ("conjugate_description", "Conjugate Description"),
    ("target", "Target(s) (Protein/Molecule)"),
    ("mechanism", "Mechanism of Action"),
    ("fda_approved", "FDA approved"),
    ("first_fda_approval", "First FDA approval"),
    ("eu_approval", "EU approval"),
    ("first_eu_approval", "First EU approval"),
    ("biosimilar", "Labelled as Biosimilar?"),
    ("progeny_of", "Progeny of"),
)


def _product_metadata(rows: list[ProjectedRow]) -> dict[str, str] | None:
    """The one unambiguous joined therapeutic row for a product, else null."""
    values: set[tuple[tuple[str, str], ...]] = set()
    for row in rows:
        if row.derived.get("therapeutic_join_issue") is not None:
            return None
        if row.therapeutic is not None:
            values.add(tuple(sorted(row.therapeutic.items())))
    if len(values) != 1:
        return None
    return dict(next(iter(values)))


def _attribute(metadata: dict[str, str] | None, field: str) -> str | None:
    if metadata is None:
        return None
    value = metadata.get(field)
    return value if value is not None and value.strip() else None


def _case_variants(groups: list[tuple[str, list[str]]]) -> list[dict[str, Any]]:
    """Case-only spelling variants per displayed field, exact ascending order.

    Each case-insensitive bucket is its own group. A field can therefore carry
    two unrelated variant families (for example two different trade names, each
    spelled in two cases) and they are never merged into one list.
    """
    variants: list[dict[str, Any]] = []
    for field_name, values in groups:
        buckets: dict[str, set[str]] = {}
        for value in values:
            buckets.setdefault(value.casefold(), set()).add(value)
        chosen = [sorted(bucket) for bucket in buckets.values() if len(bucket) > 1]
        for values_in_bucket in sorted(chosen):
            variants.append({"field": field_name, "values": values_in_bucket})
    return variants


def _relation_href(
    index: IdentityIndex, entry: TherapeuticIdentity, product_id: str, inn_by_product
) -> str | None:
    inns = inn_by_product.get(product_id, set())
    if len(inns) != 1:
        return None
    target_inn = next(iter(inns))
    related = index.entry_for_inn(target_inn)
    if related is None:
        return None
    return f"{related.href}?product={quote(product_id, safe='')}"


def _relation_entries(
    rows: list[ProjectedRow], snapshot: Snapshot
) -> dict[str, list[dict[str, Any]]]:
    """Parent/sibling/child relations keyed by product, only when unambiguous.

    Facts are gathered from every source row of the snapshot, so a product's
    parent, sibling and child keep their exact IDs when they belong to another
    assessed INN. Only products assessed under the current identity receive a
    relation list. One conflicting metadata value or an unjoined source row makes
    the product's facts unavailable instead of guessing.
    """
    assessed_products = {
        product_id
        for row in rows
        if (product_id := _trimmed(row.clinical.get("Therapeutic Assessed for ADA ID"))) is not None
    }
    facts: dict[str, dict[str, set[str]]] = {}
    ambiguous_products: set[str] = set()
    for row in snapshot.rows:
        metadata = row.therapeutic
        product_id = _trimmed(row.clinical.get("Therapeutic Assessed for ADA ID"))
        if product_id is None:
            continue
        if metadata is None or row.derived.get("therapeutic_join_issue") is not None:
            ambiguous_products.add(product_id)
            continue
        facts.setdefault(product_id, {"biosimilar": set(), "progeny": set()})
        facts[product_id]["biosimilar"].add(
            metadata.get("Labelled as Biosimilar?", "").strip().casefold()
        )
        facts[product_id]["progeny"].add(metadata.get("Progeny of", "").strip())

    parents: dict[str, str] = {}
    children: dict[str, list[str]] = {}
    ambiguous: set[str] = set(ambiguous_products)
    for product_id, item in facts.items():
        if len(item["biosimilar"]) != 1 or len(item["progeny"]) != 1:
            ambiguous.add(product_id)
            continue
        biosimilar = next(iter(item["biosimilar"]))
        progeny = next(iter(item["progeny"]))
        if biosimilar == "yes" and progeny:
            parents[product_id] = progeny
            children.setdefault(progeny, []).append(product_id)

    relations: dict[str, list[dict[str, Any]]] = {}
    for product_id in assessed_products:
        item = facts.get(product_id)
        if item is None or product_id in ambiguous:
            continue
        entries: list[tuple[str, str]] = []
        biosimilar = next(iter(item["biosimilar"]))
        progeny = next(iter(item["progeny"]))
        if biosimilar == "yes" and product_id in parents:
            entries.append((parents[product_id], "originator"))
            for sibling in children.get(parents[product_id], []):
                if sibling != product_id:
                    entries.append((sibling, "biosimilar"))
        elif biosimilar == "no":
            for child in children.get(product_id, []):
                entries.append((child, "biosimilar"))
        seen: set[tuple[str, str]] = set()
        unique = [entry for entry in entries if not (entry in seen or seen.add(entry))]
        relations[product_id] = [
            {"product_id": related_id, "role": role} for related_id, role in sorted(unique)
        ]
    return relations


def _e1(entry: TherapeuticIdentity, snapshot: Snapshot, index: IdentityIndex) -> dict[str, Any]:
    rows = [
        row
        for row in snapshot.rows
        if (row.clinical.get("Molecule Assessed for ADA INN Name") or "").strip() == entry.inn
    ]
    inn_by_product: dict[str, set[str]] = {}
    for candidate in snapshot.rows:
        product_id = _trimmed(candidate.clinical.get("Therapeutic Assessed for ADA ID"))
        inn = _trimmed(candidate.clinical.get("Molecule Assessed for ADA INN Name"))
        if product_id is not None and inn is not None:
            inn_by_product.setdefault(product_id, set()).add(inn)
    rows_by_product: dict[str, list[ProjectedRow]] = {}
    for row in rows:
        product_id = _trimmed(row.clinical.get("Therapeutic Assessed for ADA ID"))
        if product_id is None:
            continue
        rows_by_product.setdefault(product_id, []).append(row)

    relations = _relation_entries(rows, snapshot)
    products: list[dict[str, Any]] = []
    attribute_values: dict[str, list[str]] = {field_name: [] for field_name, _ in E1_ATTRIBUTES}
    trade_names: list[str] = []
    for product in entry.products:
        metadata = _product_metadata(rows_by_product.get(product.product_id, []))
        record: dict[str, Any] = {
            "product_id": product.product_id,
            "trade_names": sorted(set(product.trade_names)),
        }
        for field_name, header in E1_ATTRIBUTES:
            value = _attribute(metadata, header)
            record[field_name] = value
            if value is not None:
                attribute_values[field_name].append(value)
        trade_names.extend(product.trade_names)
        related = []
        for relation in relations.get(product.product_id, []):
            href = _relation_href(index, entry, relation["product_id"], inn_by_product)
            related.append({**relation, "href": href})
        record["related"] = related
        products.append(record)

    variants = _case_variants(
        [("inn_labels", list(entry.labels)), ("trade_names", trade_names)]
        + [(field_name, values) for field_name, values in attribute_values.items()]
    )
    return {
        "inn": entry.inn,
        "inn_labels": list(entry.labels),
        "trade_names": sorted(set(trade_names)),
        "products": products,
        "case_variants": variants,
    }


def _cohort_order(rows: list[ProjectedRow]) -> list[ProjectedRow]:
    """Trial year (unknown last), trial id, cohort key, exposed before naive."""
    exposure_order = {"exposed": 0, "naive": 1}
    trial_years: dict[str, str] = {}
    for row in rows:
        trial_id = str(row.clinical.get("Trial ID", ""))
        year = year_key(row)
        if year != MISSING and (trial_id not in trial_years or year < trial_years[trial_id]):
            trial_years[trial_id] = year

    def key(row: ProjectedRow) -> tuple[Any, ...]:
        trial_id = str(row.clinical.get("Trial ID", ""))
        year = trial_years.get(trial_id, MISSING)
        year_part = (1, "") if year == MISSING else (0, year)
        cohort = tuple(cast(list[str], row.derived.get("cohort_key") or []))
        return (
            *year_part,
            trial_id,
            cohort,
            exposure_order.get(str(row.derived.get("exposure")), 2),
        )

    return sorted(rows, key=key)


def _trial_year_label(rows: list[ProjectedRow]) -> str:
    years = [year_key(row) for row in rows if year_key(row) != MISSING]
    return min(years) if years else MISSING


def _timepoint_index(snapshot: Snapshot, inn: str) -> dict[tuple[Any, ...], list[int]]:
    """Every original source row for one INN cohort key and partition, in order."""
    index: dict[tuple[Any, ...], list[int]] = {}
    for row in snapshot.rows:
        if (row.clinical.get("Molecule Assessed for ADA INN Name") or "").strip() != inn:
            continue
        cohort_key = row.derived.get("cohort_key")
        exposure = row.derived.get("exposure")
        if not cohort_key or exposure not in {"exposed", "naive"}:
            continue
        index.setdefault((tuple(cast(list[str], cohort_key)), exposure), []).append(
            row.source_index
        )
    for refs in index.values():
        refs.sort()
    return index


def _e2(ordered: list[ProjectedRow], timepoints_by_ref: dict[int, list[int]]) -> dict[str, Any]:
    by_trial: dict[str, list[ProjectedRow]] = {}
    for row in ordered:
        by_trial.setdefault(str(row.clinical.get("Trial ID", "")), []).append(row)
    trials: list[dict[str, Any]] = []
    trial_ids = sorted(
        by_trial,
        key=lambda trial_id: (
            _trial_year_label(by_trial[trial_id]) == MISSING,
            _trial_year_label(by_trial[trial_id])
            if _trial_year_label(by_trial[trial_id]) != MISSING
            else "",
            trial_id,
        ),
    )
    for trial_id in trial_ids:
        rows = by_trial[trial_id]
        cohorts = []
        for row in rows:
            cohorts.append(
                {
                    "selected": row.source_index,
                    "timepoints": list(timepoints_by_ref.get(row.source_index, [row.source_index])),
                }
            )
        trials.append(
            {
                "trial_id": trial_id,
                "year": _trial_year_label(rows),
                "cohorts": cohorts,
            }
        )
    return {"trials": trials}


def _e3(ordered: list[ProjectedRow], baseline: bool) -> dict[str, Any]:
    exposed = [row for row in ordered if row.derived.get("exposure") == "exposed"]
    naive = [row for row in ordered if row.derived.get("exposure") == "naive"]
    return {
        "baseline_enabled": baseline,
        "exposed": {
            "cohorts": len(exposed),
            "observations": [row.source_index for row in exposed],
        },
        "naive": {
            "cohorts": len(naive) if baseline else 0,
            "observations": [row.source_index for row in naive] if baseline else [],
        },
        "pre_existing_observed": baseline
        and any(
            isinstance(row.derived.get("ada_x"), int) and cast(int, row.derived["ada_x"]) > 0
            for row in naive
        ),
    }


def _e5(
    entry: TherapeuticIdentity, snapshot: Snapshot, ordered: list[ProjectedRow]
) -> dict[str, Any] | None:
    all_selected_exposed = [
        row
        for row in snapshot.rows
        if (row.clinical.get("Molecule Assessed for ADA INN Name") or "").strip() == entry.inn
        and row.derived.get("selected_timepoint")
        and row.derived.get("exposure") == "exposed"
        and row.derived.get("cohort_key")
        and row.derived.get("identity_issue") is None
    ]
    eligible_categories = {
        facet_key(row.clinical.get("Disease Indication Category"))
        for row in all_selected_exposed
        if facet_key(row.clinical.get("Disease Indication Category")) != MISSING
    }
    if len(eligible_categories) < 2:
        return None
    groups: dict[str, dict[str, Any]] = {}
    for row in ordered:
        if row.derived.get("exposure") != "exposed":
            continue
        key = facet_key(row.clinical.get("Disease Indication Category"))
        group = groups.setdefault(
            key,
            {
                "key": key,
                "label": MISSING_LABEL if key == MISSING else key,
                "cohorts": 0,
                "observations": [],
            },
        )
        group["cohorts"] += 1
        group["observations"].append(row.source_index)
    categories = sorted(
        groups.values(),
        key=lambda item: (item["key"] == MISSING, item["label"], item["key"]),
    )
    return {"eligible": True, "categories": categories}


def _unfiltered_exposed_selected(snapshot: Snapshot, inn: str) -> list[ProjectedRow]:
    """A's selected exposed rows for one INN, before any E filter is applied."""
    return [
        row
        for row in snapshot.rows
        if (row.clinical.get("Molecule Assessed for ADA INN Name") or "").strip() == inn
        and row.derived.get("selected_timepoint")
        and row.derived.get("exposure") == "exposed"
        and row.derived.get("cohort_key")
        and row.derived.get("identity_issue") is None
    ]


def _row_product(row: ProjectedRow) -> str | None:
    """The trimmed assessed product identifier, or None when it is blank."""
    return _trimmed(row.clinical.get("Therapeutic Assessed for ADA ID"))


def _product_facts(snapshot: Snapshot, inn: str) -> dict[str, dict[str, str]]:
    """Biosimilar and progeny facts per product of one INN, ambiguity removed.

    Facts are collected from every source row of the INN. A product with an
    unjoined row, a join issue or two disagreeing metadata values has no facts,
    so it never participates in a pair instead of being guessed.
    """
    collected: dict[str, set[tuple[str, str]]] = {}
    ambiguous: set[str] = set()
    for row in snapshot.rows:
        if (row.clinical.get("Molecule Assessed for ADA INN Name") or "").strip() != inn:
            continue
        product_id = _row_product(row)
        if product_id is None:
            continue
        if row.therapeutic is None or row.derived.get("therapeutic_join_issue") is not None:
            ambiguous.add(product_id)
            continue
        collected.setdefault(product_id, set()).add(
            (
                (row.therapeutic.get("Labelled as Biosimilar?") or "").strip().casefold(),
                (row.therapeutic.get("Progeny of") or "").strip(),
            )
        )
    facts: dict[str, dict[str, str]] = {}
    for product_id, values in collected.items():
        if product_id in ambiguous or len(values) != 1:
            continue
        biosimilar, progeny = next(iter(values))
        facts[product_id] = {"biosimilar": biosimilar, "progeny": progeny}
    return facts


def _ambiguous_arm_keys(snapshot: Snapshot) -> set[tuple[str, str, str]]:
    """Parsed arm keys carrying more than one product identifier in the snapshot.

    The check runs over every source row of the snapshot with a parseable
    `(trial, parsed arm ID, exact ADA target)` key: exposed rows, the
    therapeutic-naive partition, rows timepoint selection did not pick and rows
    whose rate is invalid or missing. A blank product identifier is missing, not
    a second identity. Only selected, filtered exposed observations can later
    contribute a pair; this rule decides identity only.
    """
    seen: dict[tuple[str, str, str], set[str]] = {}
    for row in snapshot.rows:
        cohort_key = row.derived.get("cohort_key")
        if not isinstance(cohort_key, list):
            continue
        product_id = _row_product(row)
        if product_id is None:
            continue
        key = (str(cohort_key[0]), str(cohort_key[1]), str(cohort_key[2]))
        seen.setdefault(key, set()).add(product_id)
    return {key for key, products in seen.items() if len(products) > 1}


def _rate_or_none(row: ProjectedRow) -> Fraction | None:
    """The exact count-derived rate C uses, or None when the pair is unusable."""
    return _exact_rate(row)


def _e4_pairs(
    rows: list[ProjectedRow],
    facts: dict[str, dict[str, str]],
    ambiguous_arms: set[tuple[str, str, str]],
) -> list[tuple[ProjectedRow, ProjectedRow]]:
    """Every eligible distinct-arm biosimilar/reference pair in the given rows.

    A biosimilar is labelled `Yes` and its joined progeny is a product of the
    same assessed INN labelled `No`. Both rows must share the trial and the exact
    ADA target, sit in distinct parsed arms, have no ambiguous arm identity and
    contribute an exact rate. No cross-trial matching or pooling happens here.
    """
    pairs: dict[tuple[str, str, str, str], tuple[ProjectedRow, ProjectedRow]] = {}
    for biosimilar_row in rows:
        product_id = _row_product(biosimilar_row)
        if product_id is None:
            continue
        fact = facts.get(product_id)
        if fact is None or fact["biosimilar"] != "yes" or not fact["progeny"]:
            continue
        reference_id = fact["progeny"]
        reference_fact = facts.get(reference_id)
        if reference_fact is None or reference_fact["biosimilar"] != "no":
            continue
        biosimilar_key = tuple(cast(list[str], biosimilar_row.derived["cohort_key"]))
        if biosimilar_key in ambiguous_arms:
            continue
        for reference_row in rows:
            if _row_product(reference_row) != reference_id:
                continue
            reference_key = tuple(cast(list[str], reference_row.derived["cohort_key"]))
            if reference_key in ambiguous_arms:
                continue
            if reference_key[0] != biosimilar_key[0] or reference_key[2] != biosimilar_key[2]:
                continue
            if reference_key[1] == biosimilar_key[1]:
                continue
            if _rate_or_none(biosimilar_row) is None or _rate_or_none(reference_row) is None:
                continue
            key = (biosimilar_key[0], biosimilar_key[2], biosimilar_key[1], reference_key[1])
            pairs.setdefault(key, (biosimilar_row, reference_row))
    return list(pairs.values())


def _trial_years(ordered: list[ProjectedRow]) -> dict[str, str]:
    """Each trial's E2 year from the current filtered view."""
    grouped: dict[str, list[ProjectedRow]] = {}
    for row in ordered:
        grouped.setdefault(str(row.clinical.get("Trial ID", "")), []).append(row)
    return {trial_id: _trial_year_label(rows) for trial_id, rows in grouped.items()}


def _e4(
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
    ordered: list[ProjectedRow],
    comparison: str,
) -> dict[str, Any] | None:
    """Reference/biosimilar pairs and originator-only context (spec 005 E4)."""
    facts = _product_facts(snapshot, entry.inn)
    ambiguous_arms = _ambiguous_arm_keys(snapshot)
    unfiltered_pairs = _e4_pairs(
        _unfiltered_exposed_selected(snapshot, entry.inn), facts, ambiguous_arms
    )
    if not unfiltered_pairs:
        return None

    exposed = [row for row in ordered if row.derived.get("exposure") == "exposed"]
    pairs = _e4_pairs(exposed, facts, ambiguous_arms)
    years = _trial_years(ordered)

    sortable: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for biosimilar_row, reference_row in pairs:
        biosimilar_rate = _rate_or_none(biosimilar_row)
        reference_rate = _rate_or_none(reference_row)
        assert biosimilar_rate is not None and reference_rate is not None
        biosimilar_key = cast(list[str], biosimilar_row.derived["cohort_key"])
        reference_key = cast(list[str], reference_row.derived["cohort_key"])
        biosimilar_id = _row_product(biosimilar_row)
        reference_id = _row_product(reference_row)
        assert biosimilar_id is not None and reference_id is not None
        trial_id = str(biosimilar_key[0])
        year = years.get(trial_id, MISSING)
        entry_pair = {
            "trial_id": trial_id,
            "year": year,
            "ada_target": str(biosimilar_key[2]),
            "biosimilar_id": biosimilar_id,
            "reference_id": reference_id,
            "biosimilar_arm": str(biosimilar_key[1]),
            "reference_arm": str(reference_key[1]),
            "biosimilar": biosimilar_row.source_index,
            "reference": reference_row.source_index,
            "difference_pp": _fraction_to_decimal(biosimilar_rate - reference_rate),
        }
        sortable.append(
            (
                (
                    *((1, "") if year == MISSING else (0, year)),
                    trial_id,
                    str(biosimilar_key[2]),
                    biosimilar_id,
                    str(biosimilar_key[1]),
                    str(reference_key[1]),
                    reference_id,
                ),
                entry_pair,
            )
        )
    sortable.sort(key=lambda item: item[0])
    head_to_head = [pair for _, pair in sortable]

    qualifying_refs = {
        facts[cast(str, _row_product(biosimilar_row))]["progeny"]
        for biosimilar_row, _ in unfiltered_pairs
    }
    recorded: set[tuple[str, str]] = set()
    for row in snapshot.rows:
        if (row.clinical.get("Molecule Assessed for ADA INN Name") or "").strip() != entry.inn:
            continue
        product_id = _row_product(row)
        if product_id is None:
            continue
        fact = facts.get(product_id)
        if fact is not None and fact["biosimilar"] == "yes" and fact["progeny"]:
            recorded.add((str(row.clinical.get("Trial ID", "")), fact["progeny"]))
    originator_rows = [
        row
        for row in exposed
        if (product_id := _row_product(row)) in qualifying_refs
        and (str(row.clinical.get("Trial ID", "")), product_id) not in recorded
    ]

    return {
        "mode": comparison,
        "head_to_head_tier": "within-trial contrast",
        "originator_only_tier": _tier(originator_rows),
        "head_to_head": head_to_head if comparison != "originator-only" else [],
        "originator_only": [row.source_index for row in originator_rows]
        if comparison != "head-to-head"
        else [],
    }


def _e6(
    entry: TherapeuticIdentity, snapshot: Snapshot, ordered: list[ProjectedRow]
) -> dict[str, Any] | None:
    """E6 reads C4's own matching for one INN; it never forks the rule."""
    conflicting = _conflicting_arm_keys(snapshot.rows)
    unfiltered = _overview_c4(_unfiltered_exposed_selected(snapshot, entry.inn), conflicting)
    if not unfiltered["contrasts"]:
        return None
    exposed = [row for row in ordered if row.derived.get("exposure") == "exposed"]
    result = _overview_c4(exposed, conflicting)
    by_ref = {row.source_index: row for row in exposed}
    contributing: list[ProjectedRow] = []
    contrasts: list[dict[str, Any]] = []
    for contrast in result["contrasts"]:
        for ref in [*cast(list[int], contrast["sc"]), *cast(list[int], contrast["iv"])]:
            row = by_ref.get(ref)
            if row is not None:
                contributing.append(row)
        contrasts.append(
            {
                "trial_id": contrast["trial_id"],
                "inn": contrast["inn"],
                "ada_target": contrast["ada_target"],
                "sc": contrast["sc"],
                "iv": contrast["iv"],
                "sc_median_pct": contrast["sc_median_pct"],
                "iv_median_pct": contrast["iv_median_pct"],
                "difference_pp": contrast["difference_pp"],
                "all_arms_small": contrast["all_small"],
            }
        )
    contributing_products = {
        product_id
        for row in contributing
        if (product_id := _trimmed(row.clinical.get("Therapeutic Assessed for ADA ID"))) is not None
    }
    return {
        "tier": "within-trial contrast",
        "cross_product": len(contributing_products) > 1,
        "matched_trials": len({contrast["trial_id"] for contrast in contrasts}),
        "contrasts": contrasts,
    }


def _e4_eligible(entry: TherapeuticIdentity, snapshot: Snapshot) -> bool:
    """Whether the INN has at least one eligible unfiltered head-to-head pair."""
    facts = _product_facts(snapshot, entry.inn)
    return bool(
        _e4_pairs(
            _unfiltered_exposed_selected(snapshot, entry.inn),
            facts,
            _ambiguous_arm_keys(snapshot),
        )
    )


def _e7(ordered: list[ProjectedRow]) -> dict[str, Any]:
    """Selected cohorts in E2 order; expanded views read their timepoints."""
    return {"cohorts": [row.source_index for row in ordered]}


# ---------------------------------------------------------------------------
# E8: published IDC aggregates (separate, read-only pinned input)
# ---------------------------------------------------------------------------

#: The separately declared, read-only E8 input and the exact columns it needs.
PUBLISHED_FILE = "aggregated_ada_values.csv"
PUBLISHED_FIELDS: tuple[str, ...] = (
    "Therapeutic Assessed for ADA INN Name",
    "Therapeutic Assessed for ADA ID",
    "Therapeutic Exposure Status",
    "cohort_group_id",
    "cohort_ADA",
    "N_at_max_ADA",
    "trial_group_id",
    "trial_ADA",
    "N_of_trial_ADA",
    "PR_group_id",
    "PRID_ADA",
    "N_of_PRID_ADA",
    "INN_group_id",
    "INN_ADA",
    "N_of_INN_ADA",
)

#: Level name, group-ID column, percentage column and denominator column, in
#: the frozen `PublishedGroup` order.
PUBLISHED_LEVELS: tuple[tuple[str, str, str, str], ...] = (
    ("cohort", "cohort_group_id", "cohort_ADA", "N_at_max_ADA"),
    ("trial", "trial_group_id", "trial_ADA", "N_of_trial_ADA"),
    ("product", "PR_group_id", "PRID_ADA", "N_of_PRID_ADA"),
    ("inn", "INN_group_id", "INN_ADA", "N_of_INN_ADA"),
)

_PUBLISHED_EXPOSED = "Therapeutic Exposed"
_PUBLISHED_NAIVE = frozenset({"Therapeutic Naive", "Therapeutic Naïve"})


class PublishedAggregatesError(Exception):
    """The E8 input is absent, unverified, structurally invalid or versioned wrong."""


@dataclass(frozen=True)
class PublishedGroup:
    """One deduplicated published aggregate, labeled as published source."""

    level: str
    group_id: str
    exposure: str
    percent: float | None
    n: int | None


@dataclass(frozen=True)
class PublishedAggregates:
    """Snapshot-wide E8 diagnostics plus per-assessed-INN published groups."""

    diagnostics: dict[str, int]
    groups: dict[str, tuple[PublishedGroup, ...]]


#: Successful verifications only, keyed by input identity. A failed or missing
#: input is never cached, so a later request retries the complete verification.
_PUBLISHED_CACHE: dict[tuple[object, ...], PublishedAggregates] = {}


def _published_exposure(raw: str) -> str | None:
    """Map the source exposure status to `exposed`, `naive` or nothing."""
    status = raw.strip()
    if status == _PUBLISHED_EXPOSED:
        return "exposed"
    if status in _PUBLISHED_NAIVE:
        return "naive"
    return None


def _product_inn_index(snapshot: Snapshot) -> dict[str, set[str]]:
    """Exact-case product ID -> set of assessed INNs from the full A snapshot.

    Independent of filters, eligibility and join success; only boundary
    whitespace is trimmed and case is preserved.
    """
    index: dict[str, set[str]] = {}
    for row in snapshot.rows:
        product_id = _trimmed(row.clinical.get("Therapeutic Assessed for ADA ID"))
        inn = _trimmed(row.clinical.get("Molecule Assessed for ADA INN Name"))
        if product_id is None or inn is None:
            continue
        index.setdefault(product_id, set()).add(inn)
    return index


def _published_pair(raw_percent: str, raw_count: str) -> tuple[float | None, int | None]:
    """Parse one published percentage and denominator cell independently.

    A blank or invalid cell becomes unavailable for that cell only, so a valid
    denominator survives an unparseable percentage and vice versa. An explicit
    zero is preserved; missing is never zero.
    """
    percent = _parse_source_percent(raw_percent)
    count = _parse_ascii_count(raw_count)
    return (float(percent) if percent is not None else None, count)


def _dedupe_cell(values: list[float | int | None]) -> float | int | None:
    """Collapse one cell across group members, unavailable on blank or disagreement.

    A blank/invalid cell or distinct values within one level/group/exposure make
    that cell unavailable; the other cell is resolved independently.
    """
    if not values or any(value is None for value in values):
        return None
    first = values[0]
    if any(value != first for value in values[1:]):
        return None
    return first


def _dedupe_groups(
    members: list[tuple[float | None, int | None]],
) -> tuple[float | None, int | None]:
    """Resolve the published percentage and denominator of a group independently.

    A blank, invalid or conflicting cell makes only that cell unavailable, so a
    differing denominator never erases an identical valid percentage and a
    differing percentage never erases an identical valid denominator. Missing
    is never zero.
    """
    percent = _dedupe_cell([member[0] for member in members])
    count = _dedupe_cell([member[1] for member in members])
    return (
        float(percent) if percent is not None else None,
        int(count) if count is not None else None,
    )


def project_published_aggregates(snapshot: Snapshot, payload: bytes) -> PublishedAggregates:
    """Assign, diagnose, deduplicate and project the verified E8 rows.

    Assignment is product-first and exact-case: a row is usable only when its
    trimmed product ID has candidate assessed INNs and its trimmed published INN
    names exactly one of them. Every rejected row is counted once in the
    snapshot-wide diagnostic by the frozen precedence. A rejected row that names
    the same level/group/exposure as a displayable group poisons that group.
    """
    records = _parse_strict_csv(payload, file_name=PUBLISHED_FILE, required_fields=PUBLISHED_FIELDS)
    header, body = records[0], records[1:]
    column = {name: index for index, name in enumerate(header)}
    products = _product_inn_index(snapshot)

    diagnostics = {
        "missing_product_id": 0,
        "unknown_product_id": 0,
        "missing_or_mismatched_inn": 0,
    }
    poisoned: set[tuple[str, str, str]] = set()
    collected: dict[str, dict[tuple[str, str, str], list[tuple[float | None, int | None]]]] = {}

    for record in body:
        published_id = _trimmed(record[column["Therapeutic Assessed for ADA ID"]])
        published_inn = _trimmed(record[column["Therapeutic Assessed for ADA INN Name"]])
        exposure = _published_exposure(record[column["Therapeutic Exposure Status"]])

        unavailable = False
        assigned: str | None = None
        if published_id is None:
            diagnostics["missing_product_id"] += 1
            unavailable = True
        elif published_id not in products:
            diagnostics["unknown_product_id"] += 1
            unavailable = True
        elif published_inn is None or published_inn not in products[published_id]:
            diagnostics["missing_or_mismatched_inn"] += 1
            unavailable = True
        else:
            assigned = published_inn

        if unavailable:
            if exposure is not None:
                for level, group_column, _, _ in PUBLISHED_LEVELS:
                    group_id = _trimmed(record[column[group_column]])
                    if group_id is not None:
                        poisoned.add((level, group_id, exposure))
            continue

        assert assigned is not None
        inn_groups = collected.setdefault(assigned, {})
        for level, group_column, percent_column, count_column in PUBLISHED_LEVELS:
            group_id = _trimmed(record[column[group_column]])
            if group_id is None or exposure is None:
                continue
            pair = _published_pair(record[column[percent_column]], record[column[count_column]])
            inn_groups.setdefault((level, group_id, exposure), []).append(pair)

    level_order = {level: position for position, (level, _, _, _) in enumerate(PUBLISHED_LEVELS)}
    groups: dict[str, tuple[PublishedGroup, ...]] = {}
    for inn, inn_groups in collected.items():
        projected: list[PublishedGroup] = []
        for (level, group_id, exposure), members in inn_groups.items():
            if (level, group_id, exposure) in poisoned:
                percent, count = None, None
            else:
                percent, count = _dedupe_groups(members)
            projected.append(
                PublishedGroup(
                    level=level,
                    group_id=group_id,
                    exposure=exposure,
                    percent=percent,
                    n=count,
                )
            )
        projected.sort(
            key=lambda group: (
                level_order[group.level],
                0 if group.exposure == "exposed" else 1,
                group.group_id,
            )
        )
        groups[inn] = tuple(projected)

    return PublishedAggregates(diagnostics=diagnostics, groups=groups)


def load_published_aggregates(
    snapshot: Snapshot,
    data_dir: str | Path,
    *,
    expected_digests: dict[str, str] | None = None,
) -> PublishedAggregates:
    """Read, verify and project E8's own read-only input.

    The trusted digest pins the exact source commit; the dataset version is
    checked against the shared snapshot. Only successful verification is
    memoized for the installed immutable snapshot.
    """
    if (
        snapshot.source_commit != idc_manifest.PINNED_REF
        or snapshot.dataset_version != idc_manifest.DATASET_VERSION
    ):
        raise PublishedAggregatesError("source version does not match the pinned dataset")

    digests = expected_digests or idc_manifest.FILES
    digest = digests.get(PUBLISHED_FILE)
    if digest is None:
        raise PublishedAggregatesError("no trusted digest for the E8 input")

    products = _product_inn_index(snapshot)
    cache_key = (
        tuple(sorted((product_id, tuple(sorted(inns))) for product_id, inns in products.items())),
        str(Path(data_dir)),
        digest,
    )
    cached = _PUBLISHED_CACHE.get(cache_key)
    if cached is not None:
        return cached

    try:
        payload = read_verified_bytes(
            Path(data_dir) / PUBLISHED_FILE, digest, file_name=PUBLISHED_FILE
        )
        result = project_published_aggregates(snapshot, payload)
    except Exception as error:  # noqa: BLE001 - all failures are E8-local
        if isinstance(error, PublishedAggregatesError):
            raise
        raise PublishedAggregatesError(type(error).__name__) from error

    _PUBLISHED_CACHE[cache_key] = result
    return result


def _e8(published: PublishedAggregates | None, inn: str, baseline_enabled: bool) -> dict[str, Any]:
    """The E8 panel: unavailable, or deduplicated published groups for this INN.

    Published scopes are independent of the active E filters. Naive groups are
    exposed only when baseline is enabled, always labeled as published naive.
    """
    if published is None:
        return {"state": "unavailable", "diagnostics": None, "groups": []}
    groups = [
        {
            "level": group.level,
            "group_id": group.group_id,
            "exposure": group.exposure,
            "percent": group.percent,
            "n": group.n,
        }
        for group in published.groups.get(inn, ())
        if baseline_enabled or group.exposure == "exposed"
    ]
    return {
        "state": "ready",
        "diagnostics": dict(published.diagnostics),
        "groups": groups,
    }


#: The four molecules named as examples in the IDC paper's Figure 1C. Each
#: alias is the exact assessed INN the reference names; values are recomputed
#: from the snapshot instead of quoting the published figures.
FIG1C_EXAMPLES: tuple[tuple[str, str], ...] = (
    ("Brolucizumab", "Brolucizumab"),
    ("Otelixizumab", "Otelixizumab"),
    ("Utomilumab", "Utomilumab"),
    ("Denileukin difitox", "Denileukin difitox"),
)


def _fig1c_identities(alias: str, inns: set[str]) -> tuple[list[str], bool]:
    """Resolve one Figure 1C reference to its exact assessed INN, or flag ambiguity.

    Identity keys are compared case exactly: the reference names one assessed
    INN and never absorbs a different molecule that merely shares a name prefix.
    A second INN that differs only by case is a genuine ambiguity (distinct keys
    that collapse to one slug), so the reference becomes names-only with no
    measurement and no guessed URL. Returns `(names, ambiguous)`; empty `names`
    with `ambiguous` false means no assessed INN matches the reference.
    """
    exact = sorted(inn for inn in inns if inn == alias)
    variants = sorted(inn for inn in inns if inn != alias and inn.casefold() == alias.casefold())
    if not exact and not variants:
        return [], False
    if exact and not variants:
        return exact, False
    return sorted(set(exact) | set(variants)), True


def _fig1c(
    snapshot: Snapshot,
    index: IdentityIndex,
    entry: TherapeuticIdentity,
    ordered: list[ProjectedRow],
    baseline_enabled: bool,
) -> list[dict[str, Any]]:
    """Recompute the four Figure 1C examples for this page without leakage.

    A measurement is attached only when the example names exactly one assessed
    INN, that INN is this page's exact identity, and the row survives the
    active filters and the permitted partition. Other molecules stay name-only
    references. Case variants and slug collisions have no single identity and
    therefore no measurement and no link. Nothing is quoted from the paper and
    nothing is pooled across cohorts.
    """
    inns = {
        inn
        for row in snapshot.rows
        if (inn := _trimmed(row.clinical.get("Molecule Assessed for ADA INN Name"))) is not None
    }
    examples: list[dict[str, Any]] = []
    for label, alias in FIG1C_EXAMPLES:
        names, ambiguous = _fig1c_identities(alias, inns)
        if ambiguous:
            examples.append(
                {
                    "label": label,
                    "inn": None,
                    "names": names,
                    "ambiguous": True,
                    "own": False,
                    "href": None,
                    "naive": [],
                    "baseline_hidden": False,
                    "filtered_empty": False,
                }
            )
            continue
        inn = names[0] if names else None
        target = index.entry_for_inn(inn) if inn is not None else None
        own = inn is not None and inn == entry.inn
        naive = (
            [observation_panel(row) for row in ordered if row.derived.get("exposure") == "naive"]
            if own
            else []
        )
        examples.append(
            {
                "label": label,
                "inn": inn,
                "names": [inn] if inn is not None else [],
                "ambiguous": False,
                "own": own,
                "href": f"{target.href}?baseline=1" if target is not None else None,
                "naive": naive,
                "baseline_hidden": own and not baseline_enabled,
                "filtered_empty": own and baseline_enabled and not naive,
            }
        )
    return examples


def _kpi(ordered: list[ProjectedRow], baseline: bool) -> dict[str, Any]:
    exposed = [row for row in ordered if row.derived.get("exposure") == "exposed"]
    naive = [row for row in ordered if row.derived.get("exposure") == "naive"]
    return {
        "trials": len({str(row.clinical.get("Trial ID", "")) for row in exposed}),
        "exposed_cohorts": len(exposed),
        "patients_analyzed": sum(
            cast(int, row.derived["ada_n"])
            for row in exposed
            if isinstance(row.derived.get("ada_n"), int)
        ),
        "naive_cohorts": len(naive) if baseline else None,
        "exposed": [row.source_index for row in sorted(exposed, key=lambda r: r.source_index)],
        "naive": [row.source_index for row in sorted(naive, key=lambda r: r.source_index)]
        if baseline
        else [],
    }


def _tier(rows: list[ProjectedRow]) -> str:
    """Within-product when at most one product is visible, else descriptive."""
    products = {
        product_id
        for row in rows
        if (product_id := _trimmed(row.clinical.get("Therapeutic Assessed for ADA ID"))) is not None
    }
    return "within-product" if len(products) <= 1 else "descriptive across products"


def build_therapeutic_projection(
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
    filters: DetailFilters,
    published: PublishedAggregates | None = None,
) -> dict[str, Any]:
    """The native E projection for KPI and panels E1–E8.

    E4 and E6 reuse C's matching and global conflict rule by reference. E8 is a
    separate published-source disclosure: its input is loaded and verified by
    the caller and its values never feed KPI or E1–E7. The successful `/data`
    body remains a later slice. The observation map covers every original
    source row for the INN so inline details can show unselected and invalid
    rows.
    """
    index = build_identity_index(snapshot)
    observations = {
        row.source_index: observation_panel(row)
        for row in snapshot.rows
        if (row.clinical.get("Molecule Assessed for ADA INN Name") or "").strip() == entry.inn
    }
    visible = [
        row
        for row in selected_rows(snapshot, entry, filters)
        if row.derived.get("cohort_key") and row.derived.get("identity_issue") is None
    ]
    ordered = _cohort_order(visible)
    timepoint_index = _timepoint_index(snapshot, entry.inn)
    timepoints_by_ref = {
        row.source_index: timepoint_index.get(
            (
                tuple(cast(list[str], row.derived.get("cohort_key") or [])),
                row.derived.get("exposure"),
            ),
            [row.source_index],
        )
        for row in ordered
    }
    panels = {
        "kpi": _kpi(ordered, filters.baseline),
        "e1": _e1(entry, snapshot, index),
        "e2": _e2(ordered, timepoints_by_ref),
        "e3": _e3(ordered, filters.baseline),
        "e4": _e4(entry, snapshot, ordered, filters.comparison),
        "e5": _e5(entry, snapshot, ordered),
        "e6": _e6(entry, snapshot, ordered),
        "e7": _e7(ordered),
        "e8": _e8(published, entry.inn, filters.baseline),
    }
    return {
        "panels": panels,
        "observations": observations,
        "timepoints": timepoints_by_ref,
        "fig1c": _fig1c(snapshot, index, entry, ordered, filters.baseline),
        "tier": _tier(visible),
        "descriptive_caveat": _tier(visible) != "within-product",
    }


def detail_controls(
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
    filters: DetailFilters,
    published: PublishedAggregates | None = None,
) -> dict[str, Any]:
    """Template-ready form vocabulary, chip actions and native evidence projection."""
    indications = facet_values(snapshot, entry.inn, "Disease Indication Category")
    routes = facet_values(snapshot, entry.inn, "Therapeutic Route of Administration")
    return {
        "products": [
            {
                "value": item.product_id,
                "label": item.label,
                "selected": item.product_id == filters.product,
            }
            for item in entry.products
        ],
        "indications": [
            {
                "value": value,
                "label": MISSING_LABEL if value == MISSING else value,
                "selected": value == filters.indication,
            }
            for value in indications
        ],
        "routes": [
            {
                "value": value,
                "label": MISSING_LABEL if value == MISSING else value,
                "selected": value == filters.route,
            }
            for value in routes
        ],
        "filters": filters,
        "chips": filter_chips(entry, filters),
        "reset_href": entry.href,
        "action": entry.href,
        "projection": build_therapeutic_projection(entry, snapshot, filters, published),
    }


def parse_focus(
    pairs: list[tuple[str, str]],
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
) -> dict[str, str] | None:
    """Validate the transient linked-focus pair; never part of the canonical query.

    Accepts no focus fields or exactly one nonempty pair. Tokens are compared
    exactly, without trimming or case folding. Unknown kinds, an absent or
    empty partner, repeated fields and unknown values are invalid-filter errors
    carrying field names only.
    """
    values: dict[str, list[str]] = {}
    for key, value in pairs:
        if key in FOCUS_PARAMS:
            values.setdefault(key, []).append(value)
    if not values:
        return None
    repeated = [key for key, items in values.items() if len(items) > 1]
    if repeated:
        raise InvalidDetailFilters(sorted(repeated))
    kind = values.get("focus_kind", [None])[0]
    value = values.get("focus_value", [None])[0]
    invalid: set[str] = set()
    if not kind:
        invalid.add("focus_kind")
    if not value:
        invalid.add("focus_value")
    if invalid:
        raise InvalidDetailFilters(sorted(invalid))
    assert kind is not None and value is not None
    if kind not in FOCUS_KINDS:
        raise InvalidDetailFilters(["focus_kind"])
    if kind == "year":
        match = _FOCUS_YEAR_RANGE.fullmatch(value)
        valid = bool(
            match
            and not _invalid_year(match.group(1))
            and not _invalid_year(match.group(2))
            and int(match.group(1)) <= int(match.group(2))
        )
    else:
        valid = value in _focus_vocabulary(entry, snapshot, kind)
    if not valid:
        raise InvalidDetailFilters(["focus_value"])
    return {"kind": kind, "value": value}


def _focus_vocabulary(entry: TherapeuticIdentity, snapshot: Snapshot, kind: str) -> tuple[str, ...]:
    """The unfiltered assessed-INN vocabulary of one non-year focus kind."""
    rows = [
        row
        for row in snapshot.rows
        if (row.clinical.get("Molecule Assessed for ADA INN Name") or "").strip() == entry.inn
    ]
    if kind == "trial":
        return tuple(sorted({str(row.clinical.get("Trial ID", "")) for row in rows}))
    if kind == "product":
        return tuple(
            sorted(
                {
                    product_id
                    for row in rows
                    if (product_id := _trimmed(row.clinical.get("Therapeutic Assessed for ADA ID")))
                    is not None
                }
            )
        )
    if kind == "indication":
        return facet_values(snapshot, entry.inn, "Disease Indication Category")
    if kind == "route":
        return facet_values(snapshot, entry.inn, "Therapeutic Route of Administration")
    raise ValueError(f"unknown focus kind {kind!r}")


def _focus_key(row: ProjectedRow, kind: str) -> str:
    """The exact focus key of one selected row for one kind."""
    if kind == "trial":
        return str(row.clinical.get("Trial ID", ""))
    if kind == "product":
        return _row_product(row) or ""
    if kind == "indication":
        return facet_key(row.clinical.get("Disease Indication Category"))
    if kind == "route":
        return facet_key(row.clinical.get("Therapeutic Route of Administration"))
    return year_key(row)


def focus_projection(
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
    ordered: list[ProjectedRow],
    selection: dict[str, str] | None,
) -> dict[str, Any]:
    """Entries in kind order with ascending selected-row memberships.

    The first four kinds enumerate the unfiltered assessed-INN vocabulary with
    empty references when a key has no row in the current view; year entries
    cover only the known years of the current cohorts. Only selected rows count
    as members.
    """
    by_kind: dict[str, dict[str, list[int]]] = {
        kind: {value: [] for value in _focus_vocabulary(entry, snapshot, kind)}
        for kind in FOCUS_KINDS
        if kind != "year"
    }
    years: set[str] = set()
    for row in ordered:
        for kind in FOCUS_KINDS:
            key = _focus_key(row, kind)
            if kind == "year":
                if key != MISSING:
                    years.add(key)
                    by_kind.setdefault("year", {}).setdefault(key, []).append(row.source_index)
                continue
            by_kind[kind].setdefault(key, []).append(row.source_index)
    by_kind["year"] = {value: sorted(by_kind.get("year", {}).get(value, [])) for value in years}
    entries = [
        {
            "kind": kind,
            "value": value,
            "observations": sorted(refs),
        }
        for kind in FOCUS_KINDS
        for value, refs in sorted(by_kind.get(kind, {}).items())
    ]
    return {"entries": entries, "selected": dict(selection) if selection is not None else None}


# --- The frozen data-only HTTP contract (spec 005 revision 2, AC8) ----------


def _wire_controls(
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
    filters: DetailFilters,
) -> dict[str, Any]:
    """The controls object: exploratory flag, facets, chips and reset target."""

    def options(field: str) -> list[dict[str, str]]:
        return [
            {"value": value, "label": MISSING_LABEL if value == MISSING else value}
            for value in facet_values(snapshot, entry.inn, field)
        ]

    indication = options("Disease Indication Category")
    route = options("Therapeutic Route of Administration")
    for facet in (indication, route):
        facet.sort(key=lambda item: (item["label"] == MISSING_LABEL, item["label"], item["value"]))
    return {
        "exploratory": filters.has_active_filters,
        "facets": [
            {
                "key": "product",
                "options": [
                    {"value": product.product_id, "label": product.label}
                    for product in entry.products
                ],
            },
            {"key": "indication", "options": indication},
            {"key": "route", "options": route},
        ],
        "chips": [
            {
                "key": chip["name"],
                "label": chip["label"],
                "remove_href": chip["remove_href"],
            }
            for chip in filter_chips(entry, filters)
        ],
        "reset_href": entry.href,
    }


def _wire_panels(
    projection: dict[str, Any],
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
    ordered: list[ProjectedRow],
    filters: DetailFilters,
) -> dict[str, Any]:
    """Map the internal projection onto the frozen wire shape.

    Internal extras (the panel-level E1 trade-name list, E4 arm keys, E5's
    eligibility flag and E6's cross-product flag) are presentation aids and do
    not appear on the wire. E1 case variants are ordered by field key.
    """
    panels = projection["panels"]
    tier = projection["tier"]
    e1 = {key: value for key, value in panels["e1"].items() if key != "trade_names"}
    e1["case_variants"] = sorted(
        panels["e1"]["case_variants"], key=lambda item: (item["field"], item["values"])
    )
    e2 = {"tier": tier, "trials": panels["e2"]["trials"]}
    e3 = {"tier": tier, **panels["e3"]}
    e4 = None
    if panels["e4"] is not None:
        source = panels["e4"]
        e4 = {
            "mode": source["mode"],
            "head_to_head_tier": source["head_to_head_tier"],
            "originator_only_tier": source["originator_only_tier"],
            "head_to_head": [
                {
                    "trial_id": pair["trial_id"],
                    "year": pair["year"],
                    "ada_target": pair["ada_target"],
                    "biosimilar_id": pair["biosimilar_id"],
                    "reference_id": pair["reference_id"],
                    "biosimilar": pair["biosimilar"],
                    "reference": pair["reference"],
                    "difference_pp": pair["difference_pp"],
                }
                for pair in source["head_to_head"]
            ],
            "originator_only": source["originator_only"],
        }
    e5 = None
    if panels["e5"] is not None:
        e5 = {"tier": tier, "categories": panels["e5"]["categories"]}
    e6 = None
    if panels["e6"] is not None:
        e6 = {key: value for key, value in panels["e6"].items() if key != "cross_product"}
    return {
        "kpi": panels["kpi"],
        "e1": e1,
        "e2": e2,
        "e3": e3,
        "e4": e4,
        "e5": e5,
        "e6": e6,
        "e7": panels["e7"],
        "e8": panels["e8"],
        "controls": _wire_controls(entry, snapshot, filters),
    }


def _referenced_refs(panels: dict[str, Any]) -> set[int]:
    """Exactly the selected and source-timepoint references the panels carry."""
    refs: set[int] = set()
    kpi = panels["kpi"]
    refs.update(kpi["exposed"])
    refs.update(kpi["naive"])
    for trial in panels["e2"]["trials"]:
        for cohort in trial["cohorts"]:
            refs.add(cohort["selected"])
            refs.update(cohort["timepoints"])
    refs.update(panels["e3"]["exposed"]["observations"])
    refs.update(panels["e3"]["naive"]["observations"])
    if panels["e4"] is not None:
        for pair in panels["e4"]["head_to_head"]:
            refs.add(pair["biosimilar"])
            refs.add(pair["reference"])
    if panels["e5"] is not None:
        for category in panels["e5"]["categories"]:
            refs.update(category["observations"])
    if panels["e6"] is not None:
        for contrast in panels["e6"]["contrasts"]:
            refs.update(contrast["sc"])
            refs.update(contrast["iv"])
    refs.update(panels["e7"]["cohorts"])
    return refs


def _wire_observation(observation: dict[str, Any]) -> dict[str, Any]:
    """One Observation in the frozen wire shape (a single Wilson pair)."""
    fields = (
        "source_index",
        "cohort_key",
        "exposure",
        "product_id",
        "trade_name",
        "trial_start_date",
        "arm_description",
        "timepoint_text",
        "start_year",
        "horizon_days",
        "indication",
        "route",
        "indication_description",
        "population",
        "dose_text",
        "schedule_text",
        "co_medication",
        "assay_description",
        "assay_sensitivity",
        "x",
        "n",
        "rate_pct",
        "source_rate_pct",
        "discrepancy_pp",
        "small",
        "source",
        "assay_state",
        "nab",
        "ada_titer",
        "nab_titer",
        "hypersensitivity",
        "pk_impact",
        "efficacy_impact",
    )
    wire = {field: observation.get(field) for field in fields}
    low, high = observation.get("wilson_lo_pct"), observation.get("wilson_hi_pct")
    wire["wilson95_pct"] = None if low is None or high is None else [low, high]
    return wire


def _json_value(value: Any) -> Any:
    """Coerce internal exact-precision values to finite JSON numbers.

    Membership, ordering and flags are computed from the exact internal values;
    only the serialized number is a float, so the wire never rounds membership.
    """
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def detail_focus(
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
    filters: DetailFilters,
    selection: dict[str, str] | None,
) -> dict[str, Any]:
    """Focus entries for the native page's current view, in cohort order."""
    visible = [
        row
        for row in selected_rows(snapshot, entry, filters)
        if row.derived.get("cohort_key") and row.derived.get("identity_issue") is None
    ]
    return focus_projection(entry, snapshot, _cohort_order(visible), selection)


def build_therapeutic_data(
    entry: TherapeuticIdentity,
    snapshot: Snapshot,
    filters: DetailFilters,
    focus: dict[str, str] | None = None,
    published: PublishedAggregates | None = None,
) -> dict[str, Any]:
    """The complete frozen `view_version: 1` data-only response.

    The payload is the same aggregation the native page renders: no estimator,
    ordering or total changes with the wire. `state` is empty exactly when the
    current view selects no cohort in a visible partition.
    """
    projection = build_therapeutic_projection(entry, snapshot, filters, published)
    visible = [
        row
        for row in selected_rows(snapshot, entry, filters)
        if row.derived.get("cohort_key") and row.derived.get("identity_issue") is None
    ]
    ordered = _cohort_order(visible)
    panels = _wire_panels(projection, entry, snapshot, ordered, filters)
    observations = projection["observations"]
    refs = _referenced_refs(panels)
    return _json_value(
        {
            "view_version": 1,
            "dataset_version": snapshot.dataset_version,
            "slug": entry.slug,
            "query": canonical_query(filters),
            "state": "ready" if visible else "empty",
            "observations": [_wire_observation(observations[ref]) for ref in sorted(refs)],
            "panels": panels,
            "focus": focus_projection(entry, snapshot, ordered, focus),
        }
    )


# --- Enhanced entry packaging (spec 005, AC9) -------------------------------
#
# The E detail page stays server-rendered. A distinct Vite build emits the
# progressive-enhancement entry into `static/therapeutics/`; the image build
# regenerates it, while the browser suite serves the committed checkout copy.
# These helpers are the single Python reader of that build output: the detail
# shell, the installed-image tests and the Docker gate all resolve the entry
# from the manifest instead of guessing a chunk name.

THERAPEUTICS_ASSET_MOUNT = "/assets/therapeutics"
THERAPEUTICS_ENTRY_KEY = "src/therapeutics/main.ts"
THERAPEUTICS_MANIFEST_FILE = "manifest.json"
THERAPEUTICS_METRICS_FILE = "therapeutics-metrics.json"
THERAPEUTICS_MODULES_FILE = "therapeutics-modules.json"
#: Owner-approved budgets (spec 005 revision 2, Frontend permission and budgets).
THERAPEUTICS_JS_CAP_BYTES = 640 * 1024
THERAPEUTICS_JS_GZIP_CAP_BYTES = 224 * 1024
THERAPEUTICS_CSS_CAP_BYTES = 48 * 1024

#: The five required ECharts registrations of the frozen enhanced view (AC9).
THERAPEUTICS_REQUIRED_REGISTRATIONS = (
    "BarChart",
    "ScatterChart",
    "GridComponent",
    "TooltipComponent",
    "SVGRenderer",
)

#: ECharts installer module ids the approved build may contain (mirrors
#: `registration.mjs`). Exact paths, not chart directories: ECharts keeps
#: `installPictorialBar.js` beside the approved bar installer, and a directory
#: match would accept that unapproved registration change.
THERAPEUTICS_APPROVED_CHART_INSTALLERS = (
    "echarts/lib/chart/bar/install.js",
    "echarts/lib/chart/scatter/install.js",
)
THERAPEUTICS_APPROVED_RENDERERS = ("installSVGRenderer.js",)
THERAPEUTICS_APPROVED_COMPONENT_INSTALLERS = (
    "echarts/lib/component/axisPointer/install.js",
    "echarts/lib/component/grid/install.js",
    "echarts/lib/component/grid/installSimple.js",
    "echarts/lib/component/tooltip/install.js",
)


class TherapeuticsBundleError(RuntimeError):
    """The emitted E bundle cannot be resolved or disagrees with its metrics."""


def therapeutics_static_directory() -> Path:
    """Return the installed (or checkout) E asset directory."""
    return Path(__file__).resolve().parent / "static" / "therapeutics"


def _read_bundle_json(directory: Path, name: str) -> dict[str, Any]:
    path = directory / name
    try:
        return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError as missing:
        raise TherapeuticsBundleError(f"missing therapeutics build file: {name}") from missing
    except json.JSONDecodeError as invalid:
        raise TherapeuticsBundleError(f"invalid therapeutics build file: {name}") from invalid


def _bundle_kind(file: str) -> str:
    if file.endswith((".js", ".mjs")):
        return "js"
    if file.endswith(".css"):
        return "css"
    return "other"


def _bundle_closure(manifest: dict[str, Any], edges: Any) -> set[str]:
    seen: set[str] = set()
    stack = [THERAPEUTICS_ENTRY_KEY]
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        record = manifest.get(key)
        if record is None:
            raise TherapeuticsBundleError(f"dangling manifest reference: {key}")
        seen.add(key)
        stack.extend(edges(record))
    return seen


def therapeutics_bundle(directory: Path | None = None) -> dict[str, Any]:
    """Resolve every distinct JS/CSS file reachable from the E entry."""
    root = directory or therapeutics_static_directory()
    manifest = _read_bundle_json(root, THERAPEUTICS_MANIFEST_FILE)
    entry = manifest.get(THERAPEUTICS_ENTRY_KEY)
    if entry is None:
        raise TherapeuticsBundleError(f"missing entry {THERAPEUTICS_ENTRY_KEY} in the manifest")
    eager = _bundle_closure(manifest, lambda record: record.get("imports", []))
    reachable = _bundle_closure(
        manifest,
        lambda record: [*record.get("imports", []), *record.get("dynamicImports", [])],
    )
    files: dict[str, dict[str, Any]] = {}
    for key in sorted(reachable):
        record = manifest[key]
        lazy = key not in eager
        for file in [record.get("file"), *record.get("css", [])]:
            if not file:
                continue
            if file in files:
                if not lazy:
                    files[file]["lazy"] = False
                continue
            path = root / file
            if not path.is_file():
                raise TherapeuticsBundleError(f"manifest references missing file: {file}")
            files[file] = {
                "key": key,
                "file": file,
                "url": f"{THERAPEUTICS_ASSET_MOUNT}/{file}",
                "kind": _bundle_kind(file),
                "bytes": path.stat().st_size,
                "lazy": lazy,
            }
    items = [files[name] for name in sorted(files)]
    js = [item for item in items if item["kind"] == "js"]
    css = [item for item in items if item["kind"] == "css"]
    return {
        "entry": THERAPEUTICS_ENTRY_KEY,
        "entry_file": entry["file"],
        "entry_url": f"{THERAPEUTICS_ASSET_MOUNT}/{entry['file']}",
        "js": js,
        "css": css,
        "decoded_js_bytes": sum(item["bytes"] for item in js),
        "decoded_css_bytes": sum(item["bytes"] for item in css),
    }


def therapeutics_metrics(directory: Path | None = None) -> dict[str, Any]:
    return _read_bundle_json(
        directory or therapeutics_static_directory(), THERAPEUTICS_METRICS_FILE
    )


def therapeutics_modules(directory: Path | None = None) -> dict[str, Any]:
    return _read_bundle_json(
        directory or therapeutics_static_directory(), THERAPEUTICS_MODULES_FILE
    )


def therapeutics_entry_url(directory: Path | None = None) -> str:
    return cast(str, therapeutics_bundle(directory)["entry_url"])


def verify_therapeutics_bundle(directory: Path | None = None) -> dict[str, Any]:
    """Raise unless the manifest, metrics, module inventory and caps agree.

    The manifest is the source of truth for which files are reachable; the
    installed files are the source of truth for decoded bytes and SHA-256; the
    metrics carry the pinned build Node's gzip measurement. Every number is
    cross-checked so a stale or edited metrics file cannot ship. Each byte cap
    fails independently.
    """
    root = directory or therapeutics_static_directory()
    bundle = therapeutics_bundle(root)
    metrics = therapeutics_metrics(root)
    modules = therapeutics_modules(root)

    problems: list[str] = []
    if metrics.get("entry_url") != bundle["entry_url"]:
        problems.append(
            f"metrics entry {metrics.get('entry_url')!r} != manifest {bundle['entry_url']!r}"
        )
    if metrics.get("entry_file") != bundle["entry_file"]:
        problems.append("metrics entry file disagrees with the manifest")
    if metrics.get("decodedJsBytes") != bundle["decoded_js_bytes"]:
        problems.append("metrics decoded JavaScript bytes disagree with the emitted files")
    if metrics.get("decodedCssBytes") != bundle["decoded_css_bytes"]:
        problems.append("metrics decoded CSS bytes disagree with the emitted files")
    approved_caps = {
        "decodedJsBytes": THERAPEUTICS_JS_CAP_BYTES,
        "gzipJsBytes": THERAPEUTICS_JS_GZIP_CAP_BYTES,
        "decodedCssBytes": THERAPEUTICS_CSS_CAP_BYTES,
    }
    if metrics.get("caps") != approved_caps:
        problems.append("metrics caps do not match the owner-approved budgets")

    measured = {item["url"]: item for item in metrics.get("files", [])}
    css_measured = {item["url"]: item for item in metrics.get("css", [])}

    def installed_bytes(item: dict[str, Any]) -> bytes:
        return (root / item["file"]).read_bytes()

    def check(item: dict[str, Any], collection: dict[str, Any], *, gzip: bool) -> None:
        record = collection.get(item["url"])
        if record is None:
            problems.append(f"metrics omit reachable asset: {item['url']}")
            return
        data = installed_bytes(item)
        if record.get("bytes") != len(data):
            problems.append(f"metrics bytes disagree for {item['url']}")
        if record.get("sha256") != hashlib.sha256(data).hexdigest():
            problems.append(f"metrics SHA-256 disagrees for {item['url']}")
        if gzip:
            length = record.get("gzipBytes")
            if not isinstance(length, int) or length <= 0:
                problems.append(f"metrics omit a positive gzip length for {item['url']}")

    for item in bundle["js"]:
        check(item, measured, gzip=True)
    for item in bundle["css"]:
        check(item, css_measured, gzip=False)
    for url in measured:
        if url not in {item["url"] for item in bundle["js"]}:
            problems.append(f"metrics declare an unreachable JavaScript asset: {url}")
    for url in css_measured:
        if url not in {item["url"] for item in bundle["css"]}:
            problems.append(f"metrics declare an unreachable CSS asset: {url}")

    gzip_total = sum(int(record.get("gzipBytes", 0)) for record in measured.values())
    if metrics.get("gzipJsBytes") != gzip_total:
        problems.append("metrics build-gzip total disagrees with the per-file lengths")
    if bundle["decoded_js_bytes"] > THERAPEUTICS_JS_CAP_BYTES:
        problems.append(
            f"decoded JavaScript is {bundle['decoded_js_bytes']} bytes, "
            f"cap is {THERAPEUTICS_JS_CAP_BYTES}"
        )
    if gzip_total > THERAPEUTICS_JS_GZIP_CAP_BYTES:
        problems.append(
            f"build-gzip JavaScript is {gzip_total} bytes, cap is {THERAPEUTICS_JS_GZIP_CAP_BYTES}"
        )
    if bundle["decoded_css_bytes"] > THERAPEUTICS_CSS_CAP_BYTES:
        problems.append(
            f"decoded CSS is {bundle['decoded_css_bytes']} bytes, "
            f"cap is {THERAPEUTICS_CSS_CAP_BYTES}"
        )

    registrations = [str(value) for value in metrics.get("requiredRegistrations", [])]
    if registrations != list(THERAPEUTICS_REQUIRED_REGISTRATIONS):
        problems.append(
            "metrics do not record the five required ECharts registrations: "
            + ", ".join(THERAPEUTICS_REQUIRED_REGISTRATIONS)
        )
    module_ids = [str(value) for value in modules.get("modules", [])]
    for required in modules.get("requiredModules", []):
        if not any(item == required or item.endswith(f"/{required}") for item in module_ids):
            problems.append(f"required module missing from the build output: {required}")
    for value in module_ids:
        chart = re.match(r"echarts/lib/chart/[^/]+/install[^/]*\.js$", value)
        if chart and value not in THERAPEUTICS_APPROVED_CHART_INSTALLERS:
            problems.append(f"unapproved chart installer present in the build output: {value}")
        renderer = re.match(r"echarts/lib/renderer/(install[^/]*\.js)$", value)
        if renderer and renderer.group(1) not in THERAPEUTICS_APPROVED_RENDERERS:
            problems.append(f"unapproved renderer installer present in the build output: {value}")
        if (
            re.match(r"echarts/lib/component/[^/]+/install[^/]*\.js$", value)
            and value not in THERAPEUTICS_APPROVED_COMPONENT_INSTALLERS
        ):
            problems.append(f"unapproved component installer present in the build output: {value}")
        if value in {"echarts/index.js", "echarts/dist/echarts.js"}:
            problems.append(f"all-in-one ECharts bundle present in the build output: {value}")
    for prefix in modules.get("forbiddenPrefixes", []):
        if any(item.startswith(prefix) for item in module_ids):
            problems.append(f"forbidden module present in the build output: {prefix}")

    bundle["gzip_js_bytes"] = gzip_total
    bundle["headroom"] = {
        "decodedJsBytes": THERAPEUTICS_JS_CAP_BYTES - bundle["decoded_js_bytes"],
        "gzipJsBytes": THERAPEUTICS_JS_GZIP_CAP_BYTES - gzip_total,
        "decodedCssBytes": THERAPEUTICS_CSS_CAP_BYTES - bundle["decoded_css_bytes"],
    }
    if problems:
        raise TherapeuticsBundleError("; ".join(problems))
    return bundle
