"""Public contract tests for spec 005 slice 1: directory, identity and state.

Covers AC1 (identity index, exact-case identities, original labels, shared
product IDs, empty/colliding slugs, deterministic listing, search, unknown-slug
404) and the native/server portions of AC8 (404/422/503/empty statuses on the
HTML and data routes, recovery actions and canonical query state).

Every test builds its own verified-snapshot object from synthetic source rows;
no test reads `data/idc/` or the network. The directory, detail and data routes
reuse the same validated 002 snapshot, so a missing snapshot is exercised by
patching the application's snapshot accessor.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

import ida.app as app_module
from ida import idc_manifest
from ida.app import DataUnavailableError, app, get_cohorts
from ida.data_v2 import (
    CLINICAL_FIELDS,
    DataSnapshotError,
    ProjectedRow,
    Snapshot,
    _routed_derived,
    _select_timepoints,
)
from ida.models import Cohort
from ida.therapeutics import (
    PUBLISHED_FIELDS,
    PUBLISHED_FILE,
    PUBLISHED_LEVELS,
    IdentityIndex,
    InvalidDetailFilters,
    PublishedAggregates,
    PublishedAggregatesError,
    build_identity_index,
    build_therapeutic_projection,
    canonical_query,
    filter_chips,
    inn_slug,
    load_published_aggregates,
    observation_panel,
    parse_detail_query,
    project_published_aggregates,
    selected_rows,
    year_key,
)

client = TestClient(app)

PINNED_COMMIT = "f5a381206c37585b1fd2f120d9b188c86360534a"


def make_row(
    index: int,
    inn: str,
    product_id: str,
    trade_name: str = "",
    *,
    selected: bool = True,
    exposure: str = "exposed",
    n: int | None = 100,
    x: int | None = 5,
    trial_id: str = "CT0001",
    arm: str = "A1",
    target: str = "Anti-Testmab Antibodies",
    indication: str = "Cancer and neoplasms",
    route: str = "Intravenous",
    start_date: str = "2020-01-01",
    therapeutic: dict[str, str] | None = None,
    clinical_extra: dict[str, str] | None = None,
    derived_extra: dict[str, object] | None = None,
) -> ProjectedRow:
    """One projected source row with the fields the E detail panels read. Test-only."""
    clinical = dict.fromkeys(CLINICAL_FIELDS, "")
    clinical.update(
        {
            "Trial ID": trial_id,
            "Molecule Assessed for ADA INN Name": inn,
            "Therapeutic Assessed for ADA Trade name": trade_name,
            "Therapeutic Assessed for ADA ID": product_id,
            "IDC Row identifier": f"{trial_id}_{arm}_{index:03d}",
            "Immunogenicity testing": target,
            "Therapeutic Exposure Status": exposure,
            "Disease Indication Category": indication,
            "Therapeutic Route of Administration": route,
            "Trial Start Date": start_date,
            "Number of Patients analyzed for ADA": "" if n is None else str(n),
            "Number of ADA+ patients": "" if x is None else str(x),
        }
    )
    if clinical_extra:
        clinical.update(clinical_extra)
    count_issue = None
    if n is None:
        count_issue = "missing_n"
    elif x is None:
        count_issue = "missing_x"
    wilson = None
    from decimal import Decimal

    if n is not None and x is not None and n > 0 and 0 <= x <= n:
        from ida.data_v2 import _wilson_percent

        bounds = _wilson_percent(x, n)
        if bounds is not None:
            wilson = [bounds[0], bounds[1]]
    derived: dict[str, object] = {
        "cohort_key": [trial_id, arm, target],
        "selected_timepoint": selected and count_issue is None,
        "exposure": exposure,
        "ada_n": n,
        "ada_x": x,
        "ada_rate_percent": (
            Decimal(100 * x) / n if n is not None and x is not None and n > 0 else None
        ),
        "source_ada_percent": None,
        "ada_discrepancy_pp": None,
        "ada_discrepancy_flag": None,
        "count_issue": count_issue,
        "identity_issue": None,
        "wilson95": wilson,
        "cohort_wilson95": wilson if selected and count_issue is None else None,
        "has_assay_description": False,
        "has_nab": False,
        "has_titer": False,
        "assay_reporting": "not_reported",
        "nab_reporting": "not_reported",
        "therapeutic_join_issue": None if therapeutic is not None else "unmatched",
        "pk_impact": "not_reported",
        "efficacy_impact": "not_reported",
    }
    if derived_extra:
        derived.update(derived_extra)
    return ProjectedRow(
        source_index=index,
        clinical=clinical,
        therapeutic=therapeutic,
        derived=derived,
    )


def make_snapshot(rows: list[ProjectedRow]) -> Snapshot:
    """A verified snapshot carrying only the projected rows under test."""
    return Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=tuple(rows),
        controlled_values={},
        column_definitions={},
    )


def validated_row(
    index: int,
    inn: str,
    product_id: str,
    trade_name: str = "",
    *,
    n: int | None = 100,
    x: int | None = 5,
    trial_id: str = "CT0001",
    arm: str = "A1",
    target: str = "Anti-Testmab Antibodies",
    indication: str = "Cancer and neoplasms",
    route: str = "Intravenous",
    start_date: str = "2020-01-01",
    exposure: str = "Therapeutic Exposed",
    therapeutic: dict[str, str] | None = None,
    clinical_extra: dict[str, str] | None = None,
) -> ProjectedRow:
    """One source row derived and selected by A's own rules, not test copies.

    Counts are parsed, rates and Wilson bounds are computed and the selected
    timepoint is chosen by `_routed_derived` and `_select_timepoints` from 002.
    """
    clinical = dict.fromkeys(CLINICAL_FIELDS, "")
    clinical.update(
        {
            "Trial ID": trial_id,
            "Molecule Assessed for ADA INN Name": inn,
            "Therapeutic Assessed for ADA Trade name": trade_name,
            "Therapeutic Assessed for ADA ID": product_id,
            "IDC Row identifier": f"{trial_id}_{arm}_{index:03d}",
            "Immunogenicity testing": target,
            "Therapeutic Exposure Status": exposure,
            "Disease Indication Category": indication,
            "Therapeutic Route of Administration": route,
            "Trial Start Date": start_date,
            "Number of Patients analyzed for ADA": "" if n is None else str(n),
            "Number of ADA+ patients": "" if x is None else str(x),
        }
    )
    if clinical_extra:
        clinical.update(clinical_extra)
    join_issue = None if therapeutic is not None else "unmatched"
    derived = _routed_derived(clinical, join_issue)
    return ProjectedRow(
        source_index=index,
        clinical=clinical,
        therapeutic=therapeutic,
        derived=derived,
    )


def select_timepoints(rows: list[ProjectedRow]) -> list[ProjectedRow]:
    """Run A's own selection over freshly derived rows and return them."""
    _select_timepoints([row.derived for row in rows])
    return rows


def identity(snapshot: Snapshot) -> IdentityIndex:
    """Build the shared identity index from a controlled snapshot."""
    return build_identity_index(snapshot)


def catalogue_rows() -> list[ProjectedRow]:
    """A directory snapshot with deterministic order and shared product IDs.

    `Adalimumab` has two products and case-only trade-name spellings; `Zeta`,
    `alpha` and `Beta` prove code-point order; the shared `PR_SHARED` ID appears
    under both `Adalimumab` and `Beta`.
    """
    return [
        make_row(1, "Zeta", "PR_Z", "Zeta brand"),
        make_row(2, "alpha", "PR_A", "alpha brand"),
        make_row(3, "Beta", "PR_SHARED", "Beta brand"),
        make_row(4, "Adalimumab", "PR_0003", "HUMIRA", indication="Inflammation"),
        make_row(5, " Adalimumab ", "PR_0004", "humira", indication="Inflammation"),
        make_row(6, "Adalimumab", "PR_SHARED", "HUMIRA"),
        make_row(
            7,
            "Adalimumab",
            "PR_0004",
            "Hyrimoz",
            exposure="naive",
            indication="Inflammation",
            start_date="2019-01-01",
        ),
    ]


@contextmanager
def served(snapshot: Snapshot | None, cohorts: list[Cohort] | None = None) -> Iterator[TestClient]:
    """Serve one controlled snapshot and optional v1 cohorts for one request block."""
    original = app_module._verified_v2_snapshot

    def snapshot_accessor() -> Snapshot:
        if snapshot is None:
            raise DataSnapshotError("controlled failure")
        return snapshot

    app_module._verified_v2_snapshot = snapshot_accessor
    if cohorts is not None:
        app.dependency_overrides[get_cohorts] = lambda: cohorts
    try:
        yield client
    finally:
        app_module._verified_v2_snapshot = original
        if cohorts is not None:
            app.dependency_overrides.pop(get_cohorts, None)


@pytest.fixture
def catalogue_client() -> Iterator[TestClient]:
    """Serve the directory/detail snapshot through the real HTTP routes."""
    with served(make_snapshot(catalogue_rows())) as controlled:
        yield controlled


# ---------------------------------------------------------------------------
# Identity index and slug generation
# ---------------------------------------------------------------------------


def test_slug_uses_ascii_lowercase_and_collapses_non_ascii_runs() -> None:
    """The frozen slug algorithm: ASCII lowercase, runs outside [a-z0-9] -> `-`."""
    assert inn_slug("Adalimumab") == "adalimumab"
    assert inn_slug("A-dmDT390-bisFV") == "a-dmdt390-bisfv"
    assert inn_slug("  IL-6  ") == "il-6"
    assert inn_slug("Infliximab / biosimilar") == "infliximab-biosimilar"
    assert inn_slug("!!!") == ""
    assert inn_slug("") == ""


def test_index_keeps_original_labels_under_the_trimmed_key() -> None:
    """Keys trim boundaries; the literal source spellings stay as labels."""
    rows = [
        make_row(1, "Adalimumab", "PR_0003", "HUMIRA"),
        make_row(2, " Adalimumab ", "PR_0004", "humira"),
    ]
    index = identity(make_snapshot(rows))

    assert [entry.inn for entry in index.entries] == ["Adalimumab"]
    entry = index.entries[0]
    assert entry.labels == (" Adalimumab ", "Adalimumab")
    assert [product.product_id for product in entry.products] == ["PR_0003", "PR_0004"]
    assert entry.products[0].trade_names == ("HUMIRA",)
    assert entry.products[1].trade_names == ("humira",)
    assert entry.href == "/therapeutics/adalimumab"


def test_case_distinct_keys_are_separate_identities_that_collide_on_the_slug() -> None:
    """`Adalimumab` and `adalimumab` are distinct keys with one slug."""
    rows = [
        make_row(1, "Adalimumab", "PR_0003"),
        make_row(2, "adalimumab", "PR_0005"),
    ]
    index = identity(make_snapshot(rows))

    assert index.entries == ()
    assert index.diagnostics["colliding_inns"] == 2
    assert index.href_for_inn("Adalimumab") is None
    assert index.href_for_inn("adalimumab") is None


def test_shared_product_id_stays_a_key_within_each_assessed_inn() -> None:
    """One product ID under two INNs never merges the identities."""
    index = identity(make_snapshot(catalogue_rows()))

    adalimumab = index.entry_for_inn("Adalimumab")
    beta = index.entry_for_inn("Beta")
    assert adalimumab is not None and beta is not None
    assert adalimumab.slug != beta.slug
    assert "PR_SHARED" in {product.product_id for product in adalimumab.products}
    assert "PR_SHARED" in {product.product_id for product in beta.products}


def test_empty_and_colliding_slugs_are_counted_separately_without_links() -> None:
    """One empty-slug INN and two colliding INNs, counted independently."""
    rows = [
        make_row(1, "A B", "PR_1"),
        make_row(2, "A-B", "PR_2"),
        make_row(3, "!!!", "PR_3"),
        make_row(4, "Kept", "PR_4"),
    ]
    index = identity(make_snapshot(rows))

    assert index.diagnostics["empty_slug_inns"] == 1
    assert index.diagnostics["colliding_inns"] == 2
    assert [entry.inn for entry in index.entries] == ["Kept"]
    for excluded in ("A B", "A-B", "!!!"):
        assert index.href_for_inn(excluded) is None
    assert index.resolve_slug("a-b") is None
    assert index.resolve_slug("") is None


def test_index_ignores_filters_rates_and_join_success() -> None:
    """An INN appears even when its rows are naive, unselected or unjoined."""
    rows = [
        make_row(1, "Nabbed", "PR_1", selected=False, exposure="excluded", n=0),
        make_row(2, "Nabbed", "PR_2", selected=False, exposure="naive"),
    ]
    index = identity(make_snapshot(rows))

    entry = index.entry_for_inn("Nabbed")
    assert entry is not None
    assert entry.slug == "nabbed"
    assert {product.product_id for product in entry.products} == {"PR_1", "PR_2"}


# ---------------------------------------------------------------------------
# Directory route (AC1)
# ---------------------------------------------------------------------------


def test_directory_lists_each_inn_once_in_code_point_order(
    catalogue_client: TestClient,
) -> None:
    """The directory is deterministic and links one canonical URL per INN."""
    response = catalogue_client.get("/therapeutics")

    assert response.status_code == 200
    html = response.text
    results = _directory_results(html)
    assert list(results) == ["Adalimumab", "Beta", "Zeta", "alpha"]
    for name, href in results.items():
        assert href == f"/therapeutics/{inn_slug(name)}"
    assert html.count('id="directory-results"') == 1


def _directory_results(html: str) -> dict[str, str]:
    """Return the directory result label -> href map in document order."""
    import re

    block = re.search(r'<ul id="directory-results">(.*?)</ul>', html, re.S)
    if block is None:
        return {}
    pairs = re.findall(r'<a class="directory-link" href="([^"]+)">([^<]+)</a>', block.group(1))
    return {name.strip(): href for href, name in pairs}


def test_directory_search_is_trimmed_case_folded_and_searches_trade_names(
    catalogue_client: TestClient,
) -> None:
    """`q` matches INN and assessed trade names, case-folded after trimming."""
    by_inn = catalogue_client.get("/therapeutics?q=%20ADALIM%20")
    by_trade = catalogue_client.get("/therapeutics?q=humira")

    assert by_inn.status_code == 200
    assert list(_directory_results(by_inn.text)) == ["Adalimumab"]
    assert list(_directory_results(by_trade.text)) == ["Adalimumab"]


def test_directory_blank_query_is_omitted_and_shows_every_linked_inn(
    catalogue_client: TestClient,
) -> None:
    """A blank `q` is the default state and the search input stays empty."""
    html = catalogue_client.get("/therapeutics?q=%20%20").text

    assert list(_directory_results(html)) == ["Adalimumab", "Beta", "Zeta", "alpha"]
    assert 'id="directory-search"' in html
    assert 'value=""' in html


def test_directory_no_result_has_a_named_message_and_clear_action(
    catalogue_client: TestClient,
) -> None:
    """A valid zero-match search is 200 with a real Clear action."""
    response = catalogue_client.get("/therapeutics?q=doesnotexist")

    assert response.status_code == 200
    html = response.text
    assert 'id="directory-empty"' in html
    assert "No matching active substances" in html
    assert 'id="directory-clear"' in html
    assert 'href="/therapeutics"' in html
    assert _directory_results(html) == {}


def test_directory_diagnostic_is_independent_of_search() -> None:
    """The empty/collision counts stay visible with and without a query."""
    rows = [
        make_row(1, "A B", "PR_1"),
        make_row(2, "A-B", "PR_2"),
        make_row(3, "!!!", "PR_3"),
        make_row(4, "Kept", "PR_4"),
    ]
    with served(make_snapshot(rows)) as controlled:
        for path in ("/therapeutics", "/therapeutics?q=nomatch"):
            html = controlled.get(path).text
            assert 'data-empty-slug-count="1"' in html
            assert 'data-colliding-inn-count="2"' in html


# ---------------------------------------------------------------------------
# Detail and data routes (AC1 / native AC8)
# ---------------------------------------------------------------------------


def test_detail_resolves_the_canonical_slug_and_preserves_labels(
    catalogue_client: TestClient,
) -> None:
    """The canonical URL resolves to the exact-case INN with literal labels."""
    response = catalogue_client.get("/therapeutics/adalimumab")

    assert response.status_code == 200
    html = response.text
    assert 'id="therapeutic-name">Adalimumab<' in html
    assert 'id="identity-labels"' in html
    assert " Adalimumab " in html
    assert 'data-product-id="PR_0003"' in html
    assert 'data-product-id="PR_0004"' in html
    assert "HUMIRA" in html and "humira" in html
    assert 'id="panel-e2"' in html
    assert 'id="panel-e7"' in html
    assert "evidence-pending" not in html


def test_unknown_noncanonical_and_colliding_slugs_return_404(
    catalogue_client: TestClient,
) -> None:
    """Unknown, wrong-case and colliding slugs are 404 on HTML and JSON."""
    for slug in ("doesnotexist", "Adalimumab", "a-b"):
        html = catalogue_client.get(f"/therapeutics/{slug}")
        data = catalogue_client.get(f"/therapeutics/{slug}/data")
        assert html.status_code == 404, slug
        assert 'id="recovery-link"' in html.text
        assert "therapeutic directory" in html.text.lower()
        assert data.status_code == 404, slug
        assert data.json() == {"error": "unknown_therapeutic"}


SUCCESS_KEYS = {
    "view_version",
    "dataset_version",
    "slug",
    "query",
    "state",
    "identity",
    "panels",
    "observations",
}


def test_valid_ready_data_request_exposes_no_partial_success(
    catalogue_client: TestClient,
) -> None:
    """A valid ready request is the complete frozen success body, not a stub."""
    snapshot = make_snapshot(catalogue_rows())
    response = catalogue_client.get("/therapeutics/adalimumab/data")

    assert response.status_code == 200
    payload = response.json()
    assert_complete_success(payload, snapshot)
    assert payload["slug"] == "adalimumab"
    assert payload["query"] == {}
    assert payload["state"] == "ready"
    assert payload["panels"]["kpi"]["exposed_cohorts"] == 3
    assert payload["panels"]["kpi"]["naive_cohorts"] is None
    assert payload["panels"]["e1"]["inn"] == "Adalimumab"
    assert payload["panels"]["controls"]["exploratory"] is False
    assert payload["focus"]["selected"] is None
    assert {entry["kind"] for entry in payload["focus"]["entries"]} == {
        "trial",
        "product",
        "indication",
        "route",
        "year",
    }
    # Focus never changes scientific membership or totals.
    without_focus = catalogue_client.get(
        "/therapeutics/adalimumab/data?focus_kind=product&focus_value=PR_0003"
    )
    assert without_focus.status_code == 200
    focused = without_focus.json()
    assert_complete_success(focused, snapshot)
    assert focused["panels"] == payload["panels"]
    assert focused["state"] == payload["state"]
    assert focused["focus"]["selected"] == {"kind": "product", "value": "PR_0003"}


def test_valid_empty_data_request_exposes_no_partial_success(
    catalogue_client: TestClient,
) -> None:
    """A valid no-match request is the complete empty success body."""
    snapshot = make_snapshot(catalogue_rows())
    response = catalogue_client.get("/therapeutics/adalimumab/data?year_to=2000")

    assert response.status_code == 200
    payload = response.json()
    assert_complete_success(payload, snapshot)
    assert payload["state"] == "empty"
    assert payload["query"] == {"year_to": "2000"}
    assert payload["panels"]["kpi"]["exposed_cohorts"] == 0
    assert payload["panels"]["kpi"]["exposed"] == []
    assert payload["panels"]["kpi"]["trials"] == 0
    # Contractually retained metadata: identity, diagnostics, E8 and controls.
    assert payload["panels"]["e1"]["inn"] == "Adalimumab"
    assert payload["panels"]["e8"]["diagnostics"] is None
    assert payload["panels"]["controls"]["exploratory"] is True
    assert payload["panels"]["controls"]["chips"][0]["key"] == "year"


def test_detail_filters_are_canonical_and_select_the_exposed_partition() -> None:
    """Active scientific filters survive in canonical order with defaults omitted."""
    snapshot = make_snapshot(catalogue_rows())
    entry = identity(snapshot).entry_for_inn("Adalimumab")
    assert entry is not None
    filters = parse_detail_query(
        [
            ("product", "PR_0003"),
            ("baseline", "1"),
            ("hide_small", "1"),
            ("year_from", "2019"),
        ],
        entry,
        snapshot,
    )
    assert canonical_query(filters) == {
        "product": "PR_0003",
        "baseline": "1",
        "hide_small": "1",
        "year_from": "2019",
    }


@pytest.mark.parametrize("mode", ["head-to-head", "originator-only", "both", " "])
def test_only_the_default_or_blank_comparison_mode_is_accepted(mode: str) -> None:
    """Without eligible E4, a nondefault mode is rejected; blank and default pass."""
    snapshot = make_snapshot(catalogue_rows())
    entry = identity(snapshot).entry_for_inn("Adalimumab")
    assert entry is not None

    if mode.strip() and mode != "both":
        with pytest.raises(InvalidDetailFilters):
            parse_detail_query([("comparison", mode)], entry, snapshot)
    else:
        filters = parse_detail_query([("comparison", mode)], entry, snapshot)
        # Defaults (including the default comparison mode) never enter the URL.
        assert canonical_query(filters) == {}


@pytest.mark.parametrize("mode", ["head-to-head", "originator-only"])
def test_nondefault_comparison_modes_are_rejected_on_both_routes(
    catalogue_client: TestClient, mode: str
) -> None:
    """A nondefault comparison mode is 422 on HTML and JSON, never exposed."""
    html = catalogue_client.get(f"/therapeutics/adalimumab?comparison={mode}")
    data = catalogue_client.get(f"/therapeutics/adalimumab/data?comparison={mode}")

    assert html.status_code == 422
    assert 'data-invalid-field="comparison"' in html.text
    # The rejected value is named by field only and never echoed back.
    assert mode not in html.text
    assert data.status_code == 422
    assert data.json() == {"error": "invalid_filters", "fields": ["comparison"]}


def test_valid_empty_detail_is_200_and_offers_reset_not_retry(
    catalogue_client: TestClient,
) -> None:
    """A valid no-match combination is an empty native state with Reset."""
    html = catalogue_client.get("/therapeutics/adalimumab?year_to=2000")

    assert html.status_code == 200
    assert 'id="therapeutic-empty"' in html.text
    assert 'id="therapeutic-reset"' in html.text
    assert 'id="recovery-link"' not in html.text
    assert "Retry" not in html.text


@pytest.mark.parametrize(
    ("pairs", "fields"),
    [
        ([("nonsense", "x")], ["nonsense"]),
        ([("product", "PR_0003"), ("product", "PR_0004")], ["product"]),
        ([("product", "PR_MISSING")], ["product"]),
        ([("indication", "Not a category")], ["indication"]),
        ([("baseline", "0")], ["baseline"]),
        ([("hide_small", "maybe")], ["hide_small"]),
        ([("comparison", "ranked")], ["comparison"]),
        ([("year_from", "1899")], ["year_from"]),
        ([("year_to", "20x0")], ["year_to"]),
        ([("year_from", "2021"), ("year_to", "2020")], ["year_from", "year_to"]),
    ],
)
def test_invalid_detail_filters_return_422_with_field_names_only(
    pairs: list[tuple[str, str]], fields: list[str]
) -> None:
    """Unknown/repeated/invalid values name the fields and never echo the input."""
    with served(make_snapshot(catalogue_rows())) as controlled:
        query = "&".join(f"{name}={value}" for name, value in pairs)
        data = controlled.get(f"/therapeutics/adalimumab/data?{query}")
        assert data.status_code == 422
        body = data.json()
        assert body == {"error": "invalid_filters", "fields": fields}

        html = controlled.get(f"/therapeutics/adalimumab?{query}")
        assert html.status_code == 422
        assert 'id="therapeutic-reset"' in html.text
        for field in fields:
            assert f'data-invalid-field="{field}"' in html.text
        for value in {value for _, value in pairs}:
            if len(value) > 2:
                assert value not in data.text
                assert value not in html.text


def test_blank_optional_detail_fields_mean_unset(catalogue_client: TestClient) -> None:
    """Blank form fields are the default state, not invalid values."""
    html = catalogue_client.get(
        "/therapeutics/adalimumab?product=&baseline=&year_from=&comparison="
    )
    data = catalogue_client.get(
        "/therapeutics/adalimumab/data?product=&baseline=&year_from=&comparison="
    )

    # The native page treats the blanks as unset, not a 422 and not an R11 filter.
    assert html.status_code == 200
    assert 'id="therapeutic-ready"' in html.text
    assert 'id="invalid-fields"' not in html.text
    assert 'id="exploratory-banner"' not in html.text
    # The JSON route returns the complete success body with the canonical query.
    assert data.status_code == 200
    payload = data.json()
    assert_complete_success(payload, make_snapshot(catalogue_rows()))
    assert payload["query"] == {}
    assert payload["state"] == "ready"
    assert payload["panels"]["controls"]["exploratory"] is False


def test_parse_detail_query_rejects_without_a_snapshot() -> None:
    """Validation errors carry distinct field names in code-point order."""
    snapshot = make_snapshot(catalogue_rows())
    entry = identity(snapshot).entry_for_inn("Adalimumab")
    assert entry is not None
    with pytest.raises(InvalidDetailFilters) as caught:
        parse_detail_query(
            [("year_to", "20x0"), ("nonsense", "x"), ("year_to", "2020")],
            entry,
            snapshot,
        )
    assert caught.value.fields == ["nonsense", "year_to"]


# ---------------------------------------------------------------------------
# Shared snapshot boundary: 503 and root links
# ---------------------------------------------------------------------------


def test_directory_detail_and_data_return_503_when_the_snapshot_fails() -> None:
    """A failed verified snapshot gives 503 plus the native Retry recovery."""
    with served(None) as controlled:
        directory = controlled.get("/therapeutics")
        detail = controlled.get("/therapeutics/adalimumab")
        data = controlled.get("/therapeutics/adalimumab/data")

    assert directory.status_code == 503
    assert 'id="unavailable"' in directory.text
    assert 'id="recovery-link"' in directory.text
    assert ">Retry<" in directory.text
    assert detail.status_code == 503
    assert 'id="recovery-link"' in detail.text
    assert data.status_code == 503
    assert data.json() == {"error": "therapeutic_evidence_unavailable"}


def test_root_links_known_inns_without_changing_the_destination() -> None:
    """The cohort table links indexed INNs and leaves unknown ones as text."""
    cohorts = [
        Cohort(
            row_id="CT0001_A1_001",
            trial_id="CT0001",
            inn_name="Adalimumab",
            indication_category="Inflammation",
            route="Subcutaneous",
            n_analyzed=100,
            n_ada_positive=5,
            ada_frequency_percent=5.0,
        ),
        Cohort(
            row_id="CT0002_A1_001",
            trial_id="CT0002",
            inn_name="Unindexed",
            indication_category="Inflammation",
            route="Subcutaneous",
            n_analyzed=50,
            n_ada_positive=2,
            ada_frequency_percent=4.0,
        ),
    ]
    with served(make_snapshot(catalogue_rows()), cohorts) as controlled:
        response = controlled.get("/cohorts?inn=")

    assert response.status_code == 200
    html = response.text
    assert (
        '<a class="inn-evidence-link" href="/therapeutics/adalimumab" '
        'aria-label="Adalimumab — therapeutic evidence">Adalimumab</a>'
    ) in html
    assert ">Unindexed<" in html
    assert "/therapeutics/unindexed" not in html


def test_root_stays_available_when_the_snapshot_fails() -> None:
    """A missing E snapshot never breaks the cohort table."""
    cohorts = [
        Cohort(
            row_id="CT0001_A1_001",
            trial_id="CT0001",
            inn_name="Adalimumab",
            indication_category="Inflammation",
            route="Subcutaneous",
            n_analyzed=100,
            n_ada_positive=5,
            ada_frequency_percent=5.0,
        )
    ]
    with served(None, cohorts) as controlled:
        response = controlled.get("/cohorts")

    assert response.status_code == 200
    assert ">Adalimumab<" in response.text
    assert "inn-evidence-link" not in response.text


# ---------------------------------------------------------------------------
# Rework regressions (round 3): canonical blank search and contiguous targets
# ---------------------------------------------------------------------------


def test_blank_directory_search_redirects_to_the_bare_directory(
    catalogue_client: TestClient,
) -> None:
    """Blank or whitespace-only `q` lands on `/therapeutics` without a query."""
    for query in ("?q=", "?q=+", "?q=%20%09"):
        response = catalogue_client.get("/therapeutics" + query)

        assert [hop.status_code for hop in response.history] == [303], query
        assert response.history[0].headers["location"] == "/therapeutics", query
        assert response.status_code == 200, query
        assert response.url.query == b"", query
        assert 'name="q" value=""' in response.text, query
        assert 'class="directory-link" href="/therapeutics/adalimumab"' in response.text


def test_nonblank_directory_search_is_preserved_without_a_redirect(
    catalogue_client: TestClient,
) -> None:
    """A real search keeps its raw value, its query and its filtered result."""
    response = catalogue_client.get("/therapeutics?q= HUMIRA ")

    assert response.history == []
    assert response.status_code == 200
    assert dict(response.url.params) == {"q": " HUMIRA "}
    assert 'name="q" value="HUMIRA"' in response.text
    assert 'class="directory-link" href="/therapeutics/adalimumab"' in response.text
    assert 'class="directory-link" href="/therapeutics/beta"' not in response.text


def test_detail_search_form_posts_to_the_bare_directory(
    catalogue_client: TestClient,
) -> None:
    """The detail-page search form targets `/therapeutics`; a blank commit is canonical."""
    html = catalogue_client.get("/therapeutics/adalimumab").text
    form = re.search(r'<form id="therapeutic-search"[^>]*action="([^"]+)"', html)
    assert form is not None and form.group(1) == "/therapeutics"

    response = catalogue_client.get("/therapeutics?q=")

    assert [hop.status_code for hop in response.history] == [303]
    assert response.history[0].headers["location"] == "/therapeutics"


