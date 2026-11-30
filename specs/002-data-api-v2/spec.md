# Spec 002: Read-only Data API v2 (workstream A)

| Field | Value |
|---|---|
| Status | Draft |
| Risk | medium |
| Frozen on | — |

## Goal

A future dashboard can request public cohort observations over a separately versioned, read-only JSON contract without changing the existing cohort table or v1 API. This draft proposes a minimum first endpoint; confirm its consumer requirements before freeze.

## Non-goals

No HTML or design work, client integration, dashboards, charts, patient-level data, sequence analysis, write operations or replacement of `/api/cohorts`. No aggregation or additional endpoint beyond the proposed cohort route; a separate decision is needed if the dashboard's first views require more. B (spec 003) does not consume v2.

## Context

[Spec 001 revision 4](../001-cohort-table/spec.md) defines the existing [data and pagination contract](../001-cohort-table/spec.md#data-access-contract), [filter rules](../001-cohort-table/spec.md#filter-rules), and public `/api/cohorts` behavior. The source is the public pinned IDC dataset named in [DATA.md](../../DATA.md), subject to CC BY 4.0. `Frequency of ADA+ patients` is a source percentage, not a fraction; nulls and repeated source row identifiers are not zeros or unique keys. The current Python cohort model and loader already own these semantics.

## Proposed interface

- Add `GET /api/v2/cohorts`; keep `/api/cohorts`, `/`, `/health`, `/openapi.json` and disabled interactive documentation behavior unchanged. No redirect from v1. The dashboard is a later consumer, not an implementation dependency.
- Reuse the 001 `inn`, `indication`, `route` and positive integer `page` parameters, matching semantics, 50-row pages and source order. A no-match or beyond-last page returns HTTP 200 with empty `items`; `total` still counts all filter matches. Use the existing cohort field names and numeric/null representations. Preserve duplicate and absent `row_id` values and do not round the rate or recalculate it from counts.
- A success response has `dataset_version` (the pinned published version, currently `1.0.0`), `total`, `page`, `page_size` and `items`. `items` contains only the eight fields exposed by v1: `row_id`, `trial_id`, `inn_name`, `indication_category`, `route`, `n_analyzed`, `n_ada_positive`, `ada_frequency_percent`. Publish the dataset source, license and clinical-context limitation in the v2 OpenAPI operation description; the new version must not imply scientifically comparable rates across therapeutics.
- An invalid `page` returns 422 using existing FastAPI validation. If cohort data cannot be loaded, v2 returns 503 JSON `{"detail":"Data not available"}` without exposing paths, raw rows, or exception details. Reuse the existing validated loader/cache; do not add a second load path. Constrain any v2-specific response handling to v2 so v1 and HTML error behavior cannot change.
- Prefer a dedicated v2 router and contract tests over putting the new endpoint alongside the v1 handler. Only the router registration, and if necessary the smallest compatible integration with the existing error path, belongs in `app.py`. If both workstreams touch `app.py`, integrate A only after B's single `/assets` mount edit merges. Planning and spec review are independent of that integration order.

## Acceptance criteria (proposal)

- **AC1 — Existing routes.** Given the 001 regression suite and the new v2 route, when existing public routes are requested, then their status, response shape, paging, notice, attribution and disabled documentation behavior pass the unchanged suite; `GET /openapi.json` also includes the new v2 operation and its provenance note.
- **AC2 — Response and provenance.** Given pinned-version controlled cohorts with fractional rates, nulls and repeated source IDs, when v2 returns a page, then it reports the dataset version, counts and the exact field allowlist above; every source value and its order is preserved, including nulls and duplicate rows.
- **AC3 — Filtering and paging.** Given more than one page of matching rows plus nonmatches, when each filter is applied alone and together and pages 1, 2 and beyond the last are requested, then 001 matching and source order hold, page size remains 50, `total` is filter-wide and an empty `items` array is returned for no matches and beyond-last pages.
- **AC4 — Errors.** Given valid controlled data, when `page=0` or a noninteger page is requested, then v2 returns 422. Given unavailable data and a fresh cache, when a valid page is requested, then v2 returns 503 with the exact JSON object above and no HTML or internal paths. The existing HTML and v1 error contracts still pass AC1.

## File plan

| Path | Purpose |
|---|---|
| `src/ida/api_v2.py` (proposed) | Versioned router/response contract; reuse validated cohort filtering and pagination |
| `src/ida/app.py` | Ordered integration with the existing application; preserve every earlier route |
| `tests/test_api_v2.py` (proposed) | Public HTTP tests with controlled fixtures; v1 regressions remain in the existing suite |

## Breakdown (proposal)

1. Establish the v2 route with provenance and a preserved v1 contract (AC1–AC2).
2. Verify filtering, paging and explicit failure responses with controlled fixtures (AC3–AC4).

## Risks and open points

- Confirm with the owner whether C needs more than cohort pages plus dataset provenance. In particular, decide whether dashboard summaries need a separate aggregated contract or whether this endpoint offers enough value over v1. Do not freeze the endpoint set until the first consumer is agreed.
- Confirm that `/api/v2/cohorts` and the proposed envelope are the intended public interface before freeze. No schema or implementation is approved by this draft.

## Acceptance

Run the public HTTP regression suite and the new v2 scenarios offline against controlled fixtures. Record the results separately from Factory-host holdout acceptance, which is outside this repository. No browser or UI acceptance belongs to A.
