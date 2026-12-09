"""Shared therapeutic identity and state service (spec 005, slice 1).

One server-owned resolver builds the assessed-INN index from A's verified
snapshot and serves the directory, the detail routes and the cohort-table
evidence links. Slice 1 fills the identity, navigation and native state
boundary only; the cohort, source and evidence panels are added by later
slices and are deliberately absent here, so no page claims evidence that does
not exist yet.

The index is metadata about the assessed INN: it is independent of filters,
exposure partitions, ADA availability and the success of the therapeutic join.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from ida.data_v2 import ProjectedRow, Snapshot

#: C's frozen trial-year rule lives in the overview service; E reuses it by
#: reference so a four-digit year means exactly the same thing on both pages.
from ida.overview import trial_year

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
    # No E4 eligibility exists in this slice, so only the default presentation
    # mode is accepted. A nondefault mode is rejected and never exposed.
    if comparison not in COMPARISON_MODES or comparison != DEFAULT_COMPARISON:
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


def detail_controls(
    entry: TherapeuticIdentity, snapshot: Snapshot, filters: DetailFilters
) -> dict[str, Any]:
    """Template-ready form vocabulary and chip actions for the detail page."""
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
    }