def test_checkbox_controls_make_the_label_the_contiguous_hit_area(
    catalogue_client: TestClient,
) -> None:
    """Each checkbox sits inside one label target that toggles it as a whole."""
    html = catalogue_client.get("/therapeutics/adalimumab").text
    expectations = (
        ("filter-baseline", "Include therapeutic-naive baseline"),
        ("filter-hide-small", "Hide small cohorts (fewer than 10 patients analyzed)"),
    )
    for control, text in expectations:
        pattern = (
            rf'<label class="filter-field filter-check" for="{control}">\s*'
            rf'<input[^>]*id="{control}"[^>]*>\s*'
            rf"<span>{re.escape(text)}</span>\s*</label>"
        )
        assert re.search(pattern, html, re.S), control


# ---------------------------------------------------------------------------
# Navigation (AC1)
# ---------------------------------------------------------------------------


EXPECTED_NAV = (
    ("Home", "/"),
    ("Overview", "/overview"),
    ("Cohorts", "/cohorts"),
    ("Therapeutics", "/therapeutics"),
    ("Methods", "/about/methods"),
)


def _nav_links(html: str) -> list[dict[str, str]]:
    """Return the ordered primary-navigation anchors of the shared shell."""
    import re

    nav = re.search(r'<nav id="primary-navigation"[^>]*>(.*?)</nav>', html, re.S)
    assert nav is not None
    return [
        {
            "text": re.sub(r"<[^>]+>", "", match.group("text")).strip(),
            "href": match.group("href"),
            "current": match.group("current"),
        }
        for match in re.finditer(
            r'<a href="(?P<href>[^"]+)"(?P<current>[^>]*)>(?P<text>[^<]*)</a>',
            nav.group(1),
        )
    ]


@pytest.mark.parametrize(
    ("path", "active"),
    [
        ("/therapeutics", "Therapeutics"),
        ("/therapeutics/adalimumab", "Therapeutics"),
    ],
)
def test_navigation_marks_exactly_one_current_link_on_e_directory_pages(
    catalogue_client: TestClient, path: str, active: str
) -> None:
    """Directory and detail pages mark `Therapeutics`, ordered after `Cohorts`."""
    html = catalogue_client.get(path).text
    links = _nav_links(html)

    assert [(link["text"], link["href"]) for link in links] == list(EXPECTED_NAV)
    assert [link["text"] for link in links if link["current"]] == [active]
    assert sum(1 for link in links if link["current"]) == 1


# ---------------------------------------------------------------------------
# Selection helper
# ---------------------------------------------------------------------------


def test_selected_rows_counts_only_selected_rows_and_visible_partitions() -> None:
    """Unselected and excluded source rows never reach the selected set."""
    snapshot = make_snapshot(catalogue_rows())
    entry = identity(snapshot).entry_for_inn("Adalimumab")
    assert entry is not None
    filters = parse_detail_query([], entry, snapshot)

    rows = selected_rows(snapshot, entry, filters)
    assert [row.source_index for row in rows] == [4, 5, 6]
    assert all(row.derived["selected_timepoint"] for row in rows)

    baseline = parse_detail_query([("baseline", "1")], entry, snapshot)
    with_baseline = selected_rows(snapshot, entry, baseline)
    assert [row.source_index for row in with_baseline] == [4, 5, 6, 7]


# ---------------------------------------------------------------------------
# Rework regressions (round 1 findings)
# ---------------------------------------------------------------------------


def test_native_form_defaults_redirect_to_the_canonical_url(
    catalogue_client: TestClient,
) -> None:
    """Blank native form fields 303 to the omitted-default canonical URL."""
    response = catalogue_client.get(
        "/therapeutics/adalimumab"
        "?product=&indication=&route=&baseline=&hide_small=&year_from=&year_to=&comparison="
    )

    assert [hop.status_code for hop in response.history] == [303]
    assert response.history[0].headers["location"] == "/therapeutics/adalimumab"
    assert response.status_code == 200
    assert 'id="exploratory-banner"' not in response.text


def test_native_commit_preserves_active_state_and_omits_defaults(
    catalogue_client: TestClient,
) -> None:
    """A native commit keeps permitted state, orders it canonically and drops blanks."""
    response = catalogue_client.get(
        "/therapeutics/adalimumab"
        "?product=&indication=&route=&baseline=1&hide_small=1&year_from=2019"
        "&year_to=&comparison="
    )

    assert [hop.status_code for hop in response.history] == [303]
    assert response.history[0].headers["location"] == (
        "/therapeutics/adalimumab?baseline=1&hide_small=1&year_from=2019"
    )
    assert response.status_code == 200
    assert 'id="exploratory-banner"' in response.text
    assert 'id="filter-baseline" name="baseline" value="1" checked' in response.text
    assert 'class="filter-chip" data-filter="baseline"' in response.text
    assert 'class="filter-chip" data-filter="year"' in response.text


def test_explicit_default_comparison_is_canonicalized_away(
    catalogue_client: TestClient,
) -> None:
    """The explicit default presentation mode is omitted from the canonical URL."""
    response = catalogue_client.get("/therapeutics/adalimumab?comparison=both")

    assert [hop.status_code for hop in response.history] == [303]
    assert response.history[0].headers["location"] == "/therapeutics/adalimumab"


def test_trade_label_literal_is_preserved_while_search_and_keys_normalize() -> None:
    """A padded trade label stays literal; the key is trimmed and search folds case."""
    snapshot = make_snapshot([make_row(1, "Padded", " PR_X ", "  HUMIRA  ")])
    entry = identity(snapshot).entry_for_inn("Padded")
    assert entry is not None

    product = entry.products[0]
    assert product.product_id == "PR_X"
    assert product.trade_names == ("  HUMIRA  ",)

    with served(snapshot) as controlled:
        for query in ("%20HUMIRA%20", "humira", "Humira"):
            results = _directory_results(controlled.get(f"/therapeutics?q={query}").text)
            assert list(results) == ["Padded"], query


def test_year_key_reuses_cs_exact_trial_year_rule() -> None:
    """E delegates to C's rule: first four characters, literal 19xx/20xx only."""
    assert year_key(make_row(1, "X", "P", start_date="2020-01-01")) == "2020"
    assert year_key(make_row(1, "X", "P", start_date="2019")) == "2019"
    assert year_key(make_row(1, "X", "P", start_date="1899-01-01")) == "~missing"
    assert year_key(make_row(1, "X", "P", start_date=" 2020-01-01")) == "~missing"
    assert year_key(make_row(1, "X", "P", start_date="")) == "~missing"


def test_year_range_is_one_removable_chip_and_removal_keeps_other_active_state() -> None:
    """The two year bounds remove as one chip; every other active value survives."""
    snapshot = make_snapshot(catalogue_rows())
    entry = identity(snapshot).entry_for_inn("Adalimumab")
    assert entry is not None
    filters = parse_detail_query(
        [
            ("product", "PR_0003"),
            ("baseline", "1"),
            ("hide_small", "1"),
            ("year_from", "2019"),
            ("year_to", "2021"),
        ],
        entry,
        snapshot,
    )

    chips = filter_chips(entry, filters)
    assert [chip["name"] for chip in chips].count("year") == 1
    assert "year_from" not in {chip["name"] for chip in chips}
    year_chip = next(chip for chip in chips if chip["name"] == "year")
    assert year_chip["label"] == "Years: 2019\u20132021"
    assert year_chip["remove_href"] == (
        "/therapeutics/adalimumab?product=PR_0003&baseline=1&hide_small=1"
    )

    product_chip = next(chip for chip in chips if chip["name"] == "product")
    assert product_chip["remove_href"] == (
        "/therapeutics/adalimumab?baseline=1&hide_small=1&year_from=2019&year_to=2021"
    )


def test_single_year_bound_is_still_one_removable_range_chip() -> None:
    """A one-sided range is one chip that drops whichever bound is set."""
    snapshot = make_snapshot(catalogue_rows())
    entry = identity(snapshot).entry_for_inn("Adalimumab")
    assert entry is not None
    filters = parse_detail_query([("year_from", "2019")], entry, snapshot)

    chips = filter_chips(entry, filters)
    assert len(chips) == 1
    assert chips[0]["name"] == "year"
    assert chips[0]["label"] == "Years: from 2019"
    assert chips[0]["remove_href"] == "/therapeutics/adalimumab"


def test_r11_banner_tracks_scientific_filters_including_valid_empty_results(
    catalogue_client: TestClient,
) -> None:
    """R11 shows for any active scientific filter, even a valid no-match state."""
    default = catalogue_client.get("/therapeutics/adalimumab")
    assert 'id="exploratory-banner"' not in default.text

    ready = catalogue_client.get("/therapeutics/adalimumab?baseline=1")
    assert ready.status_code == 200
    assert 'id="therapeutic-ready"' in ready.text
    assert 'id="exploratory-banner"' in ready.text
    assert "Exploratory: many comparisons, not adjusted" in ready.text
    # The baseline partition is labelled accurately and separately.
    assert "Therapeutic-naive baseline" in ready.text
    assert "Include therapeutic-naive baseline" in ready.text

    empty = catalogue_client.get("/therapeutics/adalimumab?year_to=2000")
    assert empty.status_code == 200
    assert 'id="therapeutic-empty"' in empty.text
    assert 'id="exploratory-banner"' in empty.text

    # Reset returns to the bare canonical URL and clears the banner.
    assert 'class="reset-link" href="/therapeutics/adalimumab"' in ready.text
    assert 'id="exploratory-banner"' not in default.text


def test_colliding_slug_is_404_while_unaffected_detail_and_directory_are_200() -> None:
    """A real slug collision never hides the remaining directory or detail routes."""
    rows = [
        make_row(1, "A B", "PR_1"),
        make_row(2, "A-B", "PR_2"),
        make_row(3, "Kept", "PR_4"),
        make_row(4, "Adalimumab", "PR_0003"),
    ]
    with served(make_snapshot(rows)) as controlled:
        directory = controlled.get("/therapeutics")
        colliding = controlled.get("/therapeutics/a-b")
        colliding_data = controlled.get("/therapeutics/a-b/data")
        kept = controlled.get("/therapeutics/kept")
        adalimumab = controlled.get("/therapeutics/adalimumab")

    assert directory.status_code == 200
    assert set(_directory_results(directory.text)) == {"Adalimumab", "Kept"}
    assert 'href="/therapeutics/a-b"' not in directory.text
    assert colliding.status_code == 404
    assert 'id="recovery-link"' in colliding.text
    assert colliding_data.status_code == 404
    assert colliding_data.json() == {"error": "unknown_therapeutic"}
    assert kept.status_code == 200
    assert 'id="therapeutic-name">Kept<' in kept.text
    assert adalimumab.status_code == 200


def _cohort(index: int, inn: str) -> Cohort:
    return Cohort(
        row_id=f"CT{index:04d}_A1_001",
        trial_id=f"CT{index:04d}",
        inn_name=inn,
        indication_category="Inflammation",
        route="Subcutaneous",
        n_analyzed=100,
        n_ada_positive=5,
        ada_frequency_percent=5.0,
    )


def _assert_exact_root_navigation(html: str) -> None:
    links = _nav_links(html)
    assert [(link["text"], link["href"]) for link in links] == list(EXPECTED_NAV)
    assert [link["text"] for link in links if link["current"]] == ["Cohorts"]
    assert sum(1 for link in links if link["current"]) == 1


def test_root_filtered_and_paginated_states_keep_exact_links_and_navigation() -> None:
    """Real filtered and paginated roots link only rendered INNs and mark Cohorts."""
    snapshot = make_snapshot(catalogue_rows())
    cohorts = [_cohort(index, "Adalimumab") for index in range(1, 51)] + [_cohort(999, "Beta")]
    with served(snapshot, cohorts) as controlled:
        filtered = controlled.get("/cohorts?inn=Adalimumab")
        second = controlled.get("/cohorts?page=2")

    assert filtered.status_code == 200
    assert 'href="/therapeutics/adalimumab"' in filtered.text
    assert 'href="/therapeutics/beta"' not in filtered.text
    _assert_exact_root_navigation(filtered.text)

    assert second.status_code == 200
    assert 'href="/therapeutics/beta"' in second.text
    assert 'href="/therapeutics/adalimumab"' not in second.text
    _assert_exact_root_navigation(second.text)


def test_root_503_keeps_exact_navigation_and_no_evidence_links() -> None:
    """An unavailable cohort table is 503 with exactly one current Cohorts link."""
    snapshot = make_snapshot(catalogue_rows())

    def unavailable() -> list[Cohort]:
        raise DataUnavailableError("controlled failure")

    original = app.dependency_overrides.get(get_cohorts)
    app.dependency_overrides[get_cohorts] = unavailable
    try:
        with served(snapshot) as controlled:
            response = controlled.get("/cohorts")
    finally:
        if original is None:
            app.dependency_overrides.pop(get_cohorts, None)
        else:
            app.dependency_overrides[get_cohorts] = original

    assert response.status_code == 503
    assert 'id="unavailable"' in response.text
    assert "inn-evidence-link" not in response.text
    _assert_exact_root_navigation(response.text)


def _visible_text(html: str) -> str:
    import re

    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def _unescape(value: str) -> str:
    import html as html_module

    return html_module.unescape(value)


def test_detail_retry_keeps_same_origin_path_and_query_and_recovers_state() -> None:
    """Retry carries the original query in the link but never renders it as text."""
    import re

    with served(None) as controlled:
        response = controlled.get("/therapeutics/adalimumab?baseline=1&product=PR_0003")
    assert response.status_code == 503
    match = re.search(r'id="recovery-link" href="([^"]+)"', response.text)
    assert match is not None
    retry_href = _unescape(match.group(1))
    assert retry_href == "/therapeutics/adalimumab?baseline=1&product=PR_0003"
    visible = _visible_text(response.text)
    assert "PR_0003" not in visible
    assert "baseline=1" not in visible

    with served(make_snapshot(catalogue_rows())) as controlled:
        recovered = controlled.get(retry_href)
    assert recovered.status_code == 200
    assert 'id="therapeutic-ready"' in recovered.text
    assert 'value="PR_0003" selected' in recovered.text
    assert 'id="filter-baseline" name="baseline" value="1" checked' in recovered.text


def test_directory_retry_keeps_same_origin_path_and_query_and_recovers_search() -> None:
    """The directory Retry keeps `q` in the link and restores the searched state."""
    import re

    with served(None) as controlled:
        response = controlled.get("/therapeutics?q=humira")
    assert response.status_code == 503
    match = re.search(r'id="recovery-link" href="([^"]+)"', response.text)
    assert match is not None
    assert match.group(1) == "/therapeutics?q=humira"
    assert "humira" not in _visible_text(response.text)

    with served(make_snapshot(catalogue_rows())) as controlled:
        recovered = controlled.get(match.group(1))
    assert recovered.status_code == 200
    assert list(_directory_results(recovered.text)) == ["Adalimumab"]
    assert 'value="humira"' in recovered.text


# ---------------------------------------------------------------------------
# Spec 005 slice 2: cohorts, partitions, sources and native evidence
# ---------------------------------------------------------------------------


def therapeutic_metadata(
    product_id: str,
    *,
    modality: str = "Protein",
    biosimilar: str = "",
    progeny: str = "",
    target: str = "TNF",
) -> dict[str, str]:
    """One joined therapeutic row used by the E1 projection tests."""
    return {
        "Therapeutic ID": product_id,
        "Protein Modality": modality,
        "Species": "Human",
        "Antibody Backbone": "IgG1",
        "Fc Modifications": "",
        "Conjugate Modification": "",
        "Conjugate Description": "",
        "Expression System": "",
        "Target(s) (Protein/Molecule)": target,
        "Mechanism of Action": "Neutralises the target",
        "Labelled as Biosimilar?": biosimilar,
        "Progeny of": progeny,
        "FDA approved": "Yes",
        "First FDA approval": "2018-01-01",
        "EU approval": "No",
        "First EU approval": "",
    }


def evidence_rows() -> list[ProjectedRow]:
    """Controlled cohorts that distinguish selection, partitions, counts and sources.

    Every row is derived and selected by A's own `_routed_derived` and
    `_select_timepoints`, so the fixture cannot claim a selection A would not
    make. Ref 2 (80/100) is the real IDC maximum for CT0002/A1; ref 1 (20/100)
    is an original row that stays listed.
    """
    reference = therapeutic_metadata("PR_REF", biosimilar="No")
    biosimilar = therapeutic_metadata(
        "PR_BIO", modality="protein", biosimilar="Yes", progeny="PR_REF"
    )
    orphan = therapeutic_metadata(
        "PR_ORPHAN", modality="Protein", biosimilar="Yes", progeny="PR_DUP"
    )
    duplicate = therapeutic_metadata("PR_DUP", biosimilar="No")
    base = {
        "Trial External Source": "Clinicaltrials.gov",
        "External Source Identifier": "NCT00611208",
        "Trial Arm Timepoint Description": "Week 24",
        "Immunogenicity Assessment Reported Up To (Days)": "168",
    }
    return select_timepoints(
        [
            # CT0002: the real selected representative is the high-rate week 12
            # row; the week 24 row, a duplicate row and a missing-count row stay.
            validated_row(
                1,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                x=20,
                start_date="2019-06-14",
                therapeutic=reference,
                clinical_extra={
                    **base,
                    "Trial Arm Description": "Weekly arm",
                    "Disease Indication Description": "Rheumatoid arthritis",
                    "Patient Population": "Adults with active disease",
                    "Dosing Description": "40 mg every other week",
                    "ADA detection assay used": "ELISA, validated",
                    "ADA assay sensitivity or calculation": "Sensitivity ref one",
                },
            ),
            validated_row(
                2,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                x=80,
                therapeutic=reference,
                clinical_extra={
                    **base,
                    "Trial Arm Timepoint Description": "Week 12",
                    "Immunogenicity Assessment Reported Up To (Days)": "84",
                    "Trial Arm Description": "Weekly arm",
                    "Trial External Source": "EU Clinical Trials Register",
                    "External Source Identifier": "2004-001236-23",
                    "ADA assay sensitivity or calculation": "Sensitivity ref two",
                },
            ),
            # Same IDC row identifier as ref 1: duplicate source rows stay listed.
            validated_row(
                3,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                x=20,
                therapeutic=reference,
                clinical_extra={
                    **base,
                    "IDC Row identifier": "CT0002_A1_001",
                    "Trial External Source": "Journal Article",
                    "External Source Identifier": "10.1002/example(A)+B",
                },
            ),
            validated_row(
                4,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                n=None,
                x=None,
                therapeutic=reference,
                clinical_extra={
                    **base,
                    "Trial Arm Timepoint Description": "Week 48",
                    "Trial External Source": "FDA Label",
                    "External Source Identifier": "Label text, not a URL",
                },
            ),
            # CT0001: n=10 is not small; n=9 is small; the blank indication stays missing.
            validated_row(
                5,
                "Adalimumab",
                "PR_BIO",
                "humira",
                trial_id="CT0001",
                arm="A1",
                x=0,
                n=10,
                start_date="2019-01-01",
                indication="Inflammation",
                therapeutic=biosimilar,
                clinical_extra={**base, "External Source Identifier": "NCT00000002"},
            ),
            validated_row(
                6,
                "Adalimumab",
                "PR_BIO",
                "humira",
                trial_id="CT0001",
                arm="A2",
                x=1,
                n=9,
                start_date="2019-01-01",
                indication="",
                therapeutic=biosimilar,
                clinical_extra={**base, "External Source Identifier": "NCT00000003"},
            ),
            # Two naive spellings and an unrelated exposure partition.
            validated_row(
                7,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A8",
                x=2,
                n=50,
                exposure="Therapeutic Naive",
                therapeutic=reference,
                clinical_extra={**base, "External Source Identifier": "NCT00000004"},
            ),
            validated_row(
                8,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A3",
                x=0,
                n=40,
                start_date="2019-01-01",
                exposure="Therapeutic Naïve",
                therapeutic=reference,
                clinical_extra={**base, "External Source Identifier": "NCT00000005"},
            ),
            validated_row(
                9,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A9",
                x=3,
                n=30,
                exposure="Unknown",
                therapeutic=reference,
                clinical_extra=base,
            ),
            # Unknown trial year sorts last; unsupported source stays literal text.
            validated_row(
                10,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0003",
                arm="A1",
                x=0,
                n=5,
                start_date="",
                indication="Cancer and neoplasms",
                therapeutic=reference,
                clinical_extra={**base, "External Source Identifier": "NCT00000006"},
            ),
            validated_row(
                11,
                "Adalimumab",
                "PR_ORPHAN",
                "Humira biosimilar",
                trial_id="CT0002",
                arm="A4",
                x=1,
                n=20,
                therapeutic=orphan,
                clinical_extra={**base, "External Source Identifier": "NCT00000007"},
            ),
            validated_row(
                12,
                "Adalimumab",
                "PR_DUP",
                "Duplicate brand",
                trial_id="CT0002",
                arm="A5",
                x=1,
                n=20,
                therapeutic=duplicate,
                clinical_extra={**base, "External Source Identifier": "NCT00000008"},
            ),
            # Same product ID under another INN makes the relation target ambiguous.
            validated_row(
                13,
                "Beta",
                "PR_DUP",
                "Beta duplicate",
                trial_id="CT0900",
                arm="A1",
                therapeutic=duplicate,
            ),
        ]
    )


def evidence_entry(snapshot: Snapshot):
    entry = build_identity_index(snapshot).resolve_slug("adalimumab")
    assert entry is not None
    return entry


def evidence_projection(snapshot: Snapshot, pairs: list[tuple[str, str]] | None = None):
    entry = evidence_entry(snapshot)
    filters = parse_detail_query(pairs or [], entry, snapshot)
    return entry, filters, build_therapeutic_projection(entry, snapshot, filters)


def observation_for(snapshot: Snapshot, ref: int) -> dict[str, object]:
    return observation_panel(next(row for row in snapshot.rows if row.source_index == ref))


def test_observation_keeps_zero_missing_small_and_the_nab_denominator_separate() -> None:
    """Zero is not missing, n=9 is not n=10, and NAb never borrows the ADA denominator."""
    zero = observation_panel(
        make_row(
            1,
            "Adalimumab",
            "PR_REF",
            "HUMIRA",
            n=9,
            x=0,
            clinical_extra={
                "Number of patients analyzed for nADA": "50",
                "Number of patients with nADAs": "0",
                "Frequency nADA+ patients reported": "0",
                "nADAs detected": "No",
                "Frequency of patients with hypersensitivity or injection site reactions": "0",
            },
            derived_extra={"nab_reporting": "zero_positive"},
        )
    )
    ten = make_row(2, "Adalimumab", "PR_REF", "HUMIRA", n=10, x=0)
    missing = make_row(3, "Adalimumab", "PR_REF", "HUMIRA", n=None, x=None)

    assert zero["x"] == 0 and zero["n"] == 9
    assert zero["small"] is True
    assert zero["rate_pct"] == 0
    assert zero["nab"]["n"] == 50 and zero["nab"]["x"] == 0
    assert zero["nab"]["state"] == "zero_positive"
    assert zero["hypersensitivity"]["source_pct"] == 0
    assert zero["nab_titer"]["state"] == "not_reported"

    assert observation_panel(ten)["small"] is False
    unavailable = observation_panel(missing)
    assert unavailable["x"] is None and unavailable["n"] is None
    assert unavailable["rate_pct"] is None and unavailable["small"] is None
    assert unavailable["wilson_lo_pct"] is None and unavailable["wilson_hi_pct"] is None


@pytest.mark.parametrize(
    ("source_type", "identifier", "expected"),
    [
        ("Clinicaltrials.gov", "NCT00611208", "https://clinicaltrials.gov/study/NCT00611208"),
        (
            "EU Clinical Trials Register",
            "2004-001236-23",
            "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23",
        ),
        (
            "Journal Article",
            "10.1002/example(A)+B",
            "https://doi.org/10.1002/example%28A%29%2BB",
        ),
        ("Clinicaltrials.gov", "nct00611208", None),
        ("Clinicaltrials.gov", " NCT00611208", None),
        ("Clinicaltrials.gov", "NCT61208", None),
        ("EU Clinical Trials Register", "200400123623", None),
        ("Journal Article", "10.1002/", None),
        ("Clinicaltrials.gov", "javascript:alert(1)", None),
        ("Clinicaltrials.gov", "data:text/html,hi", None),
        ("Clinicaltrials.gov", "//clinicaltrials.gov/study/NCT00611208", None),
        ("Clinicaltrials.gov", "https://clinicaltrials.gov/study/NCT00611208", None),
        ("FDA Label", "NCT00611208", None),
        ("Clinicaltrials.gov", "", None),
        ("", "NCT00611208", None),
    ],
)
def test_observation_source_links_use_only_the_fixed_destinations(
    source_type: str, identifier: str, expected: str | None
) -> None:
    row = make_row(
        1,
        "Adalimumab",
        "PR_REF",
        "HUMIRA",
        clinical_extra={
            "Trial External Source": source_type,
            "External Source Identifier": identifier,
        },
    )
    source = observation_panel(row)["source"]
    assert source["href"] == expected
    if identifier.strip():
        assert source["identifier"] == (identifier if identifier.strip() else None)
    if expected is None and identifier.strip():
        assert source["identifier"] == identifier


def test_e2_keeps_the_selected_representative_and_every_original_timepoint() -> None:
    snapshot = make_snapshot(evidence_rows())
    _, _, projection = evidence_projection(snapshot)
    trials = projection["panels"]["e2"]["trials"]

    assert [trial["trial_id"] for trial in trials] == ["CT0001", "CT0002", "CT0003"]
    assert [trial["year"] for trial in trials] == ["2019", "2020", "~missing"]
    cohorts = [(c["selected"], c["timepoints"]) for trial in trials for c in trial["cohorts"]]
    assert cohorts[0] == (5, [5])
    assert (2, [1, 2, 3, 4]) in cohorts
    assert cohorts[-1] == (10, [10])

    observations = projection["observations"]
    assert observations[1]["x"] == 20 and observations[2]["x"] == 80
    assert observations[1]["timepoint_text"] == "Week 24"
    assert observations[2]["timepoint_text"] == "Week 12"
    assert observations[1]["horizon_days"] == 168
    assert observations[3]["horizon_days"] == 168
    assert observations[4]["timepoint_text"] == "Week 48"


def test_e3_separates_both_naive_spellings_and_never_counts_other_exposure() -> None:
    snapshot = make_snapshot(evidence_rows())
    _, _, default = evidence_projection(snapshot)
    assert default["panels"]["e3"]["baseline_enabled"] is False
    assert default["panels"]["e3"]["exposed"]["cohorts"] == 6
    assert default["panels"]["e3"]["naive"] == {"cohorts": 0, "observations": []}
    assert default["panels"]["kpi"]["naive_cohorts"] is None
    exposed_refs = default["panels"]["e3"]["exposed"]["observations"]
    assert exposed_refs == [5, 6, 2, 11, 12, 10]
    assert 9 not in exposed_refs

    _, _, baseline = evidence_projection(snapshot, [("baseline", "1")])
    assert baseline["panels"]["e3"]["naive"]["cohorts"] == 2
    assert baseline["panels"]["e3"]["naive"]["observations"] == [8, 7]
    assert baseline["panels"]["e3"]["pre_existing_observed"] is True
    assert baseline["panels"]["kpi"]["naive_cohorts"] == 2
    assert 9 not in [
        ref
        for trial in baseline["panels"]["e2"]["trials"]
        for c in trial["cohorts"]
        for ref in c["timepoints"]
    ]


def test_e5_eligibility_uses_unfiltered_categories_and_keeps_missing_separate() -> None:
    snapshot = make_snapshot(evidence_rows())
    _, _, projection = evidence_projection(snapshot)
    e5 = projection["panels"]["e5"]
    assert e5 is not None
    assert [category["key"] for category in e5["categories"]] == [
        "Cancer and neoplasms",
        "Inflammation",
        "~missing",
    ]

    _, _, filtered = evidence_projection(snapshot, [("indication", "Cancer and neoplasms")])
    assert filtered["panels"]["e5"] is not None
    assert [c["key"] for c in filtered["panels"]["e5"]["categories"]] == ["Cancer and neoplasms"]

    mono = make_snapshot(
        [
            make_row(1, "Mono", "PR_1", "Brand", indication="Cancer and neoplasms"),
            make_row(2, "Mono", "PR_1", "Brand", x=1, indication=""),
        ]
    )
    entry = build_identity_index(mono).resolve_slug("mono")
    assert entry is not None
    filters = parse_detail_query([], entry, mono)
    assert build_therapeutic_projection(entry, mono, filters)["panels"]["e5"] is None


def test_e7_uses_nab_fields_titers_hypersensitivity_and_all_impact_states() -> None:
    base = {
        "Trial External Source": "Clinicaltrials.gov",
        "External Source Identifier": "NCT00611208",
        "Trial Arm Timepoint Description": "Week 24",
        "Immunogenicity Assessment Reported Up To (Days)": "168",
    }
    rows = [
        make_row(
            1,
            "Adalimumab",
            "PR_REF",
            "HUMIRA",
            trial_id="CT0002",
            arm="A1",
            therapeutic=therapeutic_metadata("PR_REF", biosimilar="No"),
            clinical_extra={
                **base,
                "Number of patients analyzed for ADA": "100",
                "Number of ADA+ patients": "50",
                "Number of patients analyzed for nADA": "50",
                "Number of patients with nADAs": "1",
                "Frequency nADA+ patients reported": "2.0",
                "Average ADA titers": "<0.5",
                "Number of patients analyzed for ADA titers": "30",
                "ADA interpreted to impact PK": "Yes",
            },
            derived_extra={"nab_reporting": "reported", "pk_impact": "documented"},
        ),
        make_row(
            2,
            "Adalimumab",
            "PR_REF",
            "HUMIRA",
            trial_id="CT0002",
            arm="A2",
            x=1,
            n=20,
            therapeutic=therapeutic_metadata("PR_REF", biosimilar="No"),
            clinical_extra={
                **base,
                "nADAs detected": "Not tested",
                "ADA interpreted to impact PK": "No",
                "ADA interpreted to impact Efficacy": "Yes",
            },
            derived_extra={
                "nab_reporting": "not_tested",
                "pk_impact": "investigated_without_effect",
                "efficacy_impact": "documented",
            },
        ),
        make_row(
            3,
            "Adalimumab",
            "PR_REF",
            "HUMIRA",
            trial_id="CT0002",
            arm="A3",
            x=0,
            n=15,
            therapeutic=therapeutic_metadata("PR_REF", biosimilar="No"),
            clinical_extra={
                **base,
                "Number of patients analyzed for nADA": "40",
                "Number of patients with nADAs": "0",
                "Frequency of patients with hypersensitivity or injection site reactions": "0",
                "ADA interpreted to impact PK": "Unclear",
            },
            derived_extra={
                "nab_reporting": "zero_positive",
                "pk_impact": "inconclusive",
            },
        ),
        make_row(
            4,
            "Adalimumab",
            "PR_REF",
            "HUMIRA",
            trial_id="CT0002",
            arm="A4",
            x=1,
            n=10,
            therapeutic=therapeutic_metadata("PR_REF", biosimilar="No"),
            clinical_extra={**base, "Average nADA's titers": "1:100"},
        ),
    ]
    snapshot = make_snapshot(rows)
    _, _, projection = evidence_projection(snapshot)
    observations = projection["observations"]

    assert observations[1]["nab"] == {
        "state": "reported",
        "x": 1,
        "n": 50,
        "source_pct": 2,
        "detection_text": None,
    }
    assert observations[1]["ada_titer"]["state"] == "reported"
    assert observations[1]["ada_titer"]["n"] == 30
    assert observations[1]["ada_titer"]["average_text"] == "<0.5"
    assert observations[1]["pk_impact"] == {"state": "documented", "source_text": "Yes"}
    assert observations[2]["nab"]["state"] == "not_tested"
    assert observations[2]["pk_impact"]["state"] == "investigated_without_effect"
    assert observations[3]["nab"]["state"] == "zero_positive"
    assert observations[3]["nab"]["x"] == 0 and observations[3]["nab"]["n"] == 40
    assert observations[3]["hypersensitivity"]["source_pct"] == 0
    assert observations[3]["hypersensitivity"]["state"] == "reported"
    assert observations[3]["pk_impact"]["state"] == "inconclusive"
    assert observations[4]["nab"]["state"] == "not_reported"
    assert observations[4]["nab_titer"]["average_text"] == "1:100"
    assert observations[4]["nab_titer"]["state"] == "not_reported"

    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
    assert "Documented" in html
    assert "Investigated without effect" in html
    assert "Inconclusive" in html
    assert "Not tested" in html
    assert "Reported (zero positives)" in html
    assert 'data-nab-n="50"' in html
    assert 'data-nab-n="100"' not in html
    assert 'data-hypersensitivity-pct="0"' in html
    for ref in (1, 2, 3, 4):
        assert f'data-evidence-ref="{ref}"' in html


def test_e1_preserves_labels_relations_case_variants_and_never_guesses_urls() -> None:
    snapshot = make_snapshot(evidence_rows())
    _, _, projection = evidence_projection(snapshot)
    e1 = projection["panels"]["e1"]
    products = {product["product_id"]: product for product in e1["products"]}

    assert products["PR_REF"]["trade_names"] == ["HUMIRA"]
    assert products["PR_REF"]["modality"] == "Protein"
    assert products["PR_BIO"]["modality"] == "protein"
    assert products["PR_REF"]["species"] == "Human"
    assert products["PR_REF"]["related"] == [
        {
            "product_id": "PR_BIO",
            "role": "biosimilar",
            "href": "/therapeutics/adalimumab?product=PR_BIO",
        }
    ]
    assert products["PR_BIO"]["related"] == [
        {
            "product_id": "PR_REF",
            "role": "originator",
            "href": "/therapeutics/adalimumab?product=PR_REF",
        }
    ]
    assert products["PR_ORPHAN"]["related"] == [
        {"product_id": "PR_DUP", "role": "originator", "href": None}
    ]
    variants = {variant["field"]: variant["values"] for variant in e1["case_variants"]}
    assert variants["trade_names"] == ["HUMIRA", "humira"]
    assert variants["modality"] == ["Protein", "protein"]

    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
    assert 'class="e1-relation-link" href="/therapeutics/adalimumab?product=PR_REF"' in html
    assert 'data-related-product="PR_DUP"' in html
    assert 'href="PR_DUP"' not in html
    assert 'id="e1-case-variants"' in html
    assert "Protein / protein" in html or "Protein / protein" in html.replace(" &middot; ", " / ")


def test_native_panels_render_selection_timepoints_horizon_sources_and_kpi() -> None:
    snapshot = make_snapshot(evidence_rows())
    with served(snapshot) as controlled:
        response = controlled.get("/therapeutics/adalimumab")
    assert response.status_code == 200
    html = response.text

    assert 'id="therapeutic-kpi"' in html
    assert 'id="kpi-trials" data-value="3"' in html
    assert 'id="kpi-exposed-cohorts" data-value="6"' in html
    assert 'id="kpi-patients-analyzed" data-value="164"' in html
    assert 'id="kpi-naive-cohorts"' not in html
    assert 'id="panel-e2"' in html and 'id="panel-e3"' in html
    assert 'id="panel-e5"' in html and 'id="panel-e7"' in html
    assert 'data-tier="descriptive across products"' in html

    selected = re.search(r'<tr class="cohort-row" data-ref="2"[^>]*>', html)
    assert selected is not None
    assert 'data-x="80"' in selected.group(0)
    assert 'data-n="100"' in selected.group(0)
    assert 'data-small="false"' in selected.group(0)
    assert 'data-indication="Cancer and neoplasms"' in selected.group(0)

    small = re.search(r'<tr class="cohort-row" data-ref="6"[^>]*>', html)
    assert small is not None
    assert 'data-x="1"' in small.group(0) and 'data-n="9"' in small.group(0)
    assert 'data-small="true"' in small.group(0)
    assert "Small cohort (n &lt; 10)" in html

    details = re.search(r'id="e2-timepoints-2".*?</details>', html, re.S)
    assert details is not None
    block = details.group(0)
    assert [int(ref) for ref in re.findall(r'class="timepoint-row" data-ref="(\d+)"', block)] == [
        1,
        2,
        3,
        4,
    ]
    assert [selected for selected in re.findall(r'data-selected="(true|false)"', block)] == [
        "false",
        "true",
        "false",
        "false",
    ]
    assert block.count("Week 24") >= 2
    assert "Week 12" in block
    assert 'data-horizon-days="168"' in block
    assert 'data-x="20"' in block
    zero_row = re.search(r'class="cohort-row" data-ref="5"[^>]*', html)
    assert zero_row is not None
    assert 'data-x="0"' in zero_row.group(0) and 'data-n="10"' in zero_row.group(0)
    assert "0 / 10" in html
    missing_row = re.search(r'class="timepoint-row" data-ref="4"[^>]*', block)
    assert missing_row is not None
    assert 'data-x=""' in missing_row.group(0) and 'data-n=""' in missing_row.group(0)
    assert "unavailable" in block

    source_link = re.search(
        r'<a class="cohort-source-link" href="([^"]+)"[^>]*>NCT00611208.*?</a>', html, re.S
    )
    assert source_link is not None
    assert source_link.group(1) == "https://clinicaltrials.gov/study/NCT00611208"
    assert 'target="_blank"' in source_link.group(0)
    assert 'rel="noopener noreferrer"' in source_link.group(0)
    assert 'class="new-tab-icon" aria-hidden="true"' in source_link.group(0)
    assert "opens in a new tab" in source_link.group(0)
    assert "Label text, not a URL" in html
    assert 'href="Label text, not a URL"' not in html

    assert "No cohorts match these filters." not in html
    assert "rank" not in html.casefold()


def test_e2_orders_a_disagreeing_trial_by_its_earliest_known_year() -> None:
    """A trial group uses its earliest selected year, not the first row's year."""
    rows = [
        make_row(1, "Adalimumab", "PR_REF", "HUMIRA", trial_id="CT0002", start_date="2021-01-01"),
        make_row(
            2,
            "Adalimumab",
            "PR_REF",
            "HUMIRA",
            trial_id="CT0002",
            arm="A2",
            start_date="2018-01-01",
        ),
        make_row(3, "Adalimumab", "PR_REF", "HUMIRA", trial_id="CT0003", start_date="2019-01-01"),
    ]
    _, _, projection = evidence_projection(make_snapshot(rows))
    trials = projection["panels"]["e2"]["trials"]
    assert [trial["trial_id"] for trial in trials] == ["CT0002", "CT0003"]
    assert trials[0]["year"] == "2018"


def test_e1_product_metadata_is_null_when_any_row_has_no_unambiguous_join() -> None:
    """One unjoined source row makes the whole product's attributes unavailable."""
    metadata = therapeutic_metadata("PR_REF", biosimilar="No")
    rows = [
        make_row(
            1,
            "Adalimumab",
            "PR_REF",
            "HUMIRA",
            therapeutic=metadata,
            derived_extra={"therapeutic_join_issue": None},
        ),
        make_row(
            2,
            "Adalimumab",
            "PR_BIO",
            "humira",
            trial_id="CT0002",
            therapeutic=metadata,
            derived_extra={"therapeutic_join_issue": "unmatched"},
        ),
    ]
    _, _, projection = evidence_projection(make_snapshot(rows))
    products = {item["product_id"]: item for item in projection["panels"]["e1"]["products"]}
    assert products["PR_REF"]["modality"] == "Protein"
    assert products["PR_BIO"]["modality"] is None
    assert products["PR_BIO"]["related"] == []


# ---------------------------------------------------------------------------
# Review round 1: tiers, R2/R4 content, context, NAb, relations, case variants
# ---------------------------------------------------------------------------


def test_tier_counts_only_distinct_visible_products() -> None:
    """One visible product is within-product even without a product filter."""
    snapshot = make_snapshot(evidence_rows())
    _, _, both = evidence_projection(snapshot)
    assert both["tier"] == "descriptive across products"
    assert both["descriptive_caveat"] is True

    _, _, filtered = evidence_projection(snapshot, [("product", "PR_BIO")])
    assert filtered["tier"] == "within-product"
    assert filtered["descriptive_caveat"] is False

    single = make_snapshot(
        [
            validated_row(1, "Mono", "PR_1", "Brand", trial_id="CT0001", arm="A1"),
            validated_row(2, "Mono", "PR_1", "Brand", trial_id="CT0001", arm="A2", x=1),
        ]
    )
    entry = build_identity_index(single).resolve_slug("mono")
    assert entry is not None
    filters = parse_detail_query([], entry, single)
    projection = build_therapeutic_projection(entry, single, filters)
    assert projection["tier"] == "within-product"
    assert projection["descriptive_caveat"] is False


def test_native_kpi_and_panels_carry_scope_tier_product_and_fda_caveats() -> None:
    """R10-R12 scope, the not-unique-patients caveat and product labels render."""
    snapshot = make_snapshot(evidence_rows())
    with served(snapshot) as controlled:
        multi = controlled.get("/therapeutics/adalimumab").text
    assert 'id="kpi-patients-caveat"' in multi
    assert "not a count of unique patients" in multi
    assert 'id="kpi-scope"' in multi
    assert "never contributes to these figures" in multi
    assert multi.lower().count("differences in assay methods preclude meaningful comparisons") >= 3
    assert "FDA draft labeling guidance" in multi
    assert 'id="e2-caveat"' in multi and 'id="e3-caveat"' in multi and 'id="e5-caveat"' in multi
    e2 = re.search(r'id="panel-e2".*?</section>\s*<section id="panel-e3"', multi, re.S)
    assert e2 is not None
    assert '<span class="product-id">PR_REF</span>' in e2.group(0)
    assert '<span class="product-id">PR_BIO</span>' in e2.group(0)
    e3 = re.search(r'id="e3-exposed-marks".*?</table>', multi, re.S)
    assert e3 is not None
    assert '<span class="product-id">PR_REF</span>' in e3.group(0)
    assert '<span class="product-id">PR_BIO</span>' in e3.group(0)
    e5 = re.search(r'id="e5-categories".*?</table>', multi, re.S)
    assert e5 is not None
    assert '<span class="product-id">PR_REF</span>' in e5.group(0)
    assert '<span class="product-id">PR_BIO</span>' in e5.group(0)

    with served(snapshot) as controlled:
        single = controlled.get(
            "/therapeutics/adalimumab?product=PR_BIO", follow_redirects=True
        ).text
    assert 'id="e2-tier" data-tier="within-product"' in single
    assert "differences in assay methods preclude meaningful comparisons" not in single.lower()
    assert "not a count of unique patients" in single


def test_e2_shows_the_real_selected_timepoint_horizon_and_original_context() -> None:
    """The representative shows its own R2 timepoint and the horizon stays distinct."""
    snapshot = make_snapshot(evidence_rows())
    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
    selected = re.search(r'<tr class="cohort-row" data-ref="2"[^>]*>.*?</tr>', html, re.S)
    assert selected is not None
    row = selected.group(0)
    assert 'class="selection-rule">IDC maximum' in row
    assert "Week 12" in row
    assert "(reported up to 84 days)" in row
    assert "PR_REF" in row and "HUMIRA" in row

    block = re.search(r'id="e2-timepoints-2".*?</details>', html, re.S)
    assert block is not None
    text = block.group(0)
    assert "Week 24" in text and "Week 12" in text and "Week 48" in text
    assert "Weekly arm" in text
    assert "Rheumatoid arthritis" in text
    assert "Adults with active disease" in text
    assert "40 mg every other week" in text
    assert "ELISA, validated" in text
    assert "Sensitivity ref one" in text
    assert "Sensitivity ref two" in text
    assert "2019-06-14" in text
    assert "2020-01-01" in text
    assert 'data-horizon-days="168"' in text
    assert 'data-horizon-days="84"' in text
    assert "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23" in text


def test_e3_exposes_two_decimal_distributions_context_and_sources_per_partition() -> None:
    """E3 members are full cohort marks, not row indices, and never pooled."""
    snapshot = make_snapshot(evidence_rows())
    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab?baseline=1", follow_redirects=True).text
    exposed = re.search(r'id="e3-exposed-marks".*?</table>', html, re.S)
    naive = re.search(r'id="e3-naive-marks".*?</table>', html, re.S)
    assert exposed is not None and naive is not None
    exposed_text = exposed.group(0)
    assert [int(ref) for ref in re.findall(r'class="e3-row" data-ref="(\d+)"', exposed_text)] == [
        5,
        6,
        2,
        11,
        12,
        10,
    ]
    assert "11.11%" in exposed_text
    assert re.search(r"\d+\.\d{2}%&#8211;\d+\.\d{2}%", exposed_text)
    assert "Intravenous" in exposed_text
    assert "Cancer and neoplasms" in exposed_text
    assert (
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23"
        in exposed_text
    )
    assert "CT0001/A3" not in exposed_text

    naive_text = naive.group(0)
    assert [int(ref) for ref in re.findall(r'class="e3-row" data-ref="(\d+)"', naive_text)] == [
        8,
        7,
    ]
    assert "0.00%" in naive_text
    assert "4.00%" in naive_text
    assert "Therapeutic Naive" not in naive_text


def test_e5_renders_individual_cohort_marks_instead_of_source_indexes() -> None:
    """Each E5 member is an interpretable cohort with rate, interval, context and source."""
    snapshot = make_snapshot(evidence_rows())
    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
    block = re.search(r'id="e5-categories".*?</table>', html, re.S)
    assert block is not None
    text = block.group(0)
    assert "observation-ref" not in text
    assert text.count('class="e5-row"') == 6
    cancer = re.search(r'data-category-key="Cancer and neoplasms".*?</tbody>', text, re.S)
    assert cancer is not None
    assert [int(ref) for ref in re.findall(r'data-ref="(\d+)"', cancer.group(0))] == [2, 11, 12, 10]
    assert "80.00%" in cancer.group(0)
    assert re.search(r"\d+\.\d{2}%&#8211;\d+\.\d{2}%", cancer.group(0))
    assert "CT0002" in cancer.group(0)
    assert (
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23"
        in cancer.group(0)
    )
    assert "PR_REF" in cancer.group(0)


def test_observation_parses_nab_counts_independently_of_every_other_denominator() -> None:
    """NAb n and x are their own ASCII fields; missing stays null and zero stays zero."""

    def nab(nab_n: str, nab_x: str, state: str = "reported"):
        row = make_row(
            1,
            "Adalimumab",
            "PR_REF",
            "HUMIRA",
            n=100,
            x=5,
            clinical_extra={
                "Number of patients analyzed for nADA": nab_n,
                "Number of patients with nADAs": nab_x,
                "Number of patients analyzed for ADA titers": "40",
            },
            derived_extra={"nab_reporting": state},
        )
        return observation_panel(row)["nab"]

    missing_denominator = nab("", "3")
    assert missing_denominator["n"] is None and missing_denominator["x"] == 3
    zero = nab("0", "0", "zero_positive")
    assert zero["n"] == 0 and zero["x"] == 0
    mismatched = nab("2", "3")
    assert mismatched["n"] == 2 and mismatched["x"] == 3
    assert mismatched["n"] != 100 and mismatched["n"] != 40
    non_ascii = nab("５０", "3")
    assert non_ascii["n"] is None and non_ascii["x"] == 3
    missing_x = nab("50", "")
    assert missing_x["n"] == 50 and missing_x["x"] is None


def test_e7_source_detail_discloses_values_references_and_original_context() -> None:
    """E7 source-row grain carries counts, wording, source reference and context."""
    row = make_row(
        1,
        "Adalimumab",
        "PR_REF",
        "HUMIRA",
        trial_id="CT0002",
        arm="A1",
        therapeutic=therapeutic_metadata("PR_REF", biosimilar="No"),
        clinical_extra={
            "Trial Arm Timepoint Description": "Week 24",
            "Immunogenicity Assessment Reported Up To (Days)": "168",
            "Trial External Source": "Clinicaltrials.gov",
            "External Source Identifier": "NCT00611208",
            "Number of patients analyzed for nADA": "50",
            "Number of patients with nADAs": "1",
            "Frequency nADA+ patients reported": "2.0",
            "nADAs detected": "Trough levels were lower",
            "Number of patients analyzed for ADA titers": "30",
            "Average ADA titers": "1:40",
            "Frequency of patients with hypersensitivity or injection site reactions": "4.5",
            "ADA interpreted to impact PK": "Yes",
            "ADA interpreted to impact Efficacy": "No",
            "Trial Arm Description": "Weekly arm",
            "Patient Population": "Adults with moderate disease",
            "Dosing Description": "80 mg every week",
            "ADA detection assay used": "Assay X",
        },
        derived_extra={
            "nab_reporting": "reported",
            "pk_impact": "documented",
            "efficacy_impact": "investigated_without_effect",
        },
    )
    hypersensitivity_field = (
        "Frequency of patients with hypersensitivity or injection site reactions"
    )
    snapshot = make_snapshot(
        [
            row,
            make_row(
                2,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                therapeutic=therapeutic_metadata("PR_REF", biosimilar="No"),
                clinical_extra={
                    "Trial Arm Timepoint Description": "Week 48",
                    "Immunogenicity Assessment Reported Up To (Days)": "336",
                    "Trial External Source": "Clinicaltrials.gov",
                    "External Source Identifier": "NCT00000009",
                    "Number of patients analyzed for nADA": "40",
                    "Number of patients with nADAs": "2",
                    "Frequency nADA+ patients reported": "5.0",
                    "nADAs detected": "Second detection",
                    "Number of patients analyzed for ADA titers": "20",
                    "Average ADA titers": "1:80",
                    **{hypersensitivity_field: "0.0"},
                    "ADA interpreted to impact PK": "No",
                    "ADA interpreted to impact Efficacy": "Yes",
                    "Trial Arm Description": "Second arm detail",
                },
                derived_extra={
                    "nab_reporting": "reported",
                    "pk_impact": "investigated_without_effect",
                    "efficacy_impact": "documented",
                },
            ),
        ]
    )
    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
    assert "Trough levels were lower" in html
    assert "source 2.00%" in html
    assert "n=30" in html
    assert "1:40" in html
    assert "4.50%" in html
    assert "Adults with moderate disease" in html
    assert "80 mg every week" in html
    assert "Assay X" in html
    assert "https://clinicaltrials.gov/study/NCT00611208" in html
    assert "Second detection" in html
    assert "source 5.00%" in html
    assert "n=20" in html
    assert "1:80" in html
    assert "Second arm detail" in html
    assert "https://clinicaltrials.gov/study/NCT00000009" in html
    detail = re.search(r'id="e7-source-1".*?</details>', html, re.S)
    assert detail is not None
    assert len(re.findall(r'data-evidence-ref="\d+"', detail.group(0))) == 2
    assert "reported up to 168 days" in detail.group(0)
    assert "reported up to 336 days" in detail.group(0)
    assert "Trough levels were lower" in detail.group(0)
    assert "Second detection" in detail.group(0)


def test_e1_relates_parent_siblings_and_children_across_inns() -> None:
    """Cross-INN originator/sibling/child IDs survive with exact product links."""
    parent = therapeutic_metadata("PR_P", biosimilar="No")
    child = therapeutic_metadata("PR_C", biosimilar="Yes", progeny="PR_P")
    sibling = therapeutic_metadata("PR_S", biosimilar="Yes", progeny="PR_P")
    snapshot = make_snapshot(
        [
            validated_row(1, "Alpha", "PR_P", "Parent brand", therapeutic=parent),
            validated_row(2, "Beta", "PR_C", "Child brand", therapeutic=child),
            validated_row(3, "Gamma", "PR_S", "Sibling brand", therapeutic=sibling),
        ]
    )
    index = build_identity_index(snapshot)
    alpha = index.resolve_slug("alpha")
    beta = index.resolve_slug("beta")
    assert alpha is not None and beta is not None

    alpha_projection = build_therapeutic_projection(
        alpha, snapshot, parse_detail_query([], alpha, snapshot)
    )
    products = {item["product_id"]: item for item in alpha_projection["panels"]["e1"]["products"]}
    assert products["PR_P"]["related"] == [
        {"product_id": "PR_C", "role": "biosimilar", "href": "/therapeutics/beta?product=PR_C"},
        {"product_id": "PR_S", "role": "biosimilar", "href": "/therapeutics/gamma?product=PR_S"},
    ]

    beta_projection = build_therapeutic_projection(
        beta, snapshot, parse_detail_query([], beta, snapshot)
    )
    beta_products = {
        item["product_id"]: item for item in beta_projection["panels"]["e1"]["products"]
    }
    assert beta_products["PR_C"]["related"] == [
        {"product_id": "PR_P", "role": "originator", "href": "/therapeutics/alpha?product=PR_P"},
        {"product_id": "PR_S", "role": "biosimilar", "href": "/therapeutics/gamma?product=PR_S"},
    ]

    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/alpha").text
    assert 'href="/therapeutics/beta?product=PR_C"' in html


def test_case_variants_keep_unrelated_case_families_in_separate_groups() -> None:
    """Two different trade names, each in two cases, stay two variant groups."""
    snapshot = make_snapshot(
        [
            validated_row(
                1,
                "Mono",
                "PR_1",
                "HUMIRA",
                therapeutic=therapeutic_metadata("PR_1", modality="Protein"),
            ),
            validated_row(
                2,
                "Mono",
                "PR_2",
                "humira",
                therapeutic=therapeutic_metadata("PR_2", modality="protein"),
            ),
            validated_row(
                3,
                "Mono",
                "PR_3",
                "Hyrimoz",
                therapeutic=therapeutic_metadata("PR_3", modality="Other"),
            ),
            validated_row(
                4,
                "Mono",
                "PR_4",
                "hyrimoz",
                therapeutic=therapeutic_metadata("PR_4", modality="other"),
            ),
        ]
    )
    entry = build_identity_index(snapshot).resolve_slug("mono")
    assert entry is not None
    projection = build_therapeutic_projection(
        entry, snapshot, parse_detail_query([], entry, snapshot)
    )
    variants = projection["panels"]["e1"]["case_variants"]
    assert variants == [
        {"field": "trade_names", "values": ["HUMIRA", "humira"]},
        {"field": "trade_names", "values": ["Hyrimoz", "hyrimoz"]},
        {"field": "modality", "values": ["Other", "other"]},
        {"field": "modality", "values": ["Protein", "protein"]},
    ]
    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/mono").text
    assert "HUMIRA / humira" in html
    assert "Hyrimoz / hyrimoz" in html


def test_evidence_fixture_uses_a_real_selection_and_keeps_duplicate_rows() -> None:
    """The controlled fixture is selected by 002 and preserves duplicate source rows."""
    rows = evidence_rows()
    selected = [row.source_index for row in rows if row.derived["selected_timepoint"]]
    assert selected == [2, 5, 6, 7, 8, 10, 11, 12, 13]
    assert 9 not in selected
    group = [
        row
        for row in rows
        if row.clinical["Trial ID"] == "CT0002"
        and row.clinical["IDC Row identifier"].startswith("CT0002_A1")
    ]
    assert [row.source_index for row in group] == [1, 2, 3, 4]
    assert group[0].clinical["IDC Row identifier"] == group[2].clinical["IDC Row identifier"]
    winner = next(row for row in group if row.derived["selected_timepoint"])
    assert winner.source_index == 2
    assert str(winner.derived["ada_rate_percent"]) == "80"
    assert str(group[0].derived["ada_rate_percent"]) == "20"
    projection = evidence_projection(make_snapshot(rows))[2]
    cohort = projection["panels"]["e2"]["trials"][1]["cohorts"][0]
    assert cohort["selected"] == 2
    assert cohort["timepoints"] == [1, 2, 3, 4]


# ---------------------------------------------------------------------------
# Review round 2: source-row evidence, accessible names and distribution context
# ---------------------------------------------------------------------------


def test_e7_renders_each_present_nab_count_without_a_reporting_state_guard() -> None:
    """Independently parsed NAb fields survive a `not_reported` paired state.

    The three selected cohorts carry a missing denominator, a missing numerator
    and explicit zeros. One nonselected original row keeps its own denominator.
    Every present field must be visible at both grains; the reporting label must
    not swallow it, and no ratio is invented from a missing or discordant pair.
    """
    rows = select_timepoints(
        [
            validated_row(
                1,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A1",
                x=5,
                n=100,
                clinical_extra={
                    "Trial Arm Timepoint Description": "Week 24",
                    "Immunogenicity Assessment Reported Up To (Days)": "168",
                    "Number of patients analyzed for nADA": "",
                    "Number of patients with nADAs": "3",
                },
            ),
            validated_row(
                2,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A1",
                x=1,
                n=100,
                clinical_extra={
                    "Trial Arm Timepoint Description": "Week 48",
                    "Immunogenicity Assessment Reported Up To (Days)": "336",
                    "Number of patients analyzed for nADA": "50",
                    "Number of patients with nADAs": "",
                },
            ),
            validated_row(
                3,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A2",
                clinical_extra={
                    "Number of patients analyzed for nADA": "50",
                    "Number of patients with nADAs": "",
                },
            ),
            validated_row(
                4,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A3",
                clinical_extra={
                    "Number of patients analyzed for nADA": "0",
                    "Number of patients with nADAs": "0",
                },
            ),
            validated_row(
                5,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A4",
                clinical_extra={
                    "Number of patients analyzed for nADA": "2",
                    "Number of patients with nADAs": "3",
                },
            ),
            # Nonselected original rows of the same cohort key as ref 1. Each
            # keeps one independently parsed case: missing denominator, missing
            # numerator, explicit zero and a discordant numerator.
            validated_row(
                6,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A1",
                x=1,
                n=100,
                clinical_extra={
                    "Trial Arm Timepoint Description": "Week 8",
                    "Immunogenicity Assessment Reported Up To (Days)": "56",
                    "Number of patients analyzed for nADA": "",
                    "Number of patients with nADAs": "7",
                },
            ),
            validated_row(
                7,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A1",
                x=1,
                n=100,
                clinical_extra={
                    "Trial Arm Timepoint Description": "Week 12",
                    "Immunogenicity Assessment Reported Up To (Days)": "84",
                    "Number of patients analyzed for nADA": "60",
                    "Number of patients with nADAs": "",
                },
            ),
            validated_row(
                8,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A1",
                x=1,
                n=100,
                clinical_extra={
                    "Trial Arm Timepoint Description": "Week 16",
                    "Immunogenicity Assessment Reported Up To (Days)": "112",
                    "Number of patients analyzed for nADA": "0",
                    "Number of patients with nADAs": "0",
                },
            ),
            validated_row(
                9,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A1",
                x=1,
                n=100,
                clinical_extra={
                    "Trial Arm Timepoint Description": "Week 20",
                    "Immunogenicity Assessment Reported Up To (Days)": "140",
                    "Number of patients analyzed for nADA": "2",
                    "Number of patients with nADAs": "5",
                },
            ),
        ]
    )
    snapshot = make_snapshot(rows)
    _, _, projection = evidence_projection(snapshot)
    observations = projection["observations"]
    assert (observations[1]["nab"]["x"], observations[1]["nab"]["n"]) == (3, None)
    assert (observations[3]["nab"]["x"], observations[3]["nab"]["n"]) == (None, 50)
    assert (observations[4]["nab"]["x"], observations[4]["nab"]["n"]) == (0, 0)
    assert observations[1]["nab"]["state"] == "not_reported"

    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
    e7 = re.search(r'id="panel-e7".*?</section>', html, re.S)
    assert e7 is not None
    block = e7.group(0)

    selected_one = re.search(r'<tr class="e7-cohort-row" data-ref="1".*?</tr>', block, re.S)
    assert selected_one is not None
    assert "nADA-positive 3" in selected_one.group(0)
    assert "nADA analyzed" not in selected_one.group(0)

    selected_three = re.search(r'<tr class="e7-cohort-row" data-ref="3".*?</tr>', block, re.S)
    assert selected_three is not None
    assert "nADA analyzed 50" in selected_three.group(0)
    assert "nADA-positive" not in selected_three.group(0)

    selected_four = re.search(r'<tr class="e7-cohort-row" data-ref="4".*?</tr>', block, re.S)
    assert selected_four is not None
    assert "nADA-positive 0" in selected_four.group(0)
    assert "nADA analyzed 0" in selected_four.group(0)
    assert "0 / 0" not in selected_four.group(0)

    discordant = re.search(r'<tr class="e7-cohort-row" data-ref="5".*?</tr>', block, re.S)
    assert discordant is not None
    assert "nADA analyzed 2" in discordant.group(0)
    # The discordant numerator is still present evidence on its own.
    assert "nADA-positive 3" in discordant.group(0)
    assert "3 / 2" not in discordant.group(0)

    nonselected = re.search(r'<tr data-evidence-ref="2".*?</tr>', block, re.S)
    assert nonselected is not None
    assert "nADA analyzed 50" in nonselected.group(0)
    assert "nADA-positive" not in nonselected.group(0)

    # Nonselected rows must also keep every independently parsed field. Each
    # present numerator and denominator is asserted, and no pair is combined
    # into a ratio when it is missing or discordant.
    cases = {
        6: (["nADA-positive 7"], ["nADA analyzed"]),
        7: (["nADA analyzed 60"], ["nADA-positive"]),
        8: (["nADA-positive 0", "nADA analyzed 0"], []),
        9: (["nADA-positive 5", "nADA analyzed 2"], []),
    }
    for ref, (present_values, absent_values) in cases.items():
        detail = re.search(rf'<tr data-evidence-ref="{ref}".*?</tr>', block, re.S)
        assert detail is not None, ref
        for value in present_values:
            assert value in detail.group(0), (ref, value)
        for value in absent_values:
            assert value not in detail.group(0), (ref, value)
    assert "5 / 2" not in block
    assert "7 / 0" not in block
    assert "0 / 0" not in block


def test_cohort_disclosure_names_distinguish_target_and_exposure_partition() -> None:
    """E2 and E7 disclosure names carry the complete cohort key and partition."""
    rows = select_timepoints(
        [
            validated_row(
                1,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                target="Anti-Adalimumab Antibodies",
                exposure="Therapeutic Exposed",
            ),
            validated_row(
                2,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                target="Anti-Drug Antibodies",
                exposure="Therapeutic Exposed",
            ),
            validated_row(
                3,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                target="Anti-Adalimumab Antibodies",
                exposure="Therapeutic Naive",
            ),
        ]
    )
    with served(make_snapshot(rows)) as controlled:
        html = controlled.get("/therapeutics/adalimumab?baseline=1").text

    e2_names = re.findall(
        r'<details id="e2-timepoints-\d+" class="timepoints">\s*<summary>(.*?)</summary>', html
    )
    assert len(e2_names) == 3
    assert len(set(e2_names)) == 3
    for name in e2_names:
        assert "CT0002" in name
        assert "A1" in name
        assert "Anti-" in name
        assert "therapeutic exposed" in name or "therapeutic-naive baseline" in name
    assert any("Anti-Adalimumab Antibodies" in name for name in e2_names)
    assert any("Anti-Drug Antibodies" in name for name in e2_names)

    e7_names = re.findall(
        r'<details id="e7-source-\d+" class="e7-source">\s*<summary>(.*?)</summary>', html
    )
    assert len(e7_names) == 3
    assert len(set(e7_names)) == 3
    assert any(
        "Anti-Adalimumab Antibodies" in name and "therapeutic-naive baseline" in name
        for name in e7_names
    )
    assert any(
        "Anti-Adalimumab Antibodies" in name and "therapeutic exposed" in name for name in e7_names
    )
    for name in e7_names:
        assert "CT0002" in name and "A1" in name


def test_every_why_disclosure_names_its_panel() -> None:
    """Each `Why this view?` disclosure identifies the panel it explains."""
    with served(make_snapshot(evidence_rows())) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text

    names = re.findall(
        r'id="why-(e\d)" class="why-view"><summary aria-label="([^"]+)"',
        html,
    )
    assert [panel for panel, _ in names] == ["e1", "e2", "e3", "e4", "e5", "e7", "e8"]
    labels = [label for _, label in names]
    assert len(set(labels)) == len(labels)
    for panel, label in names:
        assert label.startswith("Why this view? Panel E")
        assert panel.upper() in label


def test_e3_and_e5_mark_small_cohorts_and_only_expose_flagged_sources() -> None:
    """n<10 is marked in both E3 partitions and E5, and the source comparison is gated."""
    rows = select_timepoints(
        [
            validated_row(
                1,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                arm="A1",
                n=9,
                x=1,
                indication="Cancer and neoplasms",
                clinical_extra={
                    "Trial Arm Timepoint Description": "Week 12",
                    "Immunogenicity Assessment Reported Up To (Days)": "84",
                    "Frequency of ADA+ patients": "50.0",
                    "Trial External Source": "Clinicaltrials.gov",
                    "External Source Identifier": "NCT00000001",
                },
            ),
            validated_row(
                2,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0002",
                arm="A2",
                n=10,
                x=1,
                indication="Inflammation",
                clinical_extra={
                    "Frequency of ADA+ patients": "10.0",
                    "Trial External Source": "Clinicaltrials.gov",
                    "External Source Identifier": "NCT00000002",
                },
            ),
            validated_row(
                3,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0003",
                arm="A3",
                n=9,
                x=1,
                indication="Inflammation",
                exposure="Therapeutic Naive",
                clinical_extra={
                    "Frequency of ADA+ patients": "40.0",
                    "Trial External Source": "Clinicaltrials.gov",
                    "External Source Identifier": "NCT00000003",
                },
            ),
        ]
    )
    snapshot = make_snapshot(rows)
    _, _, projection = evidence_projection(snapshot)
    observations = projection["observations"]
    assert observations[1]["source_rate_pct"] is not None
    assert observations[1]["small"] is True
    assert observations[2]["source_rate_pct"] is None
    assert observations[2]["small"] is False

    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab?baseline=1").text

    def row(selector_class: str, ref: int) -> str:
        match = re.search(rf'<tr class="{selector_class}" data-ref="{ref}".*?</tr>', html, re.S)
        assert match is not None
        return match.group(0)

    for table_class in ("e3-row", "e5-row"):
        nine = row(table_class, 1)
        ten = row(table_class, 2)
        assert "Small cohort (n &lt; 10)" in nine
        assert "Small cohort (n &lt; 10)" not in ten
        assert 'data-small="true"' in nine
        assert 'data-small="false"' in ten
        assert "Source 50.00%" in nine
        assert "Not flagged" in ten
        assert "ADA frequency at a timepoint" in nine

    naive = row("e3-row", 3)
    assert "Small cohort (n &lt; 10)" in naive
    assert "Source 40.00%" in naive

    exposed = re.search(r'id="e3-exposed-marks".*?</table>', html, re.S)
    assert exposed is not None
    assert "ADA frequency at a timepoint" in exposed.group(0)


def test_e5_states_overlap_immune_status_comedication_limits_and_idc_references() -> None:
    """E5 names the frozen limitations, IDC references and a local Methods anchor."""
    with served(make_snapshot(evidence_rows())) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
    block = re.search(r'id="e5-limitations".*?</p>', html, re.S)
    assert block is not None
    text = block.group(0)
    assert "immune status" in text
    assert "co-medication" in text
    assert "overlap" in text
    assert "indication effect estimate" in text
    assert 'href="/about/methods#ref-1"' in text
    assert 'href="/about/methods#ref-2"' in text
    assert 'href="/about/methods#methods-limits"' in text


def test_e3_fig1c_examples_are_recomputed_from_the_snapshot_not_quoted() -> None:
    """The four Figure 1C molecules show snapshot counts, sources and links."""
    rows = select_timepoints(
        [
            validated_row(1, "Adalimumab", "PR_REF", "HUMIRA"),
            validated_row(
                2,
                "Brolucizumab",
                "PR_0080",
                "BEOVU",
                exposure="Therapeutic Naive",
                n=3,
                x=1,
                trial_id="CT0065",
                arm="A1",
                clinical_extra={
                    "Trial External Source": "EU Clinical Trials Register",
                    "External Source Identifier": "2018-001842-33",
                },
            ),
            validated_row(
                3,
                "Otelixizumab",
                "PR_0248",
                "TRX4",
                exposure="Therapeutic Naive",
                n=5,
                x=2,
                trial_id="CT0318",
                arm="A1",
                clinical_extra={
                    "Trial External Source": "Clinicaltrials.gov",
                    "External Source Identifier": "NCT02000817",
                },
            ),
            validated_row(
                4,
                "Utomilumab",
                "PR_0405",
                "",
                exposure="Therapeutic Naive",
                n=8,
                x=2,
                trial_id="CT0361",
                arm="A4",
                clinical_extra={
                    "Trial External Source": "Clinicaltrials.gov",
                    "External Source Identifier": "NCT02179918",
                },
            ),
            validated_row(
                5,
                "Denileukin difitox",
                "PR_0111",
                "ONTAK",
                exposure="Therapeutic Naive",
                n=9,
                x=5,
                trial_id="CT0670",
                arm="A1",
                clinical_extra={
                    "Trial External Source": "FDA Label",
                    "External Source Identifier": "4558164-Study1",
                },
            ),
        ]
    )
    snapshot = make_snapshot(rows)
    _, _, projection = evidence_projection(snapshot)
    examples = projection["fig1c"]

    assert [example["label"] for example in examples] == [
        "Brolucizumab",
        "Otelixizumab",
        "Utomilumab",
        "Denileukin difitox",
    ]
    assert [example["inn"] for example in examples] == [
        "Brolucizumab",
        "Otelixizumab",
        "Utomilumab",
        "Denileukin difitox",
    ]
    # On the Adalimumab page none of the four is the page's own exact identity,
    # so they are name-only references with no measurement and no pooled value.
    assert all(example["own"] is False for example in examples)
    assert all(example["naive"] == [] for example in examples)
    assert examples[0]["href"] == "/therapeutics/brolucizumab?baseline=1"

    # Projection-level exact x/n per eligible own-INN page, plus an explicit
    # negative: no other page's projection carries a foreign measurement.
    index = build_identity_index(snapshot)
    eligible = {
        "brolucizumab": ("Brolucizumab", 1, 3),
        "otelixizumab": ("Otelixizumab", 2, 5),
        "utomilumab": ("Utomilumab", 2, 8),
        "denileukin-difitox": ("Denileukin difitox", 5, 9),
    }
    for slug, (inn, x, n) in eligible.items():
        own_entry = index.resolve_slug(slug)
        assert own_entry is not None, slug
        assert own_entry.inn == inn, slug
        own_filters = parse_detail_query([("baseline", "1")], own_entry, snapshot)
        own_examples = build_therapeutic_projection(own_entry, snapshot, own_filters)["fig1c"]
        measured = [
            (example["inn"], example["naive"][0]["x"], example["naive"][0]["n"])
            for example in own_examples
            if example["naive"]
        ]
        assert measured == [(inn, x, n)], slug
        # Every other Figure 1C reference stays name-only on this page.
        for example in own_examples:
            if example["inn"] != inn:
                assert example["naive"] == [], (slug, example["label"])

    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
    block = re.search(r'id="e3-fig1c".*?</table>', html, re.S)
    assert block is not None
    text = block.group(0)
    assert text.count('class="fig1c-row"') == 4
    assert 'data-molecule="Brolucizumab"' in text
    # The Adalimumab page never displays another INN's measurements or source.
    for leaked in ("1 / 3", "2 / 5", "2 / 8", "5 / 9", "33.33%", "40.00%", "25.00%", "55.56%"):
        assert leaked not in text, leaked
    assert "NCT02179918" not in text
    assert "4558164-Study1" not in text
    assert "Measurements for this molecule are shown only on its own assessed INN page." in text
    assert "not quoted from the publication" in text

    # Each recomputed value appears on its own exact INN page, with its source.
    own_pages = {
        "/therapeutics/brolucizumab?baseline=1": (
            "1 / 3",
            "33.33%",
            "2018-001842-33",
        ),
        "/therapeutics/otelixizumab?baseline=1": (
            "2 / 5",
            "40.00%",
            "NCT02000817",
        ),
        # The paper quotes 33.3% for utomilumab; the snapshot count 2/8 wins.
        "/therapeutics/utomilumab?baseline=1": (
            "2 / 8",
            "25.00%",
            "NCT02179918",
        ),
        # The paper quotes 66% for denileukin; 5/9 is recomputed.
        "/therapeutics/denileukin-difitox?baseline=1": (
            "5 / 9",
            "55.56%",
            "4558164-Study1",
        ),
    }
    for path, (ratio_text, rate_text, source_text) in own_pages.items():
        with served(snapshot) as controlled:
            own_html = controlled.get(path).text
        own_block = re.search(r'id="e3-fig1c".*?</table>', own_html, re.S)
        assert own_block is not None, path
        own_text = own_block.group(0)
        assert ratio_text in own_text, path
        assert rate_text in own_text, path
        assert source_text in own_text, path
        assert "not quoted from the publication" in own_text
        assert own_text.count('data-measured="true"') == 1, path

    with served(snapshot) as controlled:
        denileukin = controlled.get("/therapeutics/denileukin-difitox?baseline=1").text
    assert 'href="/therapeutics/denileukin-difitox?baseline=1"' in denileukin
    # The default (baseline-off) view of the same page shows no naive value.
    with served(snapshot) as controlled:
        hidden = controlled.get("/therapeutics/denileukin-difitox").text
    hidden_block = re.search(r'id="e3-fig1c".*?</table>', hidden, re.S)
    assert hidden_block is not None
    assert "5 / 9" not in hidden_block.group(0)
    assert "55.56%" not in hidden_block.group(0)
    assert "The therapeutic-naive baseline is hidden." in hidden_block.group(0)


def test_e3_fig1c_exact_identity_does_not_conflate_prefix_identities() -> None:
    """A prefix-sharing, independently routable INN is never folded into an example.

    `Denileukin difitox` (the Figure 1C reference, 5/9) and a distinct exact INN
    `Denileukin other` (3/10) both resolve to their own detail routes. On the
    baseline-enabled reference page the example must show its own eligible 5/9
    and context, never the other INN's measurement; unrelated pages keep only
    the unambiguous canonical reference by name.
    """
    rows = select_timepoints(
        [
            validated_row(1, "Adalimumab", "PR_REF", "HUMIRA", x=2, n=20),
            validated_row(
                2,
                "Denileukin difitox",
                "PR_0111",
                "ONTAK",
                exposure="Therapeutic Naive",
                n=9,
                x=5,
                trial_id="CT0670",
                arm="A1",
                indication="Cutaneous T-cell lymphoma",
                route="Intravenous",
                clinical_extra={
                    "Trial External Source": "FDA Label",
                    "External Source Identifier": "4558164-Study1",
                },
            ),
            validated_row(
                3,
                "Denileukin other",
                "PR_0999",
                "OTHERBRAND",
                exposure="Therapeutic Naive",
                n=10,
                x=3,
                trial_id="CT0777",
                arm="B9",
                indication="Unrelated indication",
                route="Subcutaneous",
                clinical_extra={
                    "Trial External Source": "Clinicaltrials.gov",
                    "External Source Identifier": "NCT09999999",
                },
            ),
        ]
    )
    snapshot = make_snapshot(rows)
    index = build_identity_index(snapshot)
    # Both identities are independently routable and must stay distinct.
    assert index.resolve_slug("denileukin-difitox") is not None
    assert index.resolve_slug("denileukin-other") is not None

    with served(snapshot) as controlled:
        assert controlled.get("/therapeutics/denileukin-difitox?baseline=1").status_code == 200
        assert controlled.get("/therapeutics/denileukin-other?baseline=1").status_code == 200
        own = controlled.get("/therapeutics/denileukin-difitox?baseline=1").text
    own_block = re.search(r'id="e3-fig1c".*?</table>', own, re.S)
    assert own_block is not None
    own_text = own_block.group(0)
    row = re.search(
        r'<tr class="fig1c-row" data-molecule="Denileukin difitox".*?</tr>', own_text, re.S
    )
    assert row is not None
    # The exact reference is measured, not suppressed, and never rendered as an
    # ambiguous names-only reference.
    assert 'data-measured="true"' in row.group(0)
    assert 'data-ambiguous="true"' not in own_text
    assert 'data-inn="Denileukin difitox"' in row.group(0)
    assert "Denileukin other" not in row.group(0)
    assert "5 / 9" in row.group(0) and "55.56%" in row.group(0)
    assert "3 / 10" not in own_text and "30.00%" not in own_text
    assert "NCT09999999" not in own_text
    assert "Cutaneous T-cell lymphoma" in row.group(0)
    assert 'href="/therapeutics/denileukin-difitox?baseline=1"' in row.group(0)

    # An unrelated page keeps the unambiguous canonical reference by name only.
    with served(snapshot) as controlled:
        foreign = controlled.get("/therapeutics/adalimumab").text
    foreign_block = re.search(r'id="e3-fig1c".*?</table>', foreign, re.S)
    assert foreign_block is not None
    foreign_text = foreign_block.group(0)
    foreign_row = re.search(
        r'<tr class="fig1c-row" data-molecule="Denileukin difitox".*?</tr>', foreign_text, re.S
    )
    assert foreign_row is not None
    assert 'data-ambiguous="false"' in foreign_row.group(0)
    assert 'data-measured="false"' in foreign_row.group(0)
    assert "Denileukin other" not in foreign_text
    assert "5 / 9" not in foreign_text and "3 / 10" not in foreign_text
    assert 'href="/therapeutics/denileukin-difitox?baseline=1"' in foreign_row.group(0)

    # The other INN's own page never gains a Figure 1C measurement it is not in.
    with served(snapshot) as controlled:
        other = controlled.get("/therapeutics/denileukin-other?baseline=1").text
    other_block = re.search(r'id="e3-fig1c".*?</table>', other, re.S)
    assert other_block is not None
    assert "3 / 10" not in other_block.group(0)
    assert "30.00%" not in other_block.group(0)


def fig1c_counterexample_rows() -> list[ProjectedRow]:
    """Adalimumab plus a small and a large therapeutic-naive Brolucizumab cohort.

    The Adalimumab page must not display the foreign Brolucizumab measurement,
    and the Brolucizumab page must hide the n=3 cohort under `hide_small` while
    keeping the n=12 one. Two products let a product filter select a subset.
    """
    return select_timepoints(
        [
            validated_row(
                1,
                "Adalimumab",
                "PR_REF",
                "HUMIRA",
                trial_id="CT0001",
                x=2,
                n=20,
            ),
            validated_row(
                2,
                "Brolucizumab",
                "PR_0080",
                "BEOVU",
                exposure="Therapeutic Naive",
                x=1,
                n=3,
                trial_id="CT0065",
                arm="A1",
                indication="Inflammation",
                route="Subcutaneous",
                clinical_extra={
                    "Trial External Source": "EU Clinical Trials Register",
                    "External Source Identifier": "2018-001842-33",
                },
            ),
            validated_row(
                3,
                "Brolucizumab",
                "PR_0080",
                "BEOVU",
                exposure="Therapeutic Exposed",
                x=1,
                n=10,
                trial_id="CT0065",
                arm="A2",
                indication="Inflammation",
                route="Subcutaneous",
            ),
            validated_row(
                4,
                "Brolucizumab",
                "PR_0081",
                "BEOVU high dose",
                exposure="Therapeutic Naive",
                x=6,
                n=12,
                trial_id="CT0065",
                arm="A3",
                indication="Inflammation",
                route="Subcutaneous",
            ),
        ]
    )


def test_e3_fig1c_measurements_respect_identity_filters_and_partitions() -> None:
    """A page shows only its own exact INN and only surviving selected rows."""
    snapshot = make_snapshot(fig1c_counterexample_rows())

    # The reproduced comment 209 counterexample: the Adalimumab page must not
    # render the foreign Brolucizumab 1/3 row, with or without hide_small.
    for path in (
        "/therapeutics/adalimumab",
        "/therapeutics/adalimumab?hide_small=1",
        "/therapeutics/adalimumab?baseline=1",
    ):
        with served(snapshot) as controlled:
            html = controlled.get(path).text
        block = re.search(r'id="e3-fig1c".*?</table>', html, re.S)
        assert block is not None, path
        text = block.group(0)
        assert "1 / 3" not in text, path
        assert "33.33%" not in text, path
        assert 'data-molecule="Brolucizumab"' in text
        assert 'data-measured="false"' in text

    # Baseline-off on the owning page shows no naive measurement at all.
    with served(snapshot) as controlled:
        default_html = controlled.get("/therapeutics/brolucizumab").text
    default_block = re.search(r'id="e3-fig1c".*?</table>', default_html, re.S)
    assert default_block is not None
    assert "1 / 3" not in default_block.group(0)
    assert "6 / 12" not in default_block.group(0)
    assert "The therapeutic-naive baseline is hidden." in default_block.group(0)

    # Baseline-on shows the selected native cohorts with recomputed values.
    with served(snapshot) as controlled:
        baseline_html = controlled.get("/therapeutics/brolucizumab?baseline=1").text
    baseline_block = re.search(r'id="e3-fig1c".*?</table>', baseline_html, re.S)
    assert baseline_block is not None
    baseline = baseline_block.group(0)
    assert "1 / 3" in baseline and "33.33%" in baseline
    assert "6 / 12" in baseline and "50.00%" in baseline
    assert baseline.count('data-measured="true"') == 2

    # hide_small must drop n=3 while keeping the n=12 cohort.
    with served(snapshot) as controlled:
        small_hidden = controlled.get("/therapeutics/brolucizumab?baseline=1&hide_small=1").text
    small_block = re.search(r'id="e3-fig1c".*?</table>', small_hidden, re.S)
    assert small_block is not None
    assert "1 / 3" not in small_block.group(0)
    assert "6 / 12" in small_block.group(0) and "50.00%" in small_block.group(0)
    assert small_block.group(0).count('data-measured="true"') == 1

    # A product filter selects the permitted partition, not the whole molecule.
    with served(snapshot) as controlled:
        product_html = controlled.get("/therapeutics/brolucizumab?baseline=1&product=PR_0081").text
    product_block = re.search(r'id="e3-fig1c".*?</table>', product_html, re.S)
    assert product_block is not None
    assert "1 / 3" not in product_block.group(0)
    assert "6 / 12" in product_block.group(0)
    assert "PR_0081" in product_block.group(0)

    # An excluded window must not leak the measurement from the full snapshot.
    with served(snapshot) as controlled:
        window = controlled.get(
            "/therapeutics/brolucizumab?baseline=1&year_from=2021&year_to=2021"
        ).text
    window_block = re.search(r'id="e3-fig1c".*?</table>', window, re.S)
    assert window_block is not None
    assert "1 / 3" not in window_block.group(0)
    assert "6 / 12" not in window_block.group(0)
    assert "No selected therapeutic-naive baseline cohort is shown" in window_block.group(0)


def test_e3_fig1c_never_merges_distinct_exact_case_identities() -> None:
    """Case variants stay separate and get no measurement and no link."""
    rows = select_timepoints(
        [
            validated_row(1, "Adalimumab", "PR_REF", "HUMIRA", x=2, n=20),
            validated_row(
                2,
                "Brolucizumab",
                "PR_0080",
                "BEOVU",
                exposure="Therapeutic Naive",
                x=1,
                n=3,
                trial_id="CT0065",
                arm="A1",
            ),
            validated_row(
                3,
                "brolucizumab",
                "PR_0081",
                "BEOVU",
                exposure="Therapeutic Naive",
                x=2,
                n=7,
                trial_id="CT0066",
                arm="A1",
            ),
        ]
    )
    snapshot = make_snapshot(rows)
    assert build_identity_index(snapshot).entry_for_inn("Brolucizumab") is None
    assert build_identity_index(snapshot).entry_for_inn("brolucizumab") is None

    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
        assert controlled.get("/therapeutics/brolucizumab").status_code == 404
    block = re.search(r'id="e3-fig1c".*?</table>', html, re.S)
    assert block is not None
    text = block.group(0)
    row = re.search(r'<tr class="fig1c-row" data-molecule="Brolucizumab".*?</tr>', text, re.S)
    assert row is not None
    assert 'data-ambiguous="true"' in row.group(0)
    assert "Brolucizumab" in row.group(0) and "brolucizumab" in row.group(0)
    assert "Distinct exact-case source spellings are not merged" in row.group(0)
    assert "1 / 3" not in row.group(0)
    assert "2 / 7" not in row.group(0)
    assert "fig1c-detail-link" not in row.group(0)
    assert "Not linkable" in row.group(0)


def test_e3_fig1c_keeps_source_discrepancy_and_clinical_assay_context() -> None:
    """Displayed example values retain source, R4 flag and clinical context."""
    rows = select_timepoints(
        [
            validated_row(1, "Adalimumab", "PR_REF", "HUMIRA", x=2, n=20),
            validated_row(
                2,
                "Brolucizumab",
                "PR_0080",
                "BEOVU",
                exposure="Therapeutic Naive",
                x=1,
                n=3,
                trial_id="CT0065",
                arm="A1",
                indication="Inflammation",
                route="Subcutaneous",
                clinical_extra={
                    "Trial External Source": "Clinicaltrials.gov",
                    "External Source Identifier": "NCT01234567",
                    "Patient Population": "Adults with active disease",
                    "Dosing Description": "6 mg every 8 weeks",
                    "ADA detection assay used": "ELISA",
                    "ADA assay sensitivity or calculation": "0.5 ng/mL",
                    "Frequency of ADA+ patients": "50",
                },
            ),
        ]
    )
    snapshot = make_snapshot(rows)
    with served(snapshot) as controlled:
        html = controlled.get("/therapeutics/brolucizumab?baseline=1").text
    block = re.search(r'id="e3-fig1c".*?</table>', html, re.S)
    assert block is not None
    text = block.group(0)
    assert "1 / 3" in text and "33.33%" in text
    assert "PR_0080" in text and "BEOVU" in text
    assert "Inflammation" in text and "Subcutaneous" in text
    assert "Adults with active disease" in text
    assert "6 mg every 8 weeks" in text
    assert "ELISA" in text and "0.5 ng/mL" in text
    # The snapshot count 1/3 disagrees with the reported 50%; R4 must show it.
    assert "Source 50.00%" in text
    assert "difference 16.67 pp" in text
    assert "NCT01234567" in text

    # The same molecule on the Adalimumab page is name-only: no value, no
    # discrepancy and no clinical context leak, but a canonical link remains.
    with served(snapshot) as controlled:
        foreign = controlled.get("/therapeutics/adalimumab").text
    foreign_block = re.search(r'id="e3-fig1c".*?</table>', foreign, re.S)
    assert foreign_block is not None
    foreign_text = foreign_block.group(0)
    assert "1 / 3" not in foreign_text
    assert "Source 50.00%" not in foreign_text
    assert "NCT01234567" not in foreign_text
    row = re.search(
        r'<tr class="fig1c-row" data-molecule="Brolucizumab".*?</tr>', foreign_text, re.S
    )
    assert row is not None
    assert 'href="/therapeutics/brolucizumab?baseline=1"' in row.group(0)


# ---------------------------------------------------------------------------
# Spec 005 slice 3: E4 reference/biosimilars, E6 C4 reuse and Overview links
# ---------------------------------------------------------------------------


def pair_metadata() -> tuple[dict[str, str], dict[str, str]]:
    """One reference product and one biosimilar that joins it exactly."""
    reference = therapeutic_metadata("PR_REF", biosimilar="No")
    biosimilar = therapeutic_metadata("PR_BIO", biosimilar="Yes", progeny="PR_REF")
    return reference, biosimilar


def pair_row(
    index: int,
    trial_id: str,
    arm: str,
    product_id: str,
    *,
    route: str,
    x: int,
    n: int,
    start_date: str,
    reference: dict[str, str] | None = None,
    biosimilar: dict[str, str] | None = None,
    source_percent: str | None = None,
) -> ProjectedRow:
    reference = reference if reference is not None else pair_metadata()[0]
    biosimilar = biosimilar if biosimilar is not None else pair_metadata()[1]
    clinical_extra = {
        "Trial External Source": "Clinicaltrials.gov",
        "External Source Identifier": f"NCT{int(trial_id[2:]):08d}",
    }
    if source_percent is not None:
        clinical_extra["Frequency of ADA+ patients"] = source_percent
    return validated_row(
        index,
        "Pairmab",
        product_id,
        trial_id=trial_id,
        arm=arm,
        target="Anti-Pairmab Antibodies",
        route=route,
        start_date=start_date,
        x=x,
        n=n,
        therapeutic=reference if product_id == "PR_REF" else biosimilar,
        clinical_extra=clinical_extra,
    )


def pair_rows() -> list[ProjectedRow]:
    """Four INN trials: mixed sizes, all-small, originator-only and recorded.

    CT0100 has a SC reference and biosimilar plus an IV reference and
    biosimilar, so both E4 (product pairs) and E6 (route groups) have exact
    membership. CT0200 makes every contributing arm smaller than ten. CT0300
    records only a reference, so it is originator-only. CT0400 records a
    biosimilar, so its reference is never originator-only even when that
    biosimilar arm is filtered away.
    """
    reference, biosimilar = pair_metadata()
    rows = [
        pair_row(
            1,
            "CT0100",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=2,
            n=20,
            start_date="2020-03-01",
            reference=reference,
            biosimilar=biosimilar,
            source_percent="12.5",
        ),
        pair_row(
            2,
            "CT0100",
            "A2",
            "PR_BIO",
            route="Subcutaneous",
            x=3,
            n=9,
            start_date="2020-03-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            3,
            "CT0100",
            "A3",
            "PR_REF",
            route="Intravenous",
            x=1,
            n=10,
            start_date="2020-03-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            4,
            "CT0100",
            "A4",
            "PR_BIO",
            route="Intravenous",
            x=2,
            n=9,
            start_date="2020-03-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            5,
            "CT0200",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=1,
            n=9,
            start_date="2021-02-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            6,
            "CT0200",
            "A2",
            "PR_BIO",
            route="Subcutaneous",
            x=2,
            n=8,
            start_date="2021-02-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            7,
            "CT0200",
            "A3",
            "PR_REF",
            route="Intravenous",
            x=1,
            n=9,
            start_date="2021-02-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            8,
            "CT0200",
            "A4",
            "PR_BIO",
            route="Intravenous",
            x=2,
            n=8,
            start_date="2021-02-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            9,
            "CT0300",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=10,
            n=100,
            start_date="2022-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            10,
            "CT0400",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=5,
            n=50,
            start_date="2019-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            11,
            "CT0400",
            "A2",
            "PR_BIO",
            route="Intravenous",
            x=5,
            n=50,
            start_date="2019-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
    ]
    return select_timepoints(rows)


def pair_snapshot(rows: list[ProjectedRow] | None = None) -> Snapshot:
    return make_snapshot(rows if rows is not None else pair_rows())


def pair_entry(snapshot: Snapshot):
    entry = build_identity_index(snapshot).entry_for_inn("Pairmab")
    assert entry is not None
    return entry


def pair_projection(snapshot: Snapshot, pairs: list[tuple[str, str]] | None = None):
    entry = pair_entry(snapshot)
    filters = parse_detail_query(pairs or [], entry, snapshot)
    return entry, filters, build_therapeutic_projection(entry, snapshot, filters)


def _median(values: list[Fraction]) -> Fraction:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def independent_route_contrasts(
    selected: list[ProjectedRow], all_rows: list[ProjectedRow]
) -> list[dict[str, object]]:
    """Recount C4's within-trial SC/IV rule from source rows, without C4.

    Conflicts are recomputed from every exposed source row: an arm whose source
    rows disagree on a nonblank route or assessed INN is excluded. Only exact
    SC and IV routes are eligible; medians and the difference stay exact
    fractions until the single render step.
    """
    seen: dict[tuple[str, str, str], tuple[set[str], set[str]]] = {}
    for row in all_rows:
        if row.derived.get("exposure") != "exposed":
            continue
        key = tuple(row.derived["cohort_key"])
        routes, inns = seen.setdefault(key, (set(), set()))
        route = row.clinical["Therapeutic Route of Administration"].strip()
        inn = row.clinical["Molecule Assessed for ADA INN Name"].strip()
        if route:
            routes.add(route)
        if inn:
            inns.add(inn)
    conflicts = {key for key, (routes, inns) in seen.items() if len(routes) > 1 or len(inns) > 1}

    buckets: dict[tuple[str, str], list[ProjectedRow]] = {}
    for row in selected:
        if row.derived.get("exposure") != "exposed":
            continue
        key = tuple(row.derived["cohort_key"])
        buckets.setdefault((key[0], key[2]), []).append(row)

    contrasts: list[dict[str, object]] = []
    for trial_target in sorted(buckets):
        eligible = [
            row
            for row in buckets[trial_target]
            if tuple(row.derived["cohort_key"]) not in conflicts
            and row.clinical["Therapeutic Route of Administration"].strip()
            in {"Subcutaneous", "Intravenous"}
        ]
        for inn in sorted(
            {row.clinical["Molecule Assessed for ADA INN Name"].strip() for row in eligible}
        ):
            sc = [
                row
                for row in eligible
                if row.clinical["Therapeutic Route of Administration"].strip() == "Subcutaneous"
                and row.clinical["Molecule Assessed for ADA INN Name"].strip() == inn
            ]
            iv = [
                row
                for row in eligible
                if row.clinical["Therapeutic Route of Administration"].strip() == "Intravenous"
                and row.clinical["Molecule Assessed for ADA INN Name"].strip() == inn
            ]
            if not sc or not iv:
                continue
            sc.sort(
                key=lambda row: (
                    Fraction(100 * row.derived["ada_x"], row.derived["ada_n"]),
                    row.derived["cohort_key"][1],
                )
            )
            iv.sort(
                key=lambda row: (
                    Fraction(100 * row.derived["ada_x"], row.derived["ada_n"]),
                    row.derived["cohort_key"][1],
                )
            )
            sc_rates = [Fraction(100 * row.derived["ada_x"], row.derived["ada_n"]) for row in sc]
            iv_rates = [Fraction(100 * row.derived["ada_x"], row.derived["ada_n"]) for row in iv]
            contrasts.append(
                {
                    "trial_id": trial_target[0],
                    "ada_target": trial_target[1],
                    "inn": inn,
                    "sc": [row.source_index for row in sc],
                    "iv": [row.source_index for row in iv],
                    "sc_median": _median(sc_rates),
                    "iv_median": _median(iv_rates),
                    "difference": _median(sc_rates) - _median(iv_rates),
                    "all_small": all(row.derived["ada_n"] < 10 for row in [*sc, *iv]),
                }
            )
    contrasts.sort(key=lambda item: (item["trial_id"], item["inn"], item["ada_target"]))
    return contrasts


def test_e4_pairs_exact_keys_order_asymmetric_arms_and_unrounded_difference() -> None:
    """E4 pairs use exact keys, order and counts; the difference is unrounded."""
    snapshot = pair_snapshot()
    _, _, projection = pair_projection(snapshot)
    e4 = projection["panels"]["e4"]
    assert e4 is not None
    assert e4["mode"] == "both"
    assert e4["head_to_head_tier"] == "within-trial contrast"

    pairs = e4["head_to_head"]
    assert [pair["trial_id"] for pair in pairs] == [
        "CT0400",
        "CT0100",
        "CT0100",
        "CT0100",
        "CT0100",
        "CT0200",
        "CT0200",
        "CT0200",
        "CT0200",
    ]
    assert set(pairs[0]) == {
        "trial_id",
        "year",
        "ada_target",
        "biosimilar_id",
        "reference_id",
        "biosimilar_arm",
        "reference_arm",
        "biosimilar",
        "reference",
        "difference_pp",
    }
    assert pairs[0]["biosimilar_arm"] == "A2" and pairs[0]["reference_arm"] == "A1"
    assert pairs[0]["year"] == "2019"
    assert pairs[0]["biosimilar"] == 11 and pairs[0]["reference"] == 10
    assert pairs[0]["difference_pp"] == Decimal("0")

    # Asymmetric arm sizes stay exactly the selected rows, not a pooled count.
    first_ct0100 = pairs[1]
    assert first_ct0100["biosimilar"] == 2 and first_ct0100["reference"] == 1
    assert projection["observations"][2]["n"] == 9
    assert projection["observations"][1]["n"] == 20
    # 3/9 - 2/20 = 70/3 percentage points, rounded once to twelve places.
    assert first_ct0100["difference_pp"] == Decimal("23.333333333333")
    assert pairs[4]["biosimilar"] == 4 and pairs[4]["reference"] == 3
    assert pairs[4]["difference_pp"] == Decimal("12.222222222222")


def test_e4_eligibility_gates_modes_and_filtering_never_reclassifies() -> None:
    """Eligible E4 accepts modes; filtering away a biosimilar keeps its trial out."""
    snapshot = pair_snapshot()
    entry = pair_entry(snapshot)

    for mode in ("head-to-head", "originator-only", "both"):
        filters = parse_detail_query([("comparison", mode)], entry, snapshot)
        assert filters.comparison == mode

    _, filters, projection = pair_projection(snapshot, [("comparison", "originator-only")])
    e4 = projection["panels"]["e4"]
    assert e4 is not None
    assert e4["mode"] == "originator-only"
    assert e4["head_to_head"] == []
    assert e4["originator_only"] == [9]

    _, _, head_only = pair_projection(snapshot, [("comparison", "head-to-head")])
    assert head_only["panels"]["e4"]["originator_only"] == []
    assert len(head_only["panels"]["e4"]["head_to_head"]) == 9

    # The product filter hides every biosimilar row. CT0100 and CT0200 still
    # record a biosimilar of PR_REF in the unfiltered snapshot, so only CT0300
    # remains originator-only; filtering never reclassifies their trials.
    _, _, filtered = pair_projection(snapshot, [("product", "PR_REF")])
    e4_filtered = filtered["panels"]["e4"]
    assert e4_filtered is not None
    assert e4_filtered["head_to_head"] == []
    assert e4_filtered["originator_only"] == [9]

    # A route filter that removes one side leaves an explicit no-match state,
    # never a fabricated pair or a changed membership rule.
    _, _, route_filtered = pair_projection(snapshot, [("route", "Intravenous")])
    route_e4 = route_filtered["panels"]["e4"]
    assert route_e4 is not None
    assert [pair["trial_id"] for pair in route_e4["head_to_head"]] == ["CT0100", "CT0200"]


def test_e4_without_an_eligible_unfiltered_pair_is_absent_and_rejects_modes() -> None:
    """No unfiltered pair means no E4 panel and only the default presentation."""
    rows = [
        pair_row(
            1, "CT0500", "A1", "PR_REF", route="Subcutaneous", x=1, n=20, start_date="2020-01-01"
        ),
    ]
    snapshot = pair_snapshot(select_timepoints(rows))
    entry = pair_entry(snapshot)
    for mode in ("head-to-head", "originator-only"):
        with pytest.raises(InvalidDetailFilters):
            parse_detail_query([("comparison", mode)], entry, snapshot)
    _, _, projection = pair_projection(snapshot)
    assert projection["panels"]["e4"] is None
    assert projection["panels"]["e6"] is None


def test_e4_ambiguous_arm_product_identity_removes_the_pair() -> None:
    """Two product IDs in one parsed arm exclude it instead of guessing."""
    reference, biosimilar = pair_metadata()
    rows = [
        pair_row(
            1,
            "CT0600",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=1,
            n=20,
            start_date="2020-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            2,
            "CT0600",
            "A2",
            "PR_BIO",
            route="Subcutaneous",
            x=2,
            n=20,
            start_date="2020-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        # Same exposed arm key, a different product identifier: ambiguous.
        validated_row(
            3,
            " Pairmab ",
            "PR_OTHER",
            trial_id="CT0600",
            arm="A1",
            target="Anti-Pairmab Antibodies",
            route="Subcutaneous",
            start_date="2020-01-01",
            x=1,
            n=20,
            therapeutic=None,
        ),
    ]
    snapshot = pair_snapshot(select_timepoints(rows))
    entry = pair_entry(snapshot)
    with pytest.raises(InvalidDetailFilters):
        parse_detail_query([("comparison", "head-to-head")], entry, snapshot)
    assert (
        build_therapeutic_projection(entry, snapshot, parse_detail_query([], entry, snapshot))[
            "panels"
        ]["e4"]
        is None
    )


def test_e6_reuses_c4_membership_exact_medians_and_difference() -> None:
    """E6's rows, order and exact difference match an independent recount."""
    snapshot = pair_snapshot()
    _, _, projection = pair_projection(snapshot)
    e6 = projection["panels"]["e6"]
    assert e6 is not None
    assert e6["tier"] == "within-trial contrast"
    assert e6["cross_product"] is True

    expected = independent_route_contrasts(list(snapshot.rows), list(snapshot.rows))
    observed = e6["contrasts"]
    assert [contrast["trial_id"] for contrast in observed] == [
        "CT0100",
        "CT0200",
        "CT0400",
    ]
    assert e6["matched_trials"] == 3
    assert set(observed[0]) == {
        "trial_id",
        "inn",
        "ada_target",
        "sc",
        "iv",
        "sc_median_pct",
        "iv_median_pct",
        "difference_pp",
        "all_arms_small",
    }
    for got, want in zip(observed, expected, strict=True):
        assert got["trial_id"] == want["trial_id"]
        assert got["inn"] == want["inn"]
        assert got["ada_target"] == want["ada_target"]
        assert got["sc"] == want["sc"]
        assert got["iv"] == want["iv"]
        want_median = Decimal(want["sc_median"].numerator) / Decimal(want["sc_median"].denominator)
        assert abs(Decimal(got["sc_median_pct"]) - want_median) < Decimal("1e-11")
        want_iv = Decimal(want["iv_median"].numerator) / Decimal(want["iv_median"].denominator)
        assert abs(Decimal(got["iv_median_pct"]) - want_iv) < Decimal("1e-11")
        assert got["all_arms_small"] == want["all_small"]
        want_difference = Decimal(want["difference"].numerator) / Decimal(
            want["difference"].denominator
        )
        assert abs(Decimal(got["difference_pp"]) - want_difference) < Decimal("1e-11")

    # The all-small flag is only true when every contributing arm is < 10.
    assert [contrast["all_arms_small"] for contrast in observed] == [False, True, False]
    assert observed[0]["sc"] == [1, 2] and observed[0]["iv"] == [3, 4]
    assert observed[1]["sc"] == [5, 6] and observed[1]["iv"] == [7, 8]


def test_e6_mixed_threshold_never_marks_all_arms_small() -> None:
    """One arm with ten patients keeps the shared label off the group."""
    reference, biosimilar = pair_metadata()
    rows = [
        pair_row(
            1,
            "CT0700",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=1,
            n=10,
            start_date="2020-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            2,
            "CT0700",
            "A2",
            "PR_BIO",
            route="Subcutaneous",
            x=1,
            n=9,
            start_date="2020-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            3,
            "CT0700",
            "A3",
            "PR_REF",
            route="Intravenous",
            x=1,
            n=9,
            start_date="2020-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
    ]
    snapshot = pair_snapshot(select_timepoints(rows))
    _, _, projection = pair_projection(snapshot)
    contrast = projection["panels"]["e6"]["contrasts"][0]
    assert contrast["all_arms_small"] is False

    rows[0] = pair_row(
        1,
        "CT0700",
        "A1",
        "PR_REF",
        route="Subcutaneous",
        x=1,
        n=9,
        start_date="2020-01-01",
        reference=reference,
        biosimilar=biosimilar,
    )
    snapshot = pair_snapshot(select_timepoints(rows))
    _, _, projection = pair_projection(snapshot)
    contrast = projection["panels"]["e6"]["contrasts"][0]
    assert contrast["all_arms_small"] is True


def test_e6_conflicts_come_from_every_source_row_not_only_the_selection() -> None:
    """A hidden route disagreement excludes its arm from E6's C4 membership."""
    snapshot = pair_snapshot()
    rows = list(snapshot.rows)
    # An unselected source row for CT0100/A3 disagrees on route. It is not a
    # selected timepoint, yet C4's global pre-filter conflict must exclude A3.
    conflicting = validated_row(
        12,
        "Pairmab",
        "PR_REF",
        trial_id="CT0100",
        arm="A3",
        target="Anti-Pairmab Antibodies",
        route="Subcutaneous",
        start_date="2020-03-01",
        x=1,
        n=10,
        therapeutic=pair_metadata()[0],
    )
    rows.append(conflicting)
    snapshot = pair_snapshot(select_timepoints(rows))
    _, _, projection = pair_projection(snapshot)
    contrasts = projection["panels"]["e6"]["contrasts"]
    assert [contrast["trial_id"] for contrast in contrasts] == ["CT0100", "CT0200", "CT0400"]
    # CT0100/A3 is excluded from both sides, so only A4 remains on the IV side.
    assert contrasts[0]["sc"] == [1, 2] and contrasts[0]["iv"] == [4]


def test_e4_e6_template_renders_pairs_labels_and_both_arm_links() -> None:
    """The native page shows the pair, both arm sizes and the shared small label."""
    snapshot = pair_snapshot()
    with served(snapshot) as controlled:
        response = controlled.get("/therapeutics/pairmab")
    assert response.status_code == 200
    html = response.text

    assert 'id="panel-e4"' in html and 'id="panel-e6"' in html
    assert 'id="e4-mode" data-mode="both"' in html
    assert 'id="filter-comparison-both"' in html
    pair = re.search(r'<tr class="e4-pair-row".*?</tr>', html, re.S)
    assert pair is not None
    block = pair.group(0)
    assert 'data-trial-id="CT0400"' in block
    assert 'data-difference-pp="0"' in block
    assert "e4-zero" in block and "(zero)" in block
    assert 'data-biosimilar-id="PR_BIO"' in block and 'data-reference-id="PR_REF"' in block
    assert 'data-biosimilar-arm="A2"' in block and 'data-reference-arm="A1"' in block
    assert 'class="zero-reference" data-zero-reference="0"' in block
    assert "5 / 50" in block and "10.00" in block

    assert 'id="e6-contrasts"' in html
    assert html.count("Small cohorts (all arms n &lt; 10)") == 1
    assert 'data-all-arms-small="true"' in html
    assert 'data-all-arms-small="false"' in html
    assert 'id="e6-tier" data-tier="within-trial contrast"' in html
    assert "Differences in assay methods preclude meaningful comparisons." in html
    # Both C4 sides expose x / n from the observations, not a pooled count.
    assert 'data-sc="1,2"' in html and 'data-iv="3,4"' in html
    assert "2 / 20" in html and "3 / 9" in html and "1 / 10" in html
    assert "23.33" in html
    # Each contributor keeps its parsed arm ID, its own validated source link and
    # the inherited C4 per-arm rate, Wilson interval and source comparison.
    assert 'data-arm-id="A1"' in html and 'data-arm-id="A2"' in html
    assert 'data-arm-id="A3"' in html and 'data-arm-id="A4"' in html
    assert 'class="cohort-source-link"' in html
    assert "33.33%" in html and "5.00%" in html
    assert re.search(r"Wilson \d+\.\d{2}%&#8211;\d+\.\d{2}%", html)
    # C4's applicable source discrepancy reaches E6 unchanged for the arm whose
    # source percentage disagrees with its count-derived rate.
    assert 'class="source-discrepancy"' in html
    assert "Source 12.50%; difference 2.50 pp" in html
    assert 'class="e6-difference"' in html
    assert 'class="zero-reference" data-zero-reference="0"' in html


def test_e4_e6_template_no_match_states_and_mode_subsections() -> None:
    """Only the selected E4 subsection(s) render; empty states stay scoped."""
    snapshot = pair_snapshot()
    with served(snapshot) as controlled:
        both = controlled.get("/therapeutics/pairmab?comparison=both")
        head_only = controlled.get("/therapeutics/pairmab?comparison=head-to-head")
        originator = controlled.get("/therapeutics/pairmab?comparison=originator-only")
        head_empty = controlled.get("/therapeutics/pairmab?product=PR_REF&comparison=head-to-head")
        originator_empty = controlled.get(
            "/therapeutics/pairmab?product=PR_BIO&comparison=originator-only"
        )
        sc_only = controlled.get("/therapeutics/pairmab?route=Subcutaneous")

    both_html = both.text
    assert both.status_code == 200
    assert 'id="e4-pairs"' in both_html
    assert 'id="e4-originator-cohorts"' in both_html
    assert 'id="e4-head-to-head-empty"' not in both_html
    assert 'id="e4-originator-empty"' not in both_html

    head_html = head_only.text
    assert head_only.status_code == 200
    assert 'id="e4-pairs"' in head_html
    assert 'id="e4-originator"' not in head_html
    assert 'id="e4-originator-empty"' not in head_html
    assert 'id="e4-head-to-head-empty"' not in head_html
    head_caveat = re.search(r'<p id="e4-caveat".*?</p>', head_html, re.S)
    assert head_caveat is not None
    assert "Differences in assay methods preclude meaningful comparisons." in head_caveat.group(0)

    originator_html = originator.text
    assert originator.status_code == 200
    assert 'id="e4-mode" data-mode="originator-only"' in originator_html
    assert 'id="e4-pairs"' not in originator_html
    assert 'id="e4-head-to-head"' not in originator_html
    assert 'id="e4-originator-cohorts"' in originator_html
    assert 'value="originator-only" checked' in originator_html
    # Originator context alone is not a cross-product comparison.
    originator_caveat = re.search(r'<p id="e4-caveat".*?</p>', originator_html, re.S)
    assert originator_caveat is not None
    assert (
        "Differences in assay methods preclude meaningful comparisons."
        not in originator_caveat.group(0)
    )

    head_empty_html = head_empty.text
    assert head_empty.status_code == 200
    assert 'id="e4-head-to-head-empty"' in head_empty_html
    assert 'id="e4-pairs"' not in head_empty_html
    assert 'id="e4-originator"' not in head_empty_html

    originator_empty_html = originator_empty.text
    assert originator_empty.status_code == 200
    assert 'id="e4-originator-empty"' in originator_empty_html
    assert 'id="e4-head-to-head"' not in originator_empty_html

    sc_only_html = sc_only.text
    assert "e6-no-match" in sc_only_html
    assert 'id="e6-contrasts"' not in sc_only_html


def test_e4_ambiguity_scans_every_snapshot_row_not_only_exposed_selection() -> None:
    """A second product ID in any parseable arm key removes that arm's pairs."""
    reference, biosimilar = pair_metadata()
    rows = [
        pair_row(
            1,
            "CT0600",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=1,
            n=10,
            start_date="2023-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            2,
            "CT0600",
            "A2",
            "PR_BIO",
            route="Intravenous",
            x=2,
            n=10,
            start_date="2023-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            3,
            "CT0600",
            "A3",
            "PR_REF",
            route="Subcutaneous",
            x=1,
            n=10,
            start_date="2023-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            4,
            "CT0600",
            "A4",
            "PR_BIO",
            route="Intravenous",
            x=1,
            n=20,
            start_date="2023-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
    ]
    # A therapeutic-naive row for the same trial/target/A1 with another product
    # ID is part of the unfiltered snapshot even though it can never contribute.
    naive_conflict = validated_row(
        5,
        "Pairmab",
        "PR_OTHER",
        trial_id="CT0600",
        arm="A1",
        target="Anti-Pairmab Antibodies",
        route="Subcutaneous",
        start_date="2023-01-01",
        x=3,
        n=10,
        exposure="Therapeutic Naive",
        therapeutic=therapeutic_metadata("PR_OTHER"),
    )
    # A nonselected exposed row with an invalid rate still has a parseable key.
    invalid_conflict = validated_row(
        6,
        "Pairmab",
        "PR_OTHER_2",
        trial_id="CT0600",
        arm="A2",
        target="Anti-Pairmab Antibodies",
        route="Intravenous",
        start_date="2023-01-01",
        x=None,
        n=None,
        therapeutic=therapeutic_metadata("PR_OTHER_2"),
    )
    snapshot = pair_snapshot(select_timepoints([*rows, naive_conflict, invalid_conflict]))
    _, _, projection = pair_projection(snapshot)
    e4 = projection["panels"]["e4"]
    assert e4 is not None
    assert [
        (pair["biosimilar_arm"], pair["reference_arm"], pair["biosimilar"], pair["reference"])
        for pair in e4["head_to_head"]
    ] == [("A4", "A3", 4, 3)]
    assert e4["originator_only"] == []
    # The unaffected A3-A4 pair is the only one left once A1 and A2 are
    # ambiguous; an independent recount of the exact keys says so.
    assert [row.derived["cohort_key"] for row in snapshot.rows if row.source_index in {3, 4}] == [
        ["CT0600", "A3", "Anti-Pairmab Antibodies"],
        ["CT0600", "A4", "Anti-Pairmab Antibodies"],
    ]


def test_e4_multiple_references_targets_zero_and_ambiguous_arms_exact_pairs() -> None:
    """Two references and exact targets pair independently; zero keeps its sign."""
    ref1 = therapeutic_metadata("PR_REF1", biosimilar="No")
    bio1 = therapeutic_metadata("PR_BIO1", biosimilar="Yes", progeny="PR_REF1")
    ref2 = therapeutic_metadata("PR_REF2", biosimilar="No")
    bio2 = therapeutic_metadata("PR_BIO2", biosimilar="Yes", progeny="PR_REF2")
    other = therapeutic_metadata("PR_OTHER", biosimilar="No")

    def row(index, trial, arm, product, target, x, n, metadata, exposure="Therapeutic Exposed"):
        return validated_row(
            index,
            "Pairmab",
            product,
            trial_id=trial,
            arm=arm,
            target=target,
            route="Subcutaneous",
            start_date="2024-01-01",
            x=x,
            n=n,
            exposure=exposure,
            therapeutic=metadata,
        )

    rows = [
        row(1, "CT0700", "A1", "PR_REF1", "Anti-Alpha Antibodies", 1, 3, ref1),
        row(2, "CT0700", "A2", "PR_BIO1", "Anti-Alpha Antibodies", 2, 3, bio1),
        row(3, "CT0700", "A3", "PR_REF2", "Anti-Alpha Antibodies", 3, 10, ref2),
        row(4, "CT0700", "A4", "PR_BIO2", "Anti-Alpha Antibodies", 3, 10, bio2),
        row(5, "CT0800", "A1", "PR_REF1", "Anti-Beta Antibodies", 1, 8, ref1),
        row(6, "CT0800", "A2", "PR_BIO1", "Anti-Beta Antibodies", 2, 8, bio1),
        row(7, "CT0900", "A1", "PR_REF1", "Anti-Gamma Antibodies", 1, 10, ref1),
        row(8, "CT0900", "A2", "PR_BIO1", "Anti-Gamma Antibodies", 2, 10, bio1),
        row(10, "CT1000", "A1", "PR_REF1", "Anti-Alpha Antibodies", 3, 4, ref1),
        row(11, "CT1000", "A2", "PR_BIO1", "Anti-Alpha Antibodies", 1, 4, bio1),
        row(
            9,
            "CT0900",
            "A1",
            "PR_OTHER",
            "Anti-Gamma Antibodies",
            5,
            10,
            other,
            exposure="Therapeutic Naive",
        ),
    ]
    snapshot = pair_snapshot(select_timepoints(rows))
    _, _, projection = pair_projection(snapshot)
    e4 = projection["panels"]["e4"]
    assert e4 is not None
    assert e4["head_to_head_tier"] == "within-trial contrast"
    expected = [
        ("CT0700", "Anti-Alpha Antibodies", "A2", "A1", Decimal("33.333333333333")),
        ("CT0700", "Anti-Alpha Antibodies", "A4", "A3", Decimal("0")),
        ("CT0800", "Anti-Beta Antibodies", "A2", "A1", Decimal("12.5")),
        ("CT1000", "Anti-Alpha Antibodies", "A2", "A1", Decimal("-50")),
    ]
    observed = [
        (
            pair["trial_id"],
            pair["ada_target"],
            pair["biosimilar_arm"],
            pair["reference_arm"],
            pair["difference_pp"],
        )
        for pair in e4["head_to_head"]
    ]
    assert observed == expected
    # pair is lost or re-paired across references or targets.
    assert {pair["ada_target"] for pair in e4["head_to_head"]} == {
        "Anti-Alpha Antibodies",
        "Anti-Beta Antibodies",
    }
    assert all(pair["reference_id"] in {"PR_REF1", "PR_REF2"} for pair in e4["head_to_head"])


def test_e4_signed_differences_negative_zero_positive_and_exact_pairs() -> None:
    """Signed differences keep their sign; an absolute-value regression fails."""
    reference, biosimilar = pair_metadata()
    rows = [
        pair_row(
            1,
            "CT1100",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=1,
            n=8,
            start_date="2024-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            2,
            "CT1100",
            "A2",
            "PR_BIO",
            route="Subcutaneous",
            x=2,
            n=8,
            start_date="2024-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            3,
            "CT1200",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=2,
            n=4,
            start_date="2024-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            4,
            "CT1200",
            "A3",
            "PR_BIO",
            route="Subcutaneous",
            x=2,
            n=4,
            start_date="2024-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            5,
            "CT1300",
            "A1",
            "PR_REF",
            route="Subcutaneous",
            x=3,
            n=4,
            start_date="2024-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
        pair_row(
            6,
            "CT1300",
            "A2",
            "PR_BIO",
            route="Subcutaneous",
            x=1,
            n=4,
            start_date="2024-01-01",
            reference=reference,
            biosimilar=biosimilar,
        ),
    ]
    snapshot = pair_snapshot(select_timepoints(rows))
    _, _, projection = pair_projection(snapshot)
    e4 = projection["panels"]["e4"]
    assert e4 is not None
    expected = [
        ("CT1100", "A2", "A1", Decimal("12.5")),
        ("CT1200", "A3", "A1", Decimal("0")),
        ("CT1300", "A2", "A1", Decimal("-50")),
    ]
    observed = [
        (
            pair["trial_id"],
            pair["biosimilar_arm"],
            pair["reference_arm"],
            pair["difference_pp"],
        )
        for pair in e4["head_to_head"]
    ]
    assert observed == expected
    # The sign is carried by the exact difference: 2/4-2/4 is zero, and the
    # negative and positive pairs are not conflated by an absolute value.
    assert [pair["difference_pp"] for pair in e4["head_to_head"]] == [
        Decimal("12.5"),
        Decimal("0"),
        Decimal("-50"),
    ]


def test_e4_cross_product_caveat_covers_every_visible_comparison() -> None:
    """The FDA caveat covers multi-reference originator context in every mode."""
    ref1 = therapeutic_metadata("PR_REF1", biosimilar="No")
    bio1 = therapeutic_metadata("PR_BIO1", biosimilar="Yes", progeny="PR_REF1")
    ref2 = therapeutic_metadata("PR_REF2", biosimilar="No")
    bio2 = therapeutic_metadata("PR_BIO2", biosimilar="Yes", progeny="PR_REF2")

    def row(
        index: int,
        trial: str,
        arm: str,
        product: str,
        metadata: dict[str, str],
        start_date: str,
    ) -> ProjectedRow:
        return validated_row(
            index,
            "Pairmab",
            product,
            trial_id=trial,
            arm=arm,
            target="Anti-Pairmab Antibodies",
            route="Subcutaneous",
            start_date=start_date,
            x=1,
            n=20,
            therapeutic=metadata,
            clinical_extra={
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": f"NCT{int(trial[2:]):08d}",
            },
        )

    rows = [
        row(1, "CT0700", "A1", "PR_REF1", ref1, "2024-01-01"),
        row(2, "CT0700", "A2", "PR_BIO1", bio1, "2024-01-01"),
        row(3, "CT0700", "A3", "PR_REF2", ref2, "2024-01-01"),
        row(4, "CT0700", "A4", "PR_BIO2", bio2, "2024-01-01"),
        row(5, "CT0800", "A1", "PR_REF1", ref1, "2025-05-01"),
        row(6, "CT0900", "A1", "PR_REF2", ref2, "2025-06-01"),
    ]
    snapshot = pair_snapshot(select_timepoints(rows))
    _, _, projection = pair_projection(snapshot)
    e4 = projection["panels"]["e4"]
    assert e4 is not None
    assert e4["originator_only_tier"] == "descriptive across products"
    assert e4["head_to_head"] and len(e4["head_to_head"]) == 2

    caveat = "Differences in assay methods preclude meaningful comparisons."
    with served(snapshot) as controlled:
        originator = controlled.get("/therapeutics/pairmab?comparison=originator-only")
        filtered_both = controlled.get("/therapeutics/pairmab?comparison=both&year_from=2025")
    assert originator.status_code == 200
    assert filtered_both.status_code == 200

    originator_html = originator.text
    assert 'id="e4-mode" data-mode="originator-only"' in originator_html
    assert 'id="e4-originator-cohorts"' in originator_html
    assert 'data-product="PR_REF1"' in originator_html
    assert 'data-product="PR_REF2"' in originator_html
    originator_caveat = re.search(r'<p id="e4-caveat".*?</p>', originator_html, re.S)
    assert originator_caveat is not None and caveat in originator_caveat.group(0)

    filtered_html = filtered_both.text
    # The year filter empties head-to-head but keeps both originator rows.
    assert 'id="e4-head-to-head-empty"' in filtered_html
    assert 'id="e4-pairs"' not in filtered_html
    assert 'id="e4-originator-cohorts"' in filtered_html
    filtered_caveat = re.search(r'<p id="e4-caveat".*?</p>', filtered_html, re.S)
    assert filtered_caveat is not None and caveat in filtered_caveat.group(0)

    # Single-product control: one reference in originator context only.
    with served(pair_snapshot()) as controlled:
        control = controlled.get("/therapeutics/pairmab?comparison=originator-only")
    single_caveat = re.search(r'<p id="e4-caveat".*?</p>', control.text, re.S)
    assert single_caveat is not None
    single_projection = pair_projection(pair_snapshot(), [("comparison", "originator-only")])[2]
    assert single_projection["panels"]["e4"]["originator_only_tier"] == "within-product"
    assert caveat not in single_caveat.group(0)


def test_e4_modes_do_not_enable_a_successful_data_response() -> None:
    """An eligible E4 mode returns the complete response with its mode."""
    snapshot = pair_snapshot()
    with served(snapshot) as controlled:
        response = controlled.get("/therapeutics/pairmab/data?comparison=head-to-head")
    assert response.status_code == 200
    payload = response.json()
    assert_complete_success(payload, snapshot)
    assert payload["query"] == {"comparison": "head-to-head"}
    assert payload["state"] == "ready"
    assert payload["panels"]["e4"] is not None
    assert payload["panels"]["e4"]["mode"] == "head-to-head"
    assert payload["panels"]["e4"]["originator_only"] == []


# ---------------------------------------------------------------------------
# E8: published IDC aggregates (AC6)
# ---------------------------------------------------------------------------


def e8_row(
    gid: str = "G1",
    *,
    product_id: str = "PR_REF",
    inn: str = "Adalimumab",
    exposure: str = "Therapeutic Exposed",
    percent: str = "10",
    count: str = "100",
    **overrides: str,
) -> dict[str, str]:
    """One published E8 source row; every level defaults to the same group/value."""
    row: dict[str, str] = {
        "Therapeutic Assessed for ADA ID": product_id,
        "Therapeutic Assessed for ADA INN Name": inn,
        "Therapeutic Exposure Status": exposure,
    }
    for _, group_column, percent_column, count_column in PUBLISHED_LEVELS:
        row[group_column] = gid
        row[percent_column] = percent
        row[count_column] = count
    row.update(overrides)
    return row


def published_bytes(rows: list[dict[str, str]]) -> bytes:
    """Serialize synthetic E8 rows through the real required header."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(PUBLISHED_FIELDS)
    for row in rows:
        writer.writerow([row.get(field, "") for field in PUBLISHED_FIELDS])
    return buffer.getvalue().encode("utf-8")


def published_for(snapshot: Snapshot, rows: list[dict[str, str]]) -> PublishedAggregates:
    """Project synthetic E8 bytes with the production assignment and dedup rules."""
    return project_published_aggregates(snapshot, published_bytes(rows))


def e8_cohort_map(projection: dict) -> dict[str, tuple[object, object]]:
    """Map each published cohort group ID to its rendered (percent, n) pair."""
    groups = projection["panels"]["e8"]["groups"]
    return {
        group["group_id"]: (group["percent"], group["n"])
        for group in groups
        if group["level"] == "cohort"
    }


def test_e8_loader_verifies_digest_structure_and_source_version(tmp_path) -> None:
    """E8 rejects a wrong digest, absent file, bad header and mismatched version."""
    payload = published_bytes([e8_row(gid="G_LOAD")])
    (tmp_path / PUBLISHED_FILE).write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    snapshot = make_snapshot([make_row(1, "Adalimumab", "PR_REF")])

    loaded = load_published_aggregates(
        snapshot, tmp_path, expected_digests={PUBLISHED_FILE: digest}
    )
    assert [group.group_id for group in loaded.groups["Adalimumab"]] == ["G_LOAD"] * 4

    with pytest.raises(PublishedAggregatesError):
        load_published_aggregates(
            make_snapshot([make_row(1, "Adalimumab", "PR_REF")]),
            tmp_path,
            expected_digests={PUBLISHED_FILE: "0" * 64},
        )

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    recovered = make_snapshot([make_row(1, "Adalimumab", "PR_REF")])
    with pytest.raises(PublishedAggregatesError):
        load_published_aggregates(
            recovered,
            empty_dir,
            expected_digests={PUBLISHED_FILE: digest},
        )
    # A failed verification is not cached: fixing the file makes the next call work.
    (empty_dir / PUBLISHED_FILE).write_bytes(payload)
    recovered_result = load_published_aggregates(
        recovered, empty_dir, expected_digests={PUBLISHED_FILE: digest}
    )
    assert [group.group_id for group in recovered_result.groups["Adalimumab"]] == ["G_LOAD"] * 4

    bad_payload = b"no-required-headers\n1\n"
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    (bad_dir / PUBLISHED_FILE).write_bytes(bad_payload)
    with pytest.raises(PublishedAggregatesError):
        load_published_aggregates(
            make_snapshot([make_row(1, "Adalimumab", "PR_REF")]),
            bad_dir,
            expected_digests={PUBLISHED_FILE: hashlib.sha256(bad_payload).hexdigest()},
        )

    wrong_version = Snapshot(
        dataset_version="0.0.0",
        source_commit=PINNED_COMMIT,
        rows=(make_row(1, "Adalimumab", "PR_REF"),),
        controlled_values={},
        column_definitions={},
    )
    with pytest.raises(PublishedAggregatesError):
        load_published_aggregates(
            wrong_version, tmp_path, expected_digests={PUBLISHED_FILE: digest}
        )


def test_e8_assignment_is_product_first_with_shared_ids_and_exact_diagnostics() -> None:
    """Missing ID, unknown product and missing/disagreeing INN each count once."""
    snapshot = make_snapshot(
        [
            make_row(1, "Adalimumab", "PR_A"),
            make_row(2, "Adalimumab", "PR_SHARED"),
            make_row(3, "Beta", "PR_SHARED"),
        ]
    )
    rows = [
        e8_row("G_MISSING", product_id="", inn="Adalimumab"),
        e8_row("G_MISSING_BETA", product_id="", inn="Beta"),
        e8_row("G_UNKNOWN", product_id="PR_ZZZ", inn="Adalimumab"),
        e8_row("G_BLANK_INN", product_id="PR_A", inn=""),
        e8_row("G_DISAGREE", product_id="PR_A", inn="Beta"),
        e8_row("G_OK_A", product_id="PR_A", inn="Adalimumab"),
        e8_row("G_SHARED_BETA", product_id="PR_SHARED", inn="Beta"),
        e8_row("G_SHARED_BLANK", product_id="PR_SHARED", inn=""),
        e8_row("G_SHARED_A", product_id="PR_SHARED", inn="Adalimumab"),
    ]
    published = published_for(snapshot, rows)

    assert published.diagnostics == {
        "missing_product_id": 2,
        "unknown_product_id": 1,
        "missing_or_mismatched_inn": 3,
    }
    adalimumab = {group.group_id for group in published.groups["Adalimumab"]}
    beta = {group.group_id for group in published.groups["Beta"]}
    assert adalimumab == {"G_OK_A", "G_SHARED_A"}
    assert beta == {"G_SHARED_BETA"}
    assert {"G_MISSING", "G_UNKNOWN", "G_BLANK_INN", "G_DISAGREE", "G_SHARED_BLANK"}.isdisjoint(
        adalimumab | beta
    )


def test_e8_overlapping_faults_count_once_by_product_first_precedence() -> None:
    """A row with several faults counts once, under the first applicable rule."""
    snapshot = make_snapshot(
        [
            make_row(1, "Adalimumab", "PR_A"),
            make_row(2, "Beta", "PR_SHARED"),
            make_row(3, "Adalimumab", "PR_SHARED"),
        ]
    )
    rows = [
        # A missing product ID outranks an invalid INN on the same row.
        e8_row("R1", product_id="", inn=""),
        e8_row("R2", product_id="", inn="Unknown"),
        # An unknown product ID outranks an invalid INN on the same row.
        e8_row("R3", product_id="PR_ZZZ", inn=""),
        e8_row("R4", product_id="PR_ZZZ", inn="Unknown"),
        # A known product ID leaves only the missing/mismatched INN rule.
        e8_row("R5", product_id="PR_A", inn=""),
        e8_row("R6", product_id="PR_A", inn="Beta"),
        # Boundary whitespace trims to missing before anything else applies.
        e8_row("R7", product_id="   ", inn="   "),
        # One valid control row proves product-first assignment still happens.
        e8_row("R8", product_id="PR_A", inn="Adalimumab"),
    ]
    published = published_for(snapshot, rows)

    assert published.diagnostics == {
        "missing_product_id": 3,
        "unknown_product_id": 2,
        "missing_or_mismatched_inn": 2,
    }
    assert [
        (group.level, group.group_id, group.percent, group.n)
        for group in published.groups["Adalimumab"]
    ] == [
        ("cohort", "R8", 10.0, 100),
        ("trial", "R8", 10.0, 100),
        ("product", "R8", 10.0, 100),
        ("inn", "R8", 10.0, 100),
    ]
    assert set(published.groups) == {"Adalimumab"}


def test_e8_each_level_reads_its_own_source_columns() -> None:
    """Distinct IDs, percentages and denominators prove no level column swap."""
    snapshot = make_snapshot([make_row(1, "Adalimumab", "PR_REF")])
    row = e8_row(
        "G_DEFAULT_IGNORED",
        cohort_group_id="GC",
        cohort_ADA="11.5",
        N_at_max_ADA="101",
        trial_group_id="GT",
        trial_ADA="22.5",
        N_of_trial_ADA="202",
        PR_group_id="GP",
        PRID_ADA="33.5",
        N_of_PRID_ADA="303",
        INN_group_id="GI",
        INN_ADA="44.5",
        N_of_INN_ADA="404",
    )
    published = published_for(snapshot, [row])

    assert [
        (group.level, group.group_id, group.percent, group.n)
        for group in published.groups["Adalimumab"]
    ] == [
        ("cohort", "GC", 11.5, 101),
        ("trial", "GT", 22.5, 202),
        ("product", "GP", 33.5, 303),
        ("inn", "GI", 44.5, 404),
    ]


def test_e8_dedupes_levels_separates_exposures_and_gates_naive() -> None:
    """Repeated level rows collapse; naive groups appear only with baseline."""
    snapshot = make_snapshot([make_row(1, "Adalimumab", "PR_REF")])
    rows = [
        e8_row("GC1", percent="12.5", count="100"),
        e8_row("GC1", percent="12.5", count="100"),
        e8_row("GC2", exposure="Therapeutic Naive", percent="3", count="40"),
    ]
    published = published_for(snapshot, rows)
    entry = identity(snapshot).resolve_slug("adalimumab")
    assert entry is not None
    off = build_therapeutic_projection(
        entry, snapshot, parse_detail_query([], entry, snapshot), published
    )
    on = build_therapeutic_projection(
        entry,
        snapshot,
        parse_detail_query([("baseline", "1")], entry, snapshot),
        published,
    )

    off_groups = off["panels"]["e8"]["groups"]
    assert [(group["level"], group["exposure"], group["group_id"]) for group in off_groups] == [
        ("cohort", "exposed", "GC1"),
        ("trial", "exposed", "GC1"),
        ("product", "exposed", "GC1"),
        ("inn", "exposed", "GC1"),
    ]

    on_groups = on["panels"]["e8"]["groups"]
    assert len(on_groups) == 8
    assert len({(g["level"], g["group_id"], g["exposure"]) for g in on_groups}) == 8
    for level in ("cohort", "trial", "product", "inn"):
        level_groups = [group for group in on_groups if group["level"] == level]
        assert [group["exposure"] for group in level_groups] == ["exposed", "naive"]
        assert [group["group_id"] for group in level_groups] == ["GC1", "GC2"]
    assert e8_cohort_map(on)["GC1"] == (12.5, 100)
    assert e8_cohort_map(on)["GC2"] == (3.0, 40)


def test_e8_zero_blank_invalid_and_conflicting_cells_are_never_zero() -> None:
    """A zero stays zero; each blank, invalid or conflicting cell is independent."""
    snapshot = make_snapshot([make_row(1, "Adalimumab", "PR_REF")])
    rows = [
        e8_row("GC_ZERO", percent="0", count="40"),
        e8_row("GC_BLANK", percent="", count="100"),
        e8_row("GC_INVALID", percent="abc", count="100"),
        e8_row("GC_CONFLICT", percent="10", count="100"),
        e8_row("GC_CONFLICT", percent="20", count="100"),
        e8_row("GC_NBLANK", percent="22", count=""),
        e8_row("GC_NINVALID", percent="22", count="n/a"),
        e8_row("GC_NCONFLICT", percent="7.5", count="50"),
        e8_row("GC_NCONFLICT", percent="7.5", count="60"),
        e8_row("GC_PCONFLICT_KEEP_N", percent="10", count="100"),
        e8_row("GC_PCONFLICT_KEEP_N", percent="20", count="100"),
        e8_row("GC_PKEEP_NCONFLICT", percent="8", count="100"),
        e8_row("GC_PKEEP_NCONFLICT", percent="8", count="200"),
    ]
    published = published_for(snapshot, rows)
    entry = identity(snapshot).resolve_slug("adalimumab")
    assert entry is not None
    projection = build_therapeutic_projection(
        entry, snapshot, parse_detail_query([], entry, snapshot), published
    )
    cohorts = e8_cohort_map(projection)

    assert cohorts["GC_ZERO"] == (0.0, 40)
    # A blank or invalid percentage never erases a valid denominator.
    assert cohorts["GC_BLANK"] == (None, 100)
    assert cohorts["GC_INVALID"] == (None, 100)
    # A conflicting percentage never erases an identical valid denominator.
    assert cohorts["GC_CONFLICT"] == (None, 100)
    assert cohorts["GC_PCONFLICT_KEEP_N"] == (None, 100)
    # A blank, invalid or conflicting denominator never erases a valid percentage.
    assert cohorts["GC_NBLANK"] == (22.0, None)
    assert cohorts["GC_NINVALID"] == (22.0, None)
    assert cohorts["GC_NCONFLICT"] == (7.5, None)
    assert cohorts["GC_PKEEP_NCONFLICT"] == (8.0, None)


def test_e8_pinned_benralizumab_blank_percent_keeps_source_denominators() -> None:
    """The pinned naive cohorts keep 559/561/557 denominators with no percentage."""
    snapshot = make_snapshot([make_row(1, "Benralizumab", "PR_BEN")])
    rows = [
        e8_row(
            "PR_0062_Therapeutic Naive_CT0355_A1",
            product_id="PR_BEN",
            inn="Benralizumab",
            exposure="Therapeutic Naive",
            percent="",
            count="559",
        ),
        e8_row(
            "PR_0062_Therapeutic Naive_CT0355_A2",
            product_id="PR_BEN",
            inn="Benralizumab",
            exposure="Therapeutic Naive",
            percent="",
            count="561",
        ),
        e8_row(
            "PR_0062_Therapeutic Naive_CT0355_A3",
            product_id="PR_BEN",
            inn="Benralizumab",
            exposure="Therapeutic Naive",
            percent="",
            count="557",
        ),
    ]
    published = published_for(snapshot, rows)
    entry = identity(snapshot).resolve_slug("benralizumab")
    assert entry is not None
    projection = build_therapeutic_projection(
        entry,
        snapshot,
        parse_detail_query([("baseline", "1")], entry, snapshot),
        published,
    )
    cohorts = e8_cohort_map(projection)
    assert cohorts["PR_0062_Therapeutic Naive_CT0355_A1"] == (None, 559)
    assert cohorts["PR_0062_Therapeutic Naive_CT0355_A2"] == (None, 561)
    assert cohorts["PR_0062_Therapeutic Naive_CT0355_A3"] == (None, 557)


def test_e8_excluded_row_poisons_only_the_matching_level_group() -> None:
    """A rejected row sharing a level/group/exposure makes that group unavailable."""
    snapshot = make_snapshot(
        [
            make_row(1, "Adalimumab", "PR_REF"),
            make_row(2, "Adalimumab", "PR_KNOWN"),
        ]
    )
    clean = published_for(snapshot, [e8_row("GC_SHARED", percent="5", count="80")])
    poisoned = published_for(
        snapshot,
        [
            e8_row("GC_SHARED", percent="5", count="80"),
            e8_row(
                "GC_SHARED",
                product_id="PR_UNKNOWN",
                percent="99",
                count="999",
                trial_group_id="GC_UNRELATED_TRIAL",
                PR_group_id="GC_UNRELATED_PRODUCT",
                INN_group_id="GC_UNRELATED_INN",
            ),
        ],
    )

    entry = identity(snapshot).resolve_slug("adalimumab")
    assert entry is not None
    filters = parse_detail_query([], entry, snapshot)
    clean_projection = build_therapeutic_projection(entry, snapshot, filters, clean)
    poisoned_projection = build_therapeutic_projection(entry, snapshot, filters, poisoned)

    assert e8_cohort_map(clean_projection)["GC_SHARED"] == (5.0, 80)
    assert e8_cohort_map(poisoned_projection)["GC_SHARED"] == (None, None)
    trial_rows = {
        group["group_id"]: group
        for group in poisoned_projection["panels"]["e8"]["groups"]
        if group["level"] == "trial"
    }
    assert trial_rows["GC_SHARED"]["percent"] == 5.0
    assert "GC_UNRELATED_TRIAL" not in trial_rows


def test_e8_never_joins_on_row_id_so_different_row_ids_still_dedupe() -> None:
    """Different source row IDs with valid identity collapse to one source group."""
    snapshot = make_snapshot([make_row(1, "Adalimumab", "PR_REF")])
    fields = PUBLISHED_FIELDS + ("IDC Row identifier",)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(fields)
    for row_id in ("ROW_A", "ROW_B"):
        row = e8_row("GC_ROWID", percent="7.5", count="60")
        row["IDC Row identifier"] = row_id
        writer.writerow([row.get(field, "") for field in fields])
    published = project_published_aggregates(snapshot, buffer.getvalue().encode("utf-8"))

    assert published.diagnostics == {
        "missing_product_id": 0,
        "unknown_product_id": 0,
        "missing_or_mismatched_inn": 0,
    }
    groups = published.groups["Adalimumab"]
    assert [(group.level, group.group_id, group.percent, group.n) for group in groups] == [
        ("cohort", "GC_ROWID", 7.5, 60),
        ("trial", "GC_ROWID", 7.5, 60),
        ("product", "GC_ROWID", 7.5, 60),
        ("inn", "GC_ROWID", 7.5, 60),
    ]


def test_e8_failure_is_isolated_and_never_recomputes_e1_to_e7_or_kpi(tmp_path) -> None:
    """E1–E7 and the KPI line are byte-identical with and without E8."""
    snapshot = make_snapshot(evidence_rows())
    entry = identity(snapshot).resolve_slug("adalimumab")
    assert entry is not None
    filters = parse_detail_query([], entry, snapshot)

    payload = published_bytes([e8_row("GC_SRC", percent="99", count="7")])
    published = project_published_aggregates(snapshot, payload)
    without = build_therapeutic_projection(entry, snapshot, filters)
    with_e8 = build_therapeutic_projection(entry, snapshot, filters, published)

    for key in ("kpi", "e1", "e2", "e3", "e4", "e5", "e6", "e7"):
        assert with_e8["panels"][key] == without["panels"][key]
    assert without["panels"]["e8"] == {
        "state": "unavailable",
        "diagnostics": None,
        "groups": [],
    }
    assert with_e8["panels"]["e8"]["state"] == "ready"
    assert with_e8["panels"]["e8"]["diagnostics"] is not None
    assert e8_cohort_map(with_e8)["GC_SRC"] == (99.0, 7)

    filtered = build_therapeutic_projection(
        entry,
        snapshot,
        parse_detail_query([("route", "Intravenous")], entry, snapshot),
        published,
    )
    assert filtered["panels"]["e8"] == with_e8["panels"]["e8"]


@contextmanager
def served_e8_route(snapshot: Snapshot) -> Iterator[TestClient]:
    """Serve a controlled snapshot for a test that exercises the real E8 loader.

    Unlike `served`, this leaves `app._published_aggregates` in place so the
    production loader reads, digest-verifies and projects `IDA_DATA_DIR`'s E8
    input. No projection is injected and no loader is stubbed.
    """
    original = app_module._verified_v2_snapshot

    def snapshot_accessor() -> Snapshot:
        return snapshot

    app_module._verified_v2_snapshot = snapshot_accessor
    try:
        yield client
    finally:
        app_module._verified_v2_snapshot = original


def rendered_baseline(html: str) -> str:
    """Extract the KPI line and every rendered E1–E7 panel from a detail page.

    The slice ends exactly where the E8 disclosure begins, so conditional
    panels (for example a valid but absent E6) are compared as rendered.
    """
    return html[html.index('id="therapeutic-kpi"') : html.index('id="panel-e8"')]


def test_e8_route_is_closed_warning_first_and_shows_published_values(tmp_path, monkeypatch) -> None:
    """The native E8 details stay closed, warn before values and label naive."""
    snapshot = make_snapshot(evidence_rows())
    payload = published_bytes(
        [
            e8_row("GC_ROUTE", percent="12.5", count="100"),
            e8_row("GC_HEADLINE", percent="87.65", count="123"),
            e8_row("GN_ROUTE", exposure="Therapeutic Naive", percent="3", count="40"),
        ]
    )
    data_dir = tmp_path / "e8-route"
    data_dir.mkdir()
    (data_dir / PUBLISHED_FILE).write_bytes(payload)
    monkeypatch.setenv("IDA_DATA_DIR", str(data_dir))
    monkeypatch.setitem(idc_manifest.FILES, PUBLISHED_FILE, hashlib.sha256(payload).hexdigest())

    with served_e8_route(snapshot) as controlled:
        html = controlled.get("/therapeutics/adalimumab").text
        with_baseline = controlled.get("/therapeutics/adalimumab?baseline=1").text

    details_tag = re.search(r'<details id="panel-e8"[^>]*>', html)
    assert details_tag is not None
    assert " open" not in details_tag.group(0)
    segment = html[html.index('id="panel-e8"') : html.index('id="why-e8"')]
    warning = "Single aggregate values should not be used in isolation"
    assert warning in segment
    assert segment.index(warning) < segment.index("12.50%")
    assert "Published IDC aggregates unavailable" not in segment
    assert "Wilson" not in segment
    assert "Therapeutic-naive baseline (published)" not in segment
    assert "Published percent" in segment and "Source denominator" in segment
    assert 'id="e8-groups"' in segment
    assert 'id="panel-e7"' in html
    # A published aggregate never reaches the headline or any earlier panel.
    assert "87.65" not in html[: html.index('id="panel-e8"')]

    assert "Therapeutic-naive baseline (published)" in with_baseline
    assert "3.00%" in with_baseline


def test_e8_route_digest_verified_success_shows_published_values(tmp_path, monkeypatch) -> None:
    """The production loader serves verified published values on the real route."""
    snapshot = make_snapshot(evidence_rows())
    payload = published_bytes([e8_row("GC_SUCCESS", percent="12.5", count="100")])
    data_dir = tmp_path / "e8-success"
    data_dir.mkdir()
    (data_dir / PUBLISHED_FILE).write_bytes(payload)
    monkeypatch.setenv("IDA_DATA_DIR", str(data_dir))
    monkeypatch.setitem(idc_manifest.FILES, PUBLISHED_FILE, hashlib.sha256(payload).hexdigest())

    with served_e8_route(snapshot) as controlled:
        response = controlled.get("/therapeutics/adalimumab")

    assert response.status_code == 200
    html = response.text
    segment = html[html.index('id="panel-e8"') : html.index('id="why-e8"')]
    assert "Published IDC aggregates unavailable" not in segment
    assert 'id="e8-groups"' in segment
    assert "12.50%" in segment
    assert "GC_SUCCESS" in segment


def e5_e6_snapshot() -> Snapshot:
    """The Pairmab fixture with two indication categories for an eligible E5.

    `pair_rows` keeps one exact indication category, so E5 stays conditional and
    absent. This dedicated variant moves CT0200's four exposed cohorts to a
    second category without changing any derived field, so E5 renders alongside
    the existing E4/E6 comparisons.
    """
    rows = pair_rows()
    for row in rows:
        if row.source_index in {5, 6, 7, 8}:
            row.clinical["Disease Indication Category"] = "Healthy volunteers"
    return make_snapshot(rows)


def test_e8_route_corrupt_and_missing_bytes_keep_e1_to_e7_and_kpi(tmp_path, monkeypatch) -> None:
    """Digest-mismatched and absent E8 bytes show the E8 gap only, HTTP 200.

    The snapshot has an eligible E5 indication panel and an eligible E6
    comparison, so the rendered equality covers every E1–E7 panel rather than
    an empty conditional one.
    """
    snapshot = e5_e6_snapshot()
    entry = pair_entry(snapshot)
    unfiltered = build_therapeutic_projection(
        entry, snapshot, parse_detail_query([], entry, snapshot)
    )["panels"]
    assert unfiltered["e5"] is not None
    assert unfiltered["e6"] is not None
    payload = published_bytes(
        [e8_row("GC_SUCCESS", product_id="PR_REF", inn="Pairmab", percent="41.75", count="321")]
    )

    success_dir = tmp_path / "e8-success"
    success_dir.mkdir()
    (success_dir / PUBLISHED_FILE).write_bytes(payload)

    corrupt_dir = tmp_path / "e8-corrupt"
    corrupt_dir.mkdir()
    (corrupt_dir / PUBLISHED_FILE).write_bytes(payload[:-8] + b"tampered")

    missing_dir = tmp_path / "e8-missing"
    missing_dir.mkdir()

    monkeypatch.setitem(idc_manifest.FILES, PUBLISHED_FILE, hashlib.sha256(payload).hexdigest())

    responses: dict[str, str] = {}
    for name, directory in (
        ("success", success_dir),
        ("corrupt", corrupt_dir),
        ("missing", missing_dir),
    ):
        monkeypatch.setenv("IDA_DATA_DIR", str(directory))
        with served_e8_route(snapshot) as controlled:
            response = controlled.get("/therapeutics/pairmab")
        assert response.status_code == 200
        responses[name] = response.text

    success_baseline = rendered_baseline(responses["success"])
    success_segment = responses["success"][
        responses["success"].index('id="panel-e8"') : responses["success"].index('id="why-e8"')
    ]
    assert 'id="e8-groups"' in success_segment
    assert "41.75%" in success_segment
    assert "GC_SUCCESS" in success_segment
    assert "41.75%" not in success_baseline
    assert "GC_SUCCESS" not in success_baseline

    # Every rendered E1–E7 panel, including the eligible E5 indication panel and
    # the eligible E6 comparison, is present with its expected content in all
    # three paths.
    e5_segments: dict[str, str] = {}
    for name, html in responses.items():
        assert 'id="therapeutic-kpi"' in html, name
        for panel_id in ("panel-e1", "panel-e2", "panel-e3", "panel-e4"):
            assert f'id="{panel_id}"' in html, name
        assert 'id="panel-e5"' in html, name
        e5_segment = html[html.index('id="panel-e5"') : html.index('id="panel-e6"')]
        e5_segments[name] = e5_segment
        assert 'id="e5-categories"' in e5_segment, name
        assert 'data-category-label="Healthy volunteers"' in e5_segment, name
        assert 'data-category-label="Cancer and neoplasms"' in e5_segment, name
        assert e5_segment.count('class="e5-group"') == 2, name
        assert e5_segment.count('class="e5-row"') == 11, name
        assert 'data-category-key="Healthy volunteers"' in e5_segment, name
        assert 'data-cohorts="4"' in e5_segment, name
        assert 'data-category-key="Cancer and neoplasms"' in e5_segment, name
        assert 'data-cohorts="7"' in e5_segment, name

        assert 'id="panel-e6"' in html, name
        assert 'id="e7-cohorts"' in html, name
        e6_segment = html[html.index('id="panel-e6"') : html.index('id="panel-e7"')]
        assert 'id="e6-contrasts"' in e6_segment, name
        assert 'data-trial-id="CT0100"' in e6_segment, name
        assert 'data-sc="1,2"' in e6_segment, name
        assert 'data-iv="3,4"' in e6_segment, name
        assert "2 / 20" in e6_segment, name
        assert "3 / 9" in e6_segment, name
        assert 'data-label="SC median (%)"' in e6_segment, name
        assert 'class="e6-difference"' in e6_segment, name

    # The rendered E5 indication panel is identical in success and both failures.
    assert e5_segments["success"] == e5_segments["corrupt"] == e5_segments["missing"]

    for failure in ("corrupt", "missing"):
        html = responses[failure]
        # Only the E8 gap is shown; the page and every other panel stay intact.
        segment = html[html.index('id="panel-e8"') : html.index('id="why-e8"')]
        assert "Published IDC aggregates unavailable" in segment
        assert 'id="e8-groups"' not in segment
        assert "41.75%" not in segment
        assert "GC_SUCCESS" not in segment
        assert rendered_baseline(html) == success_baseline, failure


# --- Additive AC7/AC8 coverage (self-contained; no shared fixture changes) ---

WIRE_PANEL_KEYS = {
    "kpi",
    "e1",
    "e2",
    "e3",
    "e4",
    "e5",
    "e6",
    "e7",
    "e8",
    "controls",
}


def wire_refs(payload: dict) -> list[int]:
    """Collect every reference the frozen payload mentions, in wire order."""
    panels = payload["panels"]
    refs = [*panels["kpi"]["exposed"], *panels["kpi"]["naive"]]
    for trial in panels["e2"]["trials"]:
        for cohort in trial["cohorts"]:
            refs.append(cohort["selected"])
            refs.extend(cohort["timepoints"])
    refs.extend(panels["e3"]["exposed"]["observations"])
    refs.extend(panels["e3"]["naive"]["observations"])
    if panels["e4"] is not None:
        for pair in panels["e4"]["head_to_head"]:
            refs.extend((pair["biosimilar"], pair["reference"]))
        refs.extend(panels["e4"]["originator_only"])
    if panels["e5"] is not None:
        for category in panels["e5"]["categories"]:
            refs.extend(category["observations"])
    if panels["e6"] is not None:
        for contrast in panels["e6"]["contrasts"]:
            refs.extend(contrast["sc"])
            refs.extend(contrast["iv"])
    refs.extend(panels["e7"]["cohorts"])
    for entry in payload["focus"]["entries"]:
        refs.extend(entry["observations"])
    return refs


def assert_complete_success(payload: dict, snapshot) -> None:
    """Assert the complete frozen schema, types and reference closure."""
    assert set(payload) == {
        "view_version",
        "dataset_version",
        "slug",
        "query",
        "state",
        "observations",
        "panels",
        "focus",
    }
    assert payload["view_version"] == 1
    assert payload["dataset_version"] == snapshot.dataset_version
    assert set(payload["panels"]) == WIRE_PANEL_KEYS
    assert payload["state"] in {"ready", "empty"}
    assert isinstance(payload["query"], dict)
    assert all(
        isinstance(key, str) and isinstance(value, str) for key, value in payload["query"].items()
    )
    assert set(payload["panels"]["kpi"]) == {
        "trials",
        "exposed_cohorts",
        "patients_analyzed",
        "naive_cohorts",
        "exposed",
        "naive",
    }
    e1 = payload["panels"]["e1"]
    assert set(e1) == {"inn", "inn_labels", "products", "case_variants"}, set(e1)
    assert "trade_names" not in e1
    for product in e1["products"]:
        assert "product_id" in product and "trade_names" in product
        assert isinstance(product["trade_names"], list)
    fields = [variant["field"] for variant in e1["case_variants"]]
    assert fields == sorted(fields)
    for variant in e1["case_variants"]:
        assert set(variant) == {"field", "values"}
        assert isinstance(variant["values"], list) and variant["values"]
    if payload["panels"]["e4"] is not None:
        assert set(payload["panels"]["e4"]) == {
            "mode",
            "head_to_head_tier",
            "originator_only_tier",
            "head_to_head",
            "originator_only",
        }
    assert set(payload["focus"]) == {"selected", "entries"}
    indexes = [observation["source_index"] for observation in payload["observations"]]
    assert indexes == sorted(set(indexes))
    available = set(indexes)
    assert set(wire_refs(payload)) <= available
    for observation in payload["observations"]:
        assert set(observation) >= {
            "source_index",
            "cohort_key",
            "exposure",
            "wilson95_pct",
            "small",
            "nab",
            "ada_titer",
            "nab_titer",
            "hypersensitivity",
            "pk_impact",
            "efficacy_impact",
        }
    entries = payload["focus"]["entries"]
    order = ["trial", "product", "indication", "route", "year"]
    assert [(order.index(e["kind"]), e["value"]) for e in entries] == sorted(
        (order.index(e["kind"]), e["value"]) for e in entries
    )
    for entry in entries:
        assert entry["observations"] == sorted(set(entry["observations"]))
        assert entry["kind"] != "year" or entry["value"] != "~missing"


@pytest.mark.parametrize(
    ("query", "fields"),
    [
        ("focus_kind=trial", ["focus_value"]),
        ("focus_value=P0001", ["focus_kind"]),
        ("focus_kind=&focus_value=", ["focus_kind", "focus_value"]),
        ("focus_kind=nonsense&focus_value=x", ["focus_kind"]),
        ("focus_kind=trial&focus_value=CT0001&focus_kind=trial", ["focus_kind"]),
        ("focus_kind=year&focus_value=2020..2019", ["focus_value"]),
        ("focus_kind=year&focus_value=1899..2020", ["focus_value"]),
        ("focus_kind=year&focus_value=2020-2021", ["focus_value"]),
        ("focus_kind=product&focus_value=PR_0003&focus_value=PR_0004", ["focus_value"]),
        ("focus_kind=product&focus_value=not-a-product", ["focus_value"]),
        ("focus_kind=product&focus_value=pr_0003", ["focus_value"]),
        ("focus_kind=trial&focus_value=ct0001", ["focus_value"]),
        ("focus_kind=trial&focus_value=CT9999", ["focus_value"]),
    ],
)
def test_invalid_focus_pairs_are_422_with_field_names_only(query: str, fields: list[str]) -> None:
    """Half pairs, unknown/wrong-case values and bad ranges name only the fields."""
    with served(make_snapshot(catalogue_rows())) as controlled:
        response = controlled.get(f"/therapeutics/adalimumab/data?{query}")
    assert response.status_code == 422
    assert response.json() == {"error": "invalid_filters", "fields": fields}
    assert "not-a-product" not in response.text
    assert "nonsense" not in response.text


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("trial", "CT0001"),
        ("product", "PR_0003"),
        ("indication", "Inflammation"),
        ("route", "Intravenous"),
        ("year", "2019..2021"),
        ("year", "2020..2020"),
    ],
)
def test_valid_focus_pairs_preserve_membership_and_never_raise_r11(kind: str, value: str) -> None:
    """Valid focus echoes its pair and leaves panels, totals and R11 state alone."""
    snapshot = make_snapshot(catalogue_rows())
    with served(snapshot) as controlled:
        plain = controlled.get("/therapeutics/adalimumab/data")
        focused = controlled.get(
            f"/therapeutics/adalimumab/data?focus_kind={kind}&focus_value={value}"
        )
    assert plain.status_code == 200 and focused.status_code == 200
    baseline, payload = plain.json(), focused.json()
    assert_complete_success(payload, snapshot)
    assert payload["focus"]["selected"] == {"kind": kind, "value": value}
    assert payload["panels"] == baseline["panels"]
    assert payload["observations"] == baseline["observations"]
    assert payload["state"] == baseline["state"]
    assert payload["query"] == baseline["query"] == {}
    if kind == "year":
        assert any(item["kind"] == "year" for item in payload["focus"]["entries"])
        return
    entry = next(
        item
        for item in payload["focus"]["entries"]
        if item["kind"] == kind and item["value"] == value
    )
    assert entry["observations"] == sorted(set(entry["observations"]))
    assert set(entry["observations"]) <= {o["source_index"] for o in payload["observations"]}


def test_focus_entries_use_current_membership_and_keep_other_kinds_empty() -> None:
    """A product filter empties the nonmatching product and year memberships."""
    with served(make_snapshot(catalogue_rows())) as controlled:
        response = controlled.get("/therapeutics/adalimumab/data?product=PR_0003")
    payload = response.json()
    entries = {
        (entry["kind"], entry["value"]): entry["observations"]
        for entry in payload["focus"]["entries"]
    }
    assert entries[("product", "PR_0003")]
    assert entries[("product", "PR_0004")] == []
    # Year entries cover only known years of the current cohorts.
    assert ("year", "2019") not in entries
    assert entries[("year", "2020")]
    assert payload["state"] == "ready"
    # A valid focus key outside the current view is accepted with no membership.
    with served(make_snapshot(catalogue_rows())) as controlled:
        outside = controlled.get(
            "/therapeutics/adalimumab/data?product=PR_0003&focus_kind=product&focus_value=PR_0004"
        )
    assert outside.status_code == 200
    assert outside.json()["focus"]["selected"] == {"kind": "product", "value": "PR_0004"}
    assert (
        next(
            entry
            for entry in outside.json()["focus"]["entries"]
            if entry["kind"] == "product" and entry["value"] == "PR_0004"
        )["observations"]
        == []
    )


def test_native_focus_round_trips_without_changing_filters_or_canonical_query() -> None:
    """The no-script focus form renders, round-trips and is never canonical state."""
    with served(make_snapshot(catalogue_rows())) as controlled:
        page = controlled.get(
            "/therapeutics/adalimumab?year_from=2019&focus_kind=product&focus_value=PR_0003"
        )
        redirected = controlled.get(
            "/therapeutics/adalimumab?product=&year_from=2019"
            "&focus_kind=product&focus_value=PR_0003"
        )
        invalid = controlled.get("/therapeutics/adalimumab?focus_kind=product&focus_value=pr_0003")
    assert page.status_code == 200
    html = page.text
    assert 'id="linked-focus"' in html
    assert 'id="focus-product"' in html
    assert 'id="focus-year"' in html
    assert "Focus: product = PR_0003" in html
    assert 'name="year_from" value="2019"' in html
    # Focus is preserved across the canonical redirect, filters untouched.
    assert redirected.status_code == 200
    location = str(redirected.history[0].headers["location"])
    assert "year_from=2019" in location
    assert "focus_kind=product" in location and "focus_value=PR_0003" in location
    assert "product=" not in location
    # An invalid focus token is the named-field 422 recovery, not a page.
    assert invalid.status_code == 422
    assert 'data-invalid-field="focus_value"' in invalid.text
    assert "pr_0003" not in invalid.text


def test_native_focus_marks_constituent_references_without_scripting(
    catalogue_client: TestClient,
) -> None:
    """A directly loaded focus token marks native rows from their refs, no JS."""
    page = catalogue_client.get("/therapeutics/adalimumab?focus_kind=product&focus_value=PR_0003")
    assert page.status_code == 200
    html = page.text
    assert re.search(
        r'id="therapeutic-kpi"[^>]*data-therapeutics-focus-match="(true|partial|none)"', html
    )
    rows = re.findall(r'<tr class="cohort-row"[^>]*>', html)
    assert rows
    assert any('data-therapeutics-focus-match="true"' in row for row in rows)
    # Rows whose constituent cohorts are not members stay readable, merely dimmed.
    assert any('data-therapeutics-focus-match="none"' in row for row in rows)
    # The statistic itself does not change with the focus token.
    plain = catalogue_client.get("/therapeutics/adalimumab")
    pattern = r'id="kpi-exposed-cohorts" data-value="([^"]*)"'
    assert re.search(pattern, html).group(1) == re.search(pattern, plain.text).group(1)


def test_native_focus_offers_and_marks_an_actual_multi_year_range(
    catalogue_client: TestClient,
) -> None:
    """The native control offers a real range and marks only its members."""
    plain = catalogue_client.get("/therapeutics/adalimumab")
    years = sorted(set(re.findall(r'<option value="(\d{4})\.\.\1"', plain.text)))
    if len(years) < 2:
        return
    token = f"{years[0]}..{years[-1]}"
    page = catalogue_client.get(f"/therapeutics/adalimumab?focus_kind=year&focus_value={token}")
    assert page.status_code == 200
    assert f"Focus: year = {token}" in page.text
    assert re.search(rf'<option value="{re.escape(token)}"', page.text)
    assert 'data-therapeutics-focus-match="true"' in page.text


def test_native_focus_selects_only_the_exact_product_and_year_option_token() -> None:
    """Two genuine selectable products never share a prefix-based selection.

    `PR_1` and `PR_10` coexist for one assessed INN; a `PR_10` focus must mark
    exactly that option and never `PR_1`. Year focus keeps the existing
    `YYYY..YYYY` option tokens, so a single year and a distinct range each mark
    only their own exact option.
    """
    rows = [
        make_row(1, "Adalimumab", "PR_1", "HUMIRA", start_date="2019-01-01"),
        make_row(2, "Adalimumab", "PR_10", "Hyrimoz", start_date="2021-01-01"),
    ]

    def option_selection(html: str, select_id: str) -> dict[str, bool]:
        select = re.search(rf'<select id="{select_id}"[^>]*>(.*?)</select>', html, re.S)
        assert select is not None
        options = re.findall(r'<option value="([^"]*)"([^>]*)>', select.group(1))
        return {value: " selected" in attributes for value, attributes in options}

    with served(make_snapshot(rows)) as controlled:
        baseline = controlled.get("/therapeutics/adalimumab")
        pr_10 = controlled.get("/therapeutics/adalimumab?focus_kind=product&focus_value=PR_10")
        pr_1 = controlled.get("/therapeutics/adalimumab?focus_kind=product&focus_value=PR_1")
        single_year = controlled.get(
            "/therapeutics/adalimumab?focus_kind=year&focus_value=2019..2019"
        )
        year_range = controlled.get(
            "/therapeutics/adalimumab?focus_kind=year&focus_value=2019..2021"
        )

    assert baseline.status_code == 200
    assert pr_10.status_code == 200
    assert pr_1.status_code == 200
    assert single_year.status_code == 200
    assert year_range.status_code == 200

    # Both products are genuine selectable options before any focus is applied.
    baseline_product = option_selection(baseline.text, "focus-value-product")
    assert {"PR_1", "PR_10"} <= set(baseline_product)
    assert not any(baseline_product.values())

    # The exact product token is marked, and only it; a second selected
    # attribute would let the browser silently choose the wrong product.
    focused_product = option_selection(pr_10.text, "focus-value-product")
    assert {"PR_1", "PR_10"} <= set(focused_product)
    assert [value for value, selected in focused_product.items() if selected] == ["PR_10"]
    assert focused_product["PR_1"] is False

    complementary = option_selection(pr_1.text, "focus-value-product")
    assert [value for value, selected in complementary.items() if selected] == ["PR_1"]
    assert complementary["PR_10"] is False

    # Year focus compares the encoded option value, not a prefix of it.
    single_year_options = option_selection(single_year.text, "focus-value-year")
    assert single_year_options.get("2019..2019") is True
    assert single_year_options.get("2021..2021") is False
    assert single_year_options.get("2019..2021") is False

    range_options = option_selection(year_range.text, "focus-value-year")
    assert range_options.get("2019..2021") is True
    assert range_options.get("2019..2019") is False
    assert range_options.get("2021..2021") is False


def test_native_focus_marks_e4_arms_and_e6_contrast_constituents() -> None:
    """Every composite mark is judged by its own constituent references, no JS.

    A product focus covers exactly one arm of each pair, so the pair row is a
    partial membership while the matching arm span is a full member and the
    other arm span a nonmember. The E6 contrast row carries the union of its
    SC and IV arms as its own references.
    """
    snapshot = pair_snapshot()
    with served(snapshot) as controlled:
        page = controlled.get("/therapeutics/pairmab?focus_kind=product&focus_value=PR_BIO")
    assert page.status_code == 200
    html = page.text

    biosimilar_spans = re.findall(r'<span class="e4-product" data-product-id="PR_BIO"[^>]*>', html)
    reference_spans = re.findall(r'<span class="e4-product" data-product-id="PR_REF"[^>]*>', html)
    assert biosimilar_spans and reference_spans
    for span in biosimilar_spans:
        assert 'data-focus-refs="' in span
        assert 'data-therapeutics-focus-match="true"' in span
    for span in reference_spans:
        assert 'data-focus-refs="' in span
        assert 'data-therapeutics-focus-match="none"' in span

    pair_rows = re.findall(r'<tr class="e4-pair-row"[^>]*>', html)
    assert pair_rows
    for row in pair_rows:
        assert 'data-therapeutics-focus-match="partial"' in row

    contrast_rows = re.findall(r'<tr class="e6-contrast-row"[^>]*>', html)
    assert contrast_rows
    for row in contrast_rows:
        refs = re.search(r'data-focus-refs="([^"]*)"', row)
        assert refs is not None and refs.group(1)
        sc = re.search(r'data-sc="([^"]*)"', row).group(1)
        iv = re.search(r'data-iv="([^"]*)"', row).group(1)
        expected = [part for part in (sc + "," + iv).split(",") if part]
        assert refs.group(1).split(",") == expected

    # Each E6 arm is its own mark: the biosimilar arm is a full member and the
    # reference arm a nonmember, judged by its own constituent reference.
    e6_arms = re.findall(r'<span class="e6-arm"[^>]*>', html)
    assert e6_arms
    arm_states: set[str] = set()
    for span in e6_arms:
        assert 'data-focus-refs="' in span
        state = re.search(r'data-therapeutics-focus-match="(true|partial|none)"', span)
        assert state is not None, span
        arm_states.add(state.group(1))
    assert {"true", "none"} <= arm_states

    # The E4 arm spans carry their own reference too, so trial/route/year focus
    # reaches the composite row through its arms.
    e4_arms = re.findall(r'<span class="e4-arm-id"[^>]*>', html)
    assert e4_arms
    for span in e4_arms:
        assert 'data-focus-refs="' in span
        assert re.search(r'data-therapeutics-focus-match="(true|partial|none)"', span)


def test_kpi_marks_exposed_and_naive_partitions_from_their_own_references() -> None:
    """The exposed and naive KPI figures are separate marks, no JS."""
    snapshot = make_snapshot(
        [
            make_row(
                1,
                "Separated",
                "PR_A",
                "Brand A",
                trial_id="CT_A",
                indication="Indication A",
                exposure="exposed",
                x=1,
                n=10,
            ),
            make_row(
                2,
                "Separated",
                "PR_B",
                "Brand B",
                trial_id="CT_B",
                indication="Indication B",
                exposure="naive",
                x=2,
                n=20,
            ),
        ]
    )
    with served(snapshot) as controlled:
        exposed_page = controlled.get(
            "/therapeutics/separated?baseline=1&focus_kind=indication&focus_value=Indication%20A"
        ).text
        naive_page = controlled.get(
            "/therapeutics/separated?baseline=1&focus_kind=indication&focus_value=Indication%20B"
        ).text

    def state(html: str, element_id: str) -> str:
        match = re.search(rf'id="{element_id}"[^>]*data-therapeutics-focus-match="(\w+)"', html)
        assert match is not None, (element_id, html)
        return match.group(1)

    # An exposed-only focus lights the exposed figures and never the naive one.
    assert state(exposed_page, "kpi-trials") == "true"
    assert state(exposed_page, "kpi-exposed-cohorts") == "true"
    assert state(exposed_page, "kpi-patients-analyzed") == "true"
    assert state(exposed_page, "kpi-naive-cohorts") == "none"
    assert state(exposed_page, "therapeutic-kpi") == "partial"

    # A naive-only focus lights only the naive figure.
    assert state(naive_page, "kpi-trials") == "none"
    assert state(naive_page, "kpi-exposed-cohorts") == "none"
    assert state(naive_page, "kpi-patients-analyzed") == "none"
    assert state(naive_page, "kpi-naive-cohorts") == "true"
    assert state(naive_page, "therapeutic-kpi") == "partial"


def test_native_no_op_post_is_204_and_a_change_is_a_canonical_303() -> None:
    """An unchanged native Apply answers 204; a committed change answers 303."""
    snapshot = pair_snapshot()
    with served(snapshot) as controlled:
        default_html = controlled.get("/therapeutics/pairmab").text
        assert 'name="applied"' in default_html
        unchanged = controlled.post(
            "/therapeutics/pairmab",
            data={
                "comparison": "both",
                "product": "",
                "indication": "",
                "route": "",
                "year_from": "",
                "year_to": "",
                "applied": "",
            },
            follow_redirects=False,
        )
        filtered_html = controlled.get("/therapeutics/pairmab?comparison=head-to-head").text
        assert 'name="applied" value="comparison=head-to-head"' in filtered_html
        filtered = controlled.post(
            "/therapeutics/pairmab",
            data={"comparison": "head-to-head", "applied": "comparison=head-to-head"},
            follow_redirects=False,
        )
        changed = controlled.post(
            "/therapeutics/pairmab",
            data={"comparison": "originator-only", "applied": "comparison=head-to-head"},
            follow_redirects=False,
        )
        blank_fields = controlled.get("/therapeutics/pairmab?product=", follow_redirects=False)
    assert unchanged.status_code == 204
    assert "location" not in unchanged.headers
    assert filtered.status_code == 204
    assert changed.status_code == 303
    assert changed.headers["location"] == "/therapeutics/pairmab?comparison=originator-only"
    # A direct GET still canonicalises blank fields as before.
    assert blank_fields.status_code == 303
    assert blank_fields.headers["location"] == "/therapeutics/pairmab"


def test_native_repeated_focus_activation_clears_the_token() -> None:
    """Submitting the focus token the page was rendered from clears it."""
    snapshot = pair_snapshot()
    with served(snapshot) as controlled:
        first = controlled.post(
            "/therapeutics/pairmab",
            data={"focus_kind": "trial", "focus_value": "CT0100", "applied": ""},
            follow_redirects=False,
        )
        focused = controlled.get("/therapeutics/pairmab?focus_kind=trial&focus_value=CT0100").text
        repeated = controlled.post(
            "/therapeutics/pairmab",
            data={
                "focus_kind": "trial",
                "focus_value": "CT0100",
                "focus_applied_kind": "trial",
                "focus_applied_value": "CT0100",
                "applied": "",
            },
            follow_redirects=False,
        )
        changed = controlled.post(
            "/therapeutics/pairmab",
            data={
                "focus_kind": "trial",
                "focus_value": "CT0200",
                "focus_applied_kind": "trial",
                "focus_applied_value": "CT0100",
                "applied": "",
            },
            follow_redirects=False,
        )
    assert first.status_code == 303
    assert first.headers["location"] == "/therapeutics/pairmab?focus_kind=trial&focus_value=CT0100"
    assert 'name="focus_applied_kind" value="trial"' in focused
    assert 'name="focus_applied_value" value="CT0100"' in focused
    assert repeated.status_code == 303
    assert repeated.headers["location"] == "/therapeutics/pairmab"
    assert changed.status_code == 303
    assert changed.headers["location"] == (
        "/therapeutics/pairmab?focus_kind=trial&focus_value=CT0200"
    )


# ---------------------------------------------------------------------------
# Slice 6 rework: named table-context focus controls and chart-detail region
# ---------------------------------------------------------------------------


def test_table_context_focus_controls_are_named_in_every_applicable_panel() -> None:
    """Each applicable table carries its own labelled focus controls, no script."""
    with served(pair_snapshot()) as controlled:
        page = controlled.get("/therapeutics/pairmab")
        assert page.status_code == 200
        html = page.text

    for scope in ("e2", "e3", "e4", "e5", "e6", "e7"):
        # A conditional panel (E4/E5/E6) only exists when the view has data for
        # it; every rendered panel carries its own controls.
        if f'id="panel-{scope}"' not in html:
            assert scope in {"e4", "e5", "e6"}
            continue
        marker = f'data-focus-scope="{scope}"'
        assert marker in html, scope
        block = html.split(marker, 1)[1].split("</div>", 1)[0]
        assert f'aria-label="Focus controls for the {scope} table"' in html
        # Named controls cover the represented dimensions with real inputs.
        for kind in ("trial", "product", "year"):
            assert f'id="focus-{scope}-{kind}"' in block, (scope, kind)
            form = block.split(f'id="focus-{scope}-{kind}"', 1)[1].split("</form>", 1)[0]
            assert 'name="focus_kind"' in form
            assert 'name="focus_value"' in form
            assert f'for="focus-{scope}-value-{kind}"' in form
            assert "Apply" in form
            assert 'name="applied"' in form
        # A genuine inclusive year range, not only single-year endpoints.
        assert re.search(r'<option value="\d{4}\.\.\d{4}"', block), scope


def test_table_context_focus_controls_preserve_the_active_filters(
    catalogue_client: TestClient,
) -> None:
    """A table-context focus form round-trips the active canonical filters."""
    page = catalogue_client.get("/therapeutics/adalimumab?year_from=2019")
    assert page.status_code == 200
    scope = page.text.split('data-focus-scope="e2"', 1)[1].split("</div>", 1)[0]
    assert 'name="year_from" value="2019"' in scope
    assert 'name="applied" value="year_from=2019"' in scope


def test_chart_detail_region_is_enhanced_only_and_starts_closed() -> None:
    """The disclosure surface exists for the entry but is closed without data."""
    with served(pair_snapshot()) as controlled:
        html = controlled.get("/therapeutics/pairmab").text
    assert 'id="chart-detail"' in html
    assert 'id="chart-detail-body"' in html
    assert 'id="chart-detail-close"' in html
    assert 'id="chart-detail-source"' in html
    assert re.search(r'<div id="chart-detail"[^>]*hidden', html)
    # The native tables remain the complete fallback in the same document.
    assert 'id="panel-e4"' in html and 'id="e7-cohorts"' in html


# ---------------------------------------------------------------------------
# Slice 6a: semantics that moved out of browser recovery stay producer
# obligations; these cases assert the real HTTP projection independently.
# ---------------------------------------------------------------------------


def test_producer_e6_route_membership_and_matched_trials_are_exact() -> None:
    """E6 SC/IV references and the matched-trial count match an independent recount."""
    snapshot = pair_snapshot()
    with served(snapshot) as controlled:
        payload = controlled.get("/therapeutics/pairmab/data").json()
    observations = {item["source_index"]: item for item in payload["observations"]}
    e6 = payload["panels"]["e6"]
    assert e6 is not None
    expected = independent_route_contrasts(list(snapshot.rows), list(snapshot.rows))
    assert [contrast["trial_id"] for contrast in e6["contrasts"]] == [
        contrast["trial_id"] for contrast in expected
    ]
    # The count is the distinct trials that actually contribute a contrast, not
    # every trial in the view.
    assert e6["matched_trials"] == len({contrast["trial_id"] for contrast in expected})
    for got, want in zip(e6["contrasts"], expected, strict=True):
        assert got["sc"] == want["sc"]
        assert got["iv"] == want["iv"]
        assert not set(got["sc"]) & set(got["iv"])
        for ref in got["sc"]:
            assert observations[ref]["route"] == "Subcutaneous"
        for ref in got["iv"]:
            assert observations[ref]["route"] == "Intravenous"


def test_producer_reset_and_chip_hrefs_stay_on_this_detail_page(
    catalogue_client: TestClient,
) -> None:
    """The producer's Reset and chip destinations are this detail's canonical paths."""
    response = catalogue_client.get("/therapeutics/adalimumab/data?product=PR_0003")
    assert response.status_code == 200, response.text
    payload = response.json()
    controls = payload["panels"]["controls"]
    assert controls["reset_href"] == "/therapeutics/adalimumab"
    assert controls["chips"]
    for chip in controls["chips"]:
        assert chip["remove_href"].startswith("/therapeutics/adalimumab")
        assert "example" not in chip["remove_href"]
    # A noncanonical safe destination is never emitted for another detail page.
    assert "/therapeutics/beta" not in controls["reset_href"]


def test_producer_e2_timepoints_stay_inside_their_own_cohort() -> None:
    """Every E2 timepoint ref resolves to the same cohort as its selected row."""
    snapshot = pair_snapshot()
    with served(snapshot) as controlled:
        payload = controlled.get("/therapeutics/pairmab/data").json()
    observations = {item["source_index"]: item for item in payload["observations"]}
    assert payload["panels"]["e2"]["trials"]
    for trial in payload["panels"]["e2"]["trials"]:
        for cohort in trial["cohorts"]:
            selected = observations[cohort["selected"]]
            key = tuple(selected["cohort_key"])
            assert cohort["selected"] in cohort["timepoints"]
            for ref in cohort["timepoints"]:
                assert tuple(observations[ref]["cohort_key"]) == key


def test_producer_focus_references_match_exactly_their_selected_rows() -> None:
    """Focus memberships are recomputed from the payload, including an empty product key."""
    rows = [
        validated_row(
            1, "Focusmab", "", trial_id="CT9001", arm="A1", target="Anti-Focusmab Antibodies"
        ),
        validated_row(
            2, "Focusmab", "", trial_id="CT9002", arm="A2", target="Anti-Focusmab Antibodies"
        ),
        validated_row(3, "Focusmab", "PR_F", trade_name="FOCUS", trial_id="CT9001", arm="A3"),
    ]
    snapshot = make_snapshot(select_timepoints(rows))
    with served(snapshot) as controlled:
        payload = controlled.get("/therapeutics/focusmab/data").json()
    observations = {item["source_index"]: item for item in payload["observations"]}
    selected = {ref for ref in payload["panels"]["e7"]["cohorts"]}
    assert selected
    trial_of = {}
    for trial in payload["panels"]["e2"]["trials"]:
        for cohort in trial["cohorts"]:
            trial_of[cohort["selected"]] = trial["trial_id"]
    for entry in payload["focus"]["entries"]:
        kind, value = entry["kind"], entry["value"]
        if kind == "trial":
            expected = sorted(ref for ref in selected if trial_of[ref] == value)
        elif kind == "product":
            expected = sorted(
                ref for ref in selected if (observations[ref]["product_id"] or "") == value
            )
        elif kind == "indication":
            expected = sorted(ref for ref in selected if observations[ref]["indication"] == value)
        elif kind == "route":
            expected = sorted(ref for ref in selected if observations[ref]["route"] == value)
        else:
            expected = sorted(ref for ref in selected if observations[ref]["start_year"] == value)
        assert entry["observations"] == expected, (kind, value)
    empty = [
        entry
        for entry in payload["focus"]["entries"]
        if entry["kind"] == "product" and entry["value"] == ""
    ]
    assert len(empty) == 1
    assert empty[0]["observations"] == [1, 2]


# ---------------------------------------------------------------------------
# Slice 6a rework (owner option 1, comment 259): independent producer checks
# with dedicated test-local inputs and literal expectations, one per property
# that moved out of the browser. Expectations are constants, never derived
# from the response under test.
# ---------------------------------------------------------------------------


def test_producer_e6_route_identities_are_exact_on_dedicated_rows() -> None:
    """E6 contrasts are exactly the SC and IV constitutents of one trial."""
    rows = select_timepoints(
        [
            validated_row(
                1, "Routemab", "PR_R1", trial_id="CT5000", arm="A1", route="Subcutaneous"
            ),
            validated_row(2, "Routemab", "PR_R1", trial_id="CT5000", arm="A2", route="Intravenous"),
            validated_row(
                3, "Routemab", "PR_R1", trial_id="CT5001", arm="A1", route="Subcutaneous"
            ),
        ]
    )
    with served(make_snapshot(rows)) as controlled:
        payload = controlled.get("/therapeutics/routemab/data").json()
    e6 = payload["panels"]["e6"]
    assert e6 is not None
    assert e6["matched_trials"] == 1
    assert e6["contrasts"] == [
        {
            "trial_id": "CT5000",
            "inn": "Routemab",
            "ada_target": "Anti-Testmab Antibodies",
            "sc": [1],
            "iv": [2],
            "sc_median_pct": 5.0,
            "iv_median_pct": 5.0,
            "difference_pp": 0.0,
            "all_arms_small": False,
        }
    ]


def test_producer_e2_timepoint_membership_is_exact_and_cohort_owned() -> None:
    """E2 keeps every original timepoint of a cohort and nothing else."""
    rows = select_timepoints(
        [
            validated_row(
                1,
                "Timemab",
                "PR_T",
                trial_id="CT6000",
                arm="A1",
                x=5,
                start_date="2019-01-01",
            ),
            validated_row(
                2,
                "Timemab",
                "PR_T",
                trial_id="CT6000",
                arm="A1",
                x=9,
                start_date="2020-01-01",
            ),
            validated_row(
                3,
                "Timemab",
                "PR_T",
                trial_id="CT6000",
                arm="A2",
                start_date="2020-01-01",
            ),
        ]
    )
    with served(make_snapshot(rows)) as controlled:
        payload = controlled.get("/therapeutics/timemab/data").json()
    e2 = payload["panels"]["e2"]
    assert len(e2["trials"]) == 1
    trial = e2["trials"][0]
    assert trial["trial_id"] == "CT6000"
    memberships = [(cohort["selected"], cohort["timepoints"]) for cohort in trial["cohorts"]]
    assert memberships == [(2, [1, 2]), (3, [3])]
    observations = {item["source_index"]: item for item in payload["observations"]}
    assert observations[1]["cohort_key"] == ["CT6000", "A1", "Anti-Testmab Antibodies"]
    assert observations[3]["cohort_key"] == ["CT6000", "A2", "Anti-Testmab Antibodies"]


def test_producer_focus_entries_are_exact_complete_and_membership_owned() -> None:
    """Every focus kind lists exactly the selected rows with its own value."""
    rows = select_timepoints(
        [
            validated_row(
                1,
                "Focusmab",
                "PR_F1",
                trial_id="CT7000",
                arm="A1",
                indication="Indication X",
                route="Subcutaneous",
                start_date="2019-05-01",
            ),
            validated_row(
                2,
                "Focusmab",
                "PR_F2",
                trial_id="CT7001",
                arm="A1",
                indication="Indication Y",
                route="Intravenous",
                start_date="2020-05-01",
            ),
            validated_row(
                3,
                "Focusmab",
                "",
                trial_id="CT7000",
                arm="A2",
                indication="Indication X",
                route="Subcutaneous",
                start_date="2019-05-01",
            ),
        ]
    )
    with served(make_snapshot(rows)) as controlled:
        payload = controlled.get("/therapeutics/focusmab/data").json()
    entries = [
        (entry["kind"], entry["value"], entry["observations"])
        for entry in payload["focus"]["entries"]
    ]
    assert entries == [
        ("trial", "CT7000", [1, 3]),
        ("trial", "CT7001", [2]),
        ("product", "", [3]),
        ("product", "PR_F1", [1]),
        ("product", "PR_F2", [2]),
        ("indication", "Indication X", [1, 3]),
        ("indication", "Indication Y", [2]),
        ("route", "Intravenous", [2]),
        ("route", "Subcutaneous", [1, 3]),
        ("year", "2019", [1, 3]),
        ("year", "2020", [2]),
    ]


def test_producer_reset_and_chip_removal_urls_are_exact_with_mode() -> None:
    """Reset and each chip removal keep the other nondefault filters and mode."""
    with served(pair_snapshot()) as controlled:
        payload = controlled.get(
            "/therapeutics/pairmab/data"
            "?product=PR_REF&route=Subcutaneous&year_from=2020&year_to=2020"
            "&comparison=originator-only"
        ).json()
    controls = payload["panels"]["controls"]
    assert controls["reset_href"] == "/therapeutics/pairmab"
    removals = {chip["key"]: chip["remove_href"] for chip in controls["chips"]}
    assert removals == {
        "product": "/therapeutics/pairmab?route=Subcutaneous&year_from=2020&year_to=2020"
        "&comparison=originator-only",
        "route": "/therapeutics/pairmab?product=PR_REF&year_from=2020&year_to=2020"
        "&comparison=originator-only",
        "year": (
            "/therapeutics/pairmab?product=PR_REF&route=Subcutaneous&comparison=originator-only"
        ),
    }


# ---------------------------------------------------------------------------
# Slice 6a additive evidence (owner work order, comment 262 findings 1, 3):
# raw source rows projected by the real producer, with literal expectations.
# Existing tests above are unchanged; these controls are independent and do not
# reuse the shared `pair_snapshot()` or any response-derived expectation.
# ---------------------------------------------------------------------------

_RAW_CONTROLLED_FIELDS = ["Table", "Column Header", "Allowed Value", "Value Order"]
_RAW_VARIABLES_FIELDS = ["Table", "Column Header", "Explanation"]


def _raw_csv_bytes(fields: list[str], records: list[dict[str, str]]) -> bytes:
    """Encode complete source records under an exact field header."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(fields)
    for record in records:
        writer.writerow([record.get(field, "") for field in fields])
    return buffer.getvalue().encode("utf-8")


def _raw_therapeutic(
    product_id: str, *, biosimilar: str = "No", progeny: str = ""
) -> dict[str, str]:
    """One complete therapeutics source row under the frozen allowlist."""
    from ida.data_v2 import THERAPEUTIC_FIELDS

    values = dict.fromkeys(THERAPEUTIC_FIELDS, "")
    values.update(
        {
            "Therapeutic ID": product_id,
            "Protein Modality": "Protein",
            "Labelled as Biosimilar?": biosimilar,
            "Progeny of": progeny,
        }
    )
    return values


def _raw_clinical(
    index: int,
    inn: str,
    product_id: str,
    *,
    trial: str,
    arm: str,
    x: int = 5,
    n: int = 100,
    route: str = "Subcutaneous",
    target: str = "Anti-Testmab Antibodies",
    exposure: str = "Therapeutic Exposed",
    start: str = "2020-01-01",
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """One complete clinical source row; only the input cells are set."""
    values = dict.fromkeys(CLINICAL_FIELDS, "")
    values.update(
        {
            "Trial ID": trial,
            "Molecule Assessed for ADA INN Name": inn,
            "Therapeutic Assessed for ADA Trade name": f"{inn} brand",
            "Therapeutic Assessed for ADA ID": product_id,
            "IDC Row identifier": f"{trial}_{arm}_{index:03d}",
            "Immunogenicity testing": target,
            "Therapeutic Exposure Status": exposure,
            "Disease Indication Category": "Cancer and neoplasms",
            "Therapeutic Route of Administration": route,
            "Trial Start Date": start,
            "Number of Patients analyzed for ADA": str(n),
            "Number of ADA+ patients": str(x),
        }
    )
    if extra:
        values.update(extra)
    return values


def _raw_source_snapshot(tmp_path, clinical, therapeutic) -> Snapshot:
    """Write raw source CSVs and project them with the real `load_snapshot`."""
    from ida.data_v2 import THERAPEUTIC_FIELDS, load_snapshot
    from ida.idc_manifest import V2_RUNTIME_FILES

    payloads = {
        "clinical_trials.csv": _raw_csv_bytes(CLINICAL_FIELDS, clinical),
        "therapeutics.csv": _raw_csv_bytes(THERAPEUTIC_FIELDS, therapeutic),
        "controlled_language.csv": _raw_csv_bytes(
            _RAW_CONTROLLED_FIELDS,
            [
                {
                    "Table": "clinical_trials",
                    "Column Header": "Trial ID",
                    "Allowed Value": "CT0001",
                    "Value Order": "1",
                }
            ],
        ),
        "variables_explained.csv": _raw_csv_bytes(
            _RAW_VARIABLES_FIELDS,
            [
                {
                    "Table": "clinical_trials",
                    "Column Header": "Trial ID",
                    "Explanation": "Trial identifier.",
                }
            ],
        ),
    }
    for name, payload in payloads.items():
        (tmp_path / name).write_bytes(payload)
    digests = {
        name: hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }
    return load_snapshot(tmp_path, expected_digests=digests)


def test_producer_nab_source_rows_keep_the_derived_not_reported_state(tmp_path) -> None:
    """x=12 over n=10 is parsed independently and stays `not_reported` visibly."""
    clinical = [
        _raw_clinical(
            1,
            "Nabm",
            "PR_N",
            trial="CT1300",
            arm="A1",
            x=5,
            n=100,
            extra={
                "Number of patients analyzed for nADA": "10",
                "Number of patients with nADAs": "12",
            },
        )
    ]
    snapshot = _raw_source_snapshot(tmp_path, clinical, [_raw_therapeutic("PR_N")])
    with served(snapshot) as controlled:
        payload = controlled.get("/therapeutics/nabm/data").json()
        html = controlled.get("/therapeutics/nabm").text
    assert payload["observations"][0]["nab"] == {
        "state": "not_reported",
        "x": 12,
        "n": 10,
        "source_pct": None,
        "detection_text": None,
    }
    assert 'data-nab-state="not_reported"' in html
    assert 'data-nab-x="12"' in html and 'data-nab-n="10"' in html
    assert "nADA-positive 12" in html and "nADA analyzed 10" in html
    assert "12 / 10" not in html


def test_producer_e6_multi_contrast_counts_distinct_matched_trials(tmp_path) -> None:
    """Two contrasts in one trial and one in another give two matched trials."""
    clinical = [
        _raw_clinical(
            1,
            "Multim",
            "PR_M1",
            trial="CT5100",
            arm="A1",
            route="Subcutaneous",
            x=5,
            target="Anti-Multim Antibodies",
        ),
        _raw_clinical(
            2,
            "Multim",
            "PR_M1",
            trial="CT5100",
            arm="A2",
            route="Intravenous",
            x=15,
            target="Anti-Multim Antibodies",
        ),
        _raw_clinical(
            3,
            "Multim",
            "PR_M1",
            trial="CT5100",
            arm="A3",
            route="Subcutaneous",
            x=25,
            target="Anti-Second Antibodies",
        ),
        _raw_clinical(
            4,
            "Multim",
            "PR_M1",
            trial="CT5100",
            arm="A4",
            route="Intravenous",
            x=35,
            target="Anti-Second Antibodies",
        ),
        _raw_clinical(
            5,
            "Multim",
            "PR_M1",
            trial="CT5101",
            arm="A1",
            route="Subcutaneous",
            x=10,
            target="Anti-Multim Antibodies",
        ),
        _raw_clinical(
            6,
            "Multim",
            "PR_M1",
            trial="CT5101",
            arm="A2",
            route="Intravenous",
            x=20,
            target="Anti-Multim Antibodies",
        ),
    ]
    snapshot = _raw_source_snapshot(tmp_path, clinical, [_raw_therapeutic("PR_M1")])
    with served(snapshot) as controlled:
        payload = controlled.get("/therapeutics/multim/data").json()
    e6 = payload["panels"]["e6"]
    assert e6["tier"] == "within-trial contrast"
    assert e6["matched_trials"] == 2
    assert e6["contrasts"] == [
        {
            "trial_id": "CT5100",
            "inn": "Multim",
            "ada_target": "Anti-Multim Antibodies",
            "sc": [1],
            "iv": [2],
            "sc_median_pct": 5.0,
            "iv_median_pct": 15.0,
            "difference_pp": -10.0,
            "all_arms_small": False,
        },
        {
            "trial_id": "CT5100",
            "inn": "Multim",
            "ada_target": "Anti-Second Antibodies",
            "sc": [3],
            "iv": [4],
            "sc_median_pct": 25.0,
            "iv_median_pct": 35.0,
            "difference_pp": -10.0,
            "all_arms_small": False,
        },
        {
            "trial_id": "CT5101",
            "inn": "Multim",
            "ada_target": "Anti-Multim Antibodies",
            "sc": [5],
            "iv": [6],
            "sc_median_pct": 10.0,
            "iv_median_pct": 20.0,
            "difference_pp": -10.0,
            "all_arms_small": False,
        },
    ]


def test_producer_e2_distinct_source_timepoints_and_competing_cohorts(tmp_path) -> None:
    """Two real timepoint descriptions stay owned by one cohort, trial and partition."""
    clinical = [
        _raw_clinical(
            1,
            "Timem",
            "PR_T",
            trial="CT6100",
            arm="A1",
            x=5,
            n=50,
            extra={"Trial Arm Timepoint Description": "Day 30"},
        ),
        _raw_clinical(
            2,
            "Timem",
            "PR_T",
            trial="CT6100",
            arm="A1",
            x=9,
            n=50,
            extra={"Trial Arm Timepoint Description": "Day 90"},
        ),
        _raw_clinical(
            3,
            "Timem",
            "PR_T",
            trial="CT6100",
            arm="A1",
            x=2,
            n=40,
            exposure="Therapeutic Naive",
            extra={"Trial Arm Timepoint Description": "Day 90"},
        ),
        _raw_clinical(
            4,
            "Timem",
            "PR_T",
            trial="CT6101",
            arm="A1",
            x=3,
            n=30,
            start="2021-01-01",
            extra={"Trial Arm Timepoint Description": "Baseline"},
        ),
    ]
    snapshot = _raw_source_snapshot(tmp_path, clinical, [_raw_therapeutic("PR_T")])
    with served(snapshot) as controlled:
        payload = controlled.get("/therapeutics/timem/data?baseline=1").json()
    observations = {item["source_index"]: item for item in payload["observations"]}
    assert observations[1]["timepoint_text"] == "Day 30"
    assert observations[2]["timepoint_text"] == "Day 90"
    assert observations[3]["timepoint_text"] == "Day 90"
    assert observations[4]["timepoint_text"] == "Baseline"
    assert observations[2]["cohort_key"] == ["CT6100", "A1", "Anti-Testmab Antibodies"]
    assert observations[3]["cohort_key"] == observations[2]["cohort_key"]
    assert (observations[2]["exposure"], observations[3]["exposure"]) == ("exposed", "naive")
    assert observations[4]["cohort_key"] == ["CT6101", "A1", "Anti-Testmab Antibodies"]
    trials = payload["panels"]["e2"]["trials"]
    assert [(trial["trial_id"], trial["year"]) for trial in trials] == [
        ("CT6100", "2020"),
        ("CT6101", "2021"),
    ]
    assert trials[0]["cohorts"] == [
        {"selected": 2, "timepoints": [1, 2]},
        {"selected": 3, "timepoints": [3]},
    ]
    assert trials[1]["cohorts"] == [{"selected": 4, "timepoints": [4]}]


def test_producer_reset_and_chip_urls_on_dedicated_source_rows(tmp_path) -> None:
    """Reset and each chip keep the other nondefault filters and the mode."""
    clinical = [
        _raw_clinical(1, "Urlm", "PR_ORIG", trial="CT1200", arm="A1", x=5),
        _raw_clinical(2, "Urlm", "PR_BIO", trial="CT1200", arm="A2", route="Intravenous", x=15),
        _raw_clinical(3, "Urlm", "PR_ORIG", trial="CT1201", arm="A1", x=9, start="2019-01-01"),
        _raw_clinical(
            4,
            "Urlm",
            "PR_BIO",
            trial="CT1202",
            arm="A1",
            route="Intravenous",
            x=7,
            start="2021-01-01",
        ),
    ]
    snapshot = _raw_source_snapshot(
        tmp_path,
        clinical,
        [
            _raw_therapeutic("PR_ORIG"),
            _raw_therapeutic("PR_BIO", biosimilar="Yes", progeny="PR_ORIG"),
        ],
    )
    with served(snapshot) as controlled:
        payload = controlled.get(
            "/therapeutics/urlm/data"
            "?product=PR_ORIG&route=Subcutaneous&year_from=2020&year_to=2020"
            "&comparison=originator-only"
        ).json()
    controls = payload["panels"]["controls"]
    assert controls["reset_href"] == "/therapeutics/urlm"
    assert [(chip["key"], chip["remove_href"]) for chip in controls["chips"]] == [
        (
            "product",
            "/therapeutics/urlm?route=Subcutaneous&year_from=2020&year_to=2020"
            "&comparison=originator-only",
        ),
        (
            "route",
            "/therapeutics/urlm?product=PR_ORIG&year_from=2020&year_to=2020"
            "&comparison=originator-only",
        ),
        (
            "year",
            "/therapeutics/urlm?product=PR_ORIG&route=Subcutaneous&comparison=originator-only",
        ),
    ]


# ---------------------------------------------------------------------------
# Spec 005 revision 3, slice 6b: the general inclusive year-range helper
# ---------------------------------------------------------------------------


def _year_range_rows() -> list[ProjectedRow]:
    """Three cohorts whose source years are 2010, 2020 and 2030."""
    return [
        make_row(1, "Yearmab", "PR_Y", "Year brand", trial_id="CT2010", start_date="2010-01-01"),
        make_row(2, "Yearmab", "PR_Y", "Year brand", trial_id="CT2020", start_date="2020-01-01"),
        make_row(3, "Yearmab", "PR_Y", "Year brand", trial_id="CT2030", start_date="2030-01-01"),
    ]


def test_native_general_year_range_helper_feeds_the_focus_validation() -> None:
    """The native range helper becomes one frozen year focus pair."""
    with served(make_snapshot(_year_range_rows())) as controlled:
        response = controlled.post(
            "/therapeutics/yearmab",
            data={
                "focus_kind": "year",
                "focus_year_from": "2015",
                "focus_year_to": "2025",
                "applied": "",
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert "focus_kind=year" in location
        assert "focus_value=2015..2025" in location
        page = controlled.get(location)
    assert page.status_code == 200
    html = page.text
    # The general entry sits beside the unchanged labelled year picker.
    assert 'id="focus-year-range"' in html
    assert 'id="focus-range-from"' in html
    assert 'id="focus-range-to"' in html
    assert 'id="focus-year"' in html
    assert '<option value="2010..2020"' in html
    assert "Focus: year = 2015..2025" in html
    # Only the 2020 cohort is a member of the inclusive range.
    for ref, state in {"1": "none", "2": "true", "3": "none"}.items():
        assert re.search(rf'data-ref="{ref}"[^>]*data-therapeutics-focus-match="{state}"', html), (
            ref,
            state,
        )
    assert not re.search(r'data-ref="1"[^>]*data-therapeutics-focus-match="true"', html)


def test_native_general_year_range_helper_preserves_the_active_filters() -> None:
    """The range helper never leaks into the canonical scientific filters."""
    with served(make_snapshot(_year_range_rows())) as controlled:
        response = controlled.post(
            "/therapeutics/yearmab",
            data={
                "focus_kind": "year",
                "focus_year_from": "2015",
                "focus_year_to": "2025",
                "year_from": "2000",
                "applied": "year_from=2000",
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert "year_from=2000" in location
        assert "focus_year_from" not in location and "focus_year_to" not in location
        assert "focus_value=2015..2025" in location
        page = controlled.get(location)
    assert page.status_code == 200
    assert 'name="year_from" value="2000"' in page.text
    assert "Focus: year = 2015..2025" in page.text


def test_native_general_year_range_helper_rejects_invalid_ranges() -> None:
    """Malformed helper pairs reach the same named-field 422 as a bad token."""
    with served(make_snapshot(_year_range_rows())) as controlled:
        reversed_range = controlled.post(
            "/therapeutics/yearmab",
            data={"focus_kind": "year", "focus_year_from": "2025", "focus_year_to": "2015"},
        )
        short_years = controlled.post(
            "/therapeutics/yearmab",
            data={"focus_kind": "year", "focus_year_from": "15", "focus_year_to": "25"},
        )
        missing_bound = controlled.post(
            "/therapeutics/yearmab",
            data={"focus_kind": "year", "focus_year_from": "2015", "focus_year_to": ""},
        )
    for response in (reversed_range, short_years, missing_bound):
        assert response.status_code == 422
        assert 'data-invalid-field="focus_value"' in response.text
        assert "focus_year_from" not in response.text
        assert "2015" not in response.text


def _year_range_mode_rows() -> list[ProjectedRow]:
    """Two products per trial so a non-default comparison mode is applicable."""
    originator = {
        "Therapeutic ID": "PR_ORIG",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "No",
        "Progeny of": "",
    }
    biosimilar = {
        "Therapeutic ID": "PR_BIO",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "Yes",
        "Progeny of": "PR_ORIG",
    }
    rows: list[ProjectedRow] = []
    for offset, (trial, year) in enumerate(
        (("CT2010", "2010"), ("CT2020", "2020"), ("CT2030", "2030"))
    ):
        for arm, product, therapeutic, x in (
            ("A1", "PR_ORIG", originator, 5),
            ("A2", "PR_BIO", biosimilar, 2),
        ):
            rows.append(
                make_row(
                    2 * offset + (1 if arm == "A1" else 2),
                    "Yearmab",
                    product,
                    "Year brand",
                    trial_id=trial,
                    arm=arm,
                    x=x,
                    n=20,
                    start_date=f"{year}-01-01",
                    therapeutic=therapeutic,
                )
            )
    return rows


def test_detail_get_keeps_the_public_grammar_free_of_range_helper_fields() -> None:
    """A detail GET carrying a native range helper field is an unknown field."""
    with served(make_snapshot(_year_range_rows())) as controlled:
        for query, fields in (
            ("focus_year_from=2015", ["focus_year_from"]),
            ("focus_year_to=2025", ["focus_year_to"]),
            (
                "focus_kind=year&focus_year_from=2015&focus_year_to=2025",
                ["focus_year_from", "focus_year_to"],
            ),
            (
                "focus_value=2015..2025&focus_year_from=2015&focus_year_to=2025",
                ["focus_year_from", "focus_year_to"],
            ),
        ):
            html = controlled.get(f"/therapeutics/yearmab?{query}")
            assert html.status_code == 422, query
            for field in fields:
                assert f'data-invalid-field="{field}"' in html.text, (query, field)
            assert "2015" not in html.text and "2025" not in html.text, query
            data = controlled.get(f"/therapeutics/yearmab/data?{query}")
            assert data.status_code == 422, query
            assert data.json() == {"error": "invalid_filters", "fields": fields}, query
            assert "2015" not in data.text and "2025" not in data.text, query


def test_detail_get_still_rejects_repeated_and_missing_focus_fields_alone() -> None:
    """The unchanged frozen focus grammar keeps its named-field 422s."""
    with served(make_snapshot(_year_range_rows())) as controlled:
        repeated = controlled.get(
            "/therapeutics/yearmab?focus_kind=year&focus_value=2015..2025&focus_value=2020..2020"
        )
        missing = controlled.get("/therapeutics/yearmab?focus_kind=year")
        empty = controlled.get("/therapeutics/yearmab?focus_kind=year&focus_value=")
    assert repeated.status_code == 422
    assert 'data-invalid-field="focus_value"' in repeated.text
    assert "2015..2025" not in repeated.text
    for response in (missing, empty):
        assert response.status_code == 422
        assert 'data-invalid-field="focus_value"' in response.text


def test_native_range_post_rejects_repeated_or_conflicting_helper_input() -> None:
    """Ambiguous helper transport is rejected by name, never silently overridden."""
    with served(make_snapshot(_year_range_rows())) as controlled:
        literal_pair = controlled.post(
            "/therapeutics/yearmab",
            data={
                "focus_kind": "year",
                "focus_value": "2015..2025",
                "focus_year_from": "2015",
                "focus_year_to": "2025",
            },
        )
        other_kind = controlled.post(
            "/therapeutics/yearmab",
            data={
                "focus_kind": "trial",
                "focus_year_from": "2015",
                "focus_year_to": "2025",
            },
        )
        repeated = controlled.post(
            "/therapeutics/yearmab",
            content=(
                "focus_kind=year&focus_year_from=2015&focus_year_from=2016&focus_year_to=2025"
            ),
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
    assert literal_pair.status_code == 422
    assert 'data-invalid-field="focus_kind"' in literal_pair.text
    assert 'data-invalid-field="focus_value"' in literal_pair.text
    assert "2015" not in literal_pair.text and "2025" not in literal_pair.text
    assert other_kind.status_code == 422
    assert 'data-invalid-field="focus_kind"' in other_kind.text
    assert repeated.status_code == 422
    assert 'data-invalid-field="focus_year_from"' in repeated.text
    assert "2016" not in repeated.text


def test_native_range_post_keeps_filters_and_mode_without_helper_keys() -> None:
    """A real 2015..2025 submission lands on a canonical share URL."""
    with served(make_snapshot(_year_range_mode_rows())) as controlled:
        response = controlled.post(
            "/therapeutics/yearmab",
            data={
                "focus_kind": "year",
                "focus_year_from": "2015",
                "focus_year_to": "2025",
                "year_from": "2000",
                "comparison": "originator-only",
                "applied": "year_from=2000&comparison=originator-only",
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert location == (
            "/therapeutics/yearmab?year_from=2000&comparison=originator-only"
            "&focus_kind=year&focus_value=2015..2025"
        )
        assert "focus_year_from" not in location and "focus_year_to" not in location
        page = controlled.get(location)
    assert page.status_code == 200
    html = page.text
    assert "Focus: year = 2015..2025" in html
    assert 'name="focus_applied_kind" value="year"' in html
    assert 'name="focus_applied_value" value="2015..2025"' in html
    assert 'name="year_from" value="2000"' in html
    assert (
        'id="filter-comparison-originator-only" name="comparison" '
        'value="originator-only" checked' in html
    )
    # Only the two 2020 cohorts (source rows 3 and 4) belong to 2015..2025.
    for ref in ("1", "2", "5", "6"):
        assert not re.search(rf'data-ref="{ref}"[^>]*data-therapeutics-focus-match="true"', html), (
            ref
        )
    for ref in ("3", "4"):
        assert re.search(rf'data-ref="{ref}"[^>]*data-therapeutics-focus-match="true"', html), ref


# ---------------------------------------------------------------------------
# Slice 6b additions-only evidence (owner work order, comment 274 finding 2):
# the exact combined repeated-focus/helper query from review comment 271, on
# both public routes, as two independent regressions. Existing tests above are
# read-only controls and are not modified.
# ---------------------------------------------------------------------------

_COMBINED_FOCUS_HELPER_QUERY = (
    "focus_kind=year&focus_value=2015..2025&focus_value=2020..2020"
    "&focus_year_from=2015&focus_year_to=2025"
)


def test_combined_repeated_focus_and_range_helper_query_is_422_on_html() -> None:
    """The exact mixed GET is rejected by the HTML route, never a 200 page."""
    with served(make_snapshot(_year_range_rows())) as controlled:
        response = controlled.get(f"/therapeutics/yearmab?{_COMBINED_FOCUS_HELPER_QUERY}")
    assert response.status_code == 422
    for field in ("focus_year_from", "focus_year_to"):
        assert f'data-invalid-field="{field}"' in response.text, field
    assert 'data-invalid-field="focus_value"' not in response.text
    # Neither repeated focus token nor helper value is echoed back.
    assert "2015..2025" not in response.text
    assert "2020..2020" not in response.text
    assert "2015" not in response.text and "2025" not in response.text


def test_combined_repeated_focus_and_range_helper_query_is_422_on_json() -> None:
    """The exact mixed GET is rejected by the JSON route with named fields."""
    with served(make_snapshot(_year_range_rows())) as controlled:
        response = controlled.get(f"/therapeutics/yearmab/data?{_COMBINED_FOCUS_HELPER_QUERY}")
    assert response.status_code == 422
    assert response.json() == {
        "error": "invalid_filters",
        "fields": ["focus_year_from", "focus_year_to"],
    }
    assert "2015..2025" not in response.text
    assert "2020..2020" not in response.text
    assert "2015" not in response.text and "2025" not in response.text


# ---------------------------------------------------------------------------
# Slice 6 AC8 additions-only evidence (owner work order, comment 342): the
# native POST transport names are unknown keys on both public GET routes.
# The frozen public grammar and the JSON route already reject them; the HTML
# route must reject them identically, without redirecting or clearing focus.
# Existing tests above are read-only controls and are not modified.
# ---------------------------------------------------------------------------

_TRANSPORT_GET_SCENARIOS = (
    # (query, offending field names, raw values that must never be echoed)
    ("unknown=value", ["unknown"], ["value"]),
    ("applied=value", ["applied"], ["value"]),
    ("focus_applied_kind=trial", ["focus_applied_kind"], ["trial"]),
    ("focus_applied_value=CT0001", ["focus_applied_value"], ["CT0001"]),
    ("applied=&applied=again", ["applied"], ["again"]),
    (
        "focus_kind=trial&focus_value=CT0001&focus_applied_kind=trial&focus_applied_value=CT0001",
        ["focus_applied_kind", "focus_applied_value"],
        ["trial", "CT0001"],
    ),
)

_HTML_INVALID_FIELD = re.compile(r'data-invalid-field="([^"]+)"')


@pytest.mark.parametrize(("query", "fields", "raw_values"), _TRANSPORT_GET_SCENARIOS)
def test_transport_query_keys_are_unknown_on_both_native_get_routes(
    query: str, fields: list[str], raw_values: list[str]
) -> None:
    """A GET carrying a POST transport name is the named-field 422 on both routes."""
    with served(make_snapshot(catalogue_rows())) as controlled:
        html = controlled.get(f"/therapeutics/adalimumab?{query}", follow_redirects=False)
        data = controlled.get(f"/therapeutics/adalimumab/data?{query}", follow_redirects=False)
    # HTML: the recovery page, never a rendered detail page and never a redirect.
    assert html.status_code == 422, query
    assert html.history == [], query
    assert "location" not in html.headers, query
    assert 'id="therapeutic-reset"' in html.text, query
    assert 'href="/therapeutics/adalimumab"' in html.text, query
    assert sorted(_HTML_INVALID_FIELD.findall(html.text)) == sorted(fields), query
    # JSON: the unchanged typed error body.
    assert data.status_code == 422, query
    assert data.history == [], query
    assert data.json() == {"error": "invalid_filters", "fields": fields}, query
    # Neither route echoes a raw submitted value.
    for raw in raw_values:
        assert raw not in html.text, (query, raw)
        assert raw not in data.text, (query, raw)


def test_absent_transport_keys_keep_the_native_get_baseline() -> None:
    """An empty query and a valid linked-focus pair still render both GET routes."""
    with served(make_snapshot(catalogue_rows())) as controlled:
        empty_html = controlled.get("/therapeutics/adalimumab", follow_redirects=False)
        empty_data = controlled.get("/therapeutics/adalimumab/data", follow_redirects=False)
        focus_html = controlled.get(
            "/therapeutics/adalimumab?focus_kind=trial&focus_value=CT0001",
            follow_redirects=False,
        )
        focus_data = controlled.get(
            "/therapeutics/adalimumab/data?focus_kind=trial&focus_value=CT0001",
            follow_redirects=False,
        )
    assert empty_html.status_code == 200 and "location" not in empty_html.headers
    assert empty_data.status_code == 200
    assert empty_data.json()["focus"]["selected"] is None
    assert focus_html.status_code == 200 and "location" not in focus_html.headers
    assert "Focus: trial = CT0001" in focus_html.text
    assert 'name="focus_applied_kind" value="trial"' in focus_html.text
    assert focus_data.status_code == 200
    assert focus_data.json()["focus"]["selected"] == {"kind": "trial", "value": "CT0001"}
