# Spec 002: Read-only Data API v2 (workstream A)

| Field | Value |
|---|---|
| Status | Draft |
| Risk | medium |
| Frozen on | — |

## Goal

Give the dashboard a deterministic, versioned contract over the pinned public IDC source rows, including all timepoints, typed measurements and tested cohort-level selection. Preserve the existing cohort table and v1 exactly.

## Non-goals

No dashboard, charts, UI filters, patient-level records, therapeutic ranking, sequences, write operations, co-medication classification or assay taxonomy. A selects cohort timepoints and computes baseline metadata but does not compute filtered dashboard aggregates; C owns them. B does not consume v2. Dedicated therapeutic/trial endpoints are not needed by this consumer contract.

## Context

[Spec 001 revision 4](../001-cohort-table/spec.md) remains binding for `/`, `/api/cohorts`, `/health`, `/openapi.json` and disabled interactive documentation. [DATA.md](../../DATA.md) pins IDC DS V1 `1.0.0`, CC BY 4.0, source commit and DOI. V2 must not change v1 parsing, validation, source percentages, paging, filters, or error behavior. The current consumer is [Spec 004 / PR #16](https://github.com/schinto/immunogenicity-explorer/pull/16); freezing this contract is an entry condition for freezing and building 004, not permission to start 004 before A's implementation is available.

## Proposed interface

- `GET /api/v2/cohorts` returns the complete compact snapshot in source order, with `contract_version: 1`, `dataset_version`, `total_rows`, and `items`. No query parameters or pagination in this new draft contract; reject supplied parameters with HTTP 422 and `{"detail":"Unsupported query parameter"}`. Keep duplicate, invalid and unselected rows as observations with diagnostic fields; never silently truncate, deduplicate or synthesize observations. The client does not fetch source CSV files. No sequence fields.
- `GET /api/v2/meta` returns `contract_version`, `dataset_version`, `source_commit`, `license`, `doi`, `clinical_context_notice`, `controlled_values` (lists by source column from `controlled_language.csv`), `column_definitions` (source definitions by column from `variables_explained.csv`), and `counts` as defined below. Reject query parameters as for the cohort endpoint. Include the provenance and comparability limitation in both operations' OpenAPI descriptions.
- Both return JSON, including `503 {"detail":"Data not available"}` if a required file is unavailable or the pinned input fails integrity/structural validation; no paths, raw rows or exception detail. Malformed identity or count **cells** follow the row rules below, not a global 503. Support gzip negotiation and a representation-specific `ETag`; return `304` with no body for matching `If-None-Match` on a successful GET, and `Vary: Accept-Encoding` on cacheable responses. No runtime filesystem writes. Share source access where compatible; do not route v1 through new stricter v2 semantics. Changes to shared `app.py` follow B's single `/assets` mount integration.

### Field allowlist and types

Each item carries `source_index` (one-based data-record ordinal), `clinical` (fields below under exact CSV headers), `therapeutic` (below under exact CSV headers, or null), and `derived` (below). Source text is preserved unchanged, including explicit `None` and synonyms; preserve blank text as the empty string, not zero. Source measurements and counts retain their original strings in `clinical`; typed nullable numbers live in `derived`. Join `Therapeutic Assessed for ADA ID` to `Therapeutic ID` exactly; an unmatched/ambiguous ID gives null therapeutic metadata and a diagnostic, not an arbitrary match. No join by INN or trade name.

| Group | Exact source fields |
|---|---|
| Identity and audit | `Trial ID`, `Trial External Source`, `External Source Identifier`, `Molecule Assessed for ADA INN Name`, `Therapeutic Assessed for ADA Trade name`, `Therapeutic Assessed for ADA ID`, `IDC Row identifier`, `Immunogenicity testing`, `Manually Audited` |
| Design | `Therapeutic Exposure Status`, `Randomized or Not Randomized`, `Trial Blinding Type`, `Therapeutic Comparator`, `Prospective or Retrospective` |
| Context | `Disease Indication Category`, `Disease Indication Description`, `Therapeutic Route of Administration`, `Dosing Description`, `Therapeutic Dosing Schedule Description`, `Co-administered drugs`, `Patient Population`, `Trial Start Date`, `Trial End Date`, `Trial Arm Description` |
| Timepoint | `Trial Arm Timepoint Description`, `Immunogenicity Assessment Reported Up To (Days)` (reporting horizon, not a measurement day) |
| ADA and assay | `Number of Patients analyzed for ADA`, `Number of ADA+ patients`, `Frequency of ADA+ patients`, `ADA detection assay used`, `ADA assay sensitivity or calculation` |
| NAb and titers | `nADAs detected`, `Number of patients analyzed for nADA`, `Number of patients with nADAs`, `Frequency nADA+ patients reported`, `Number of patients analyzed for ADA titers`, `Average ADA titers`, `Number of patients analyzed for nADAs titers`, `Average nADA's titers` |
| Impact | `Frequency of patients with hypersensitivity or injection site reactions`, `ADA interpreted to impact PK`, `ADA interpreted to impact Efficacy` |
| Joined therapeutic | `Therapeutic ID`, `Protein Modality`, `Species`, `Antibody Backbone`, `Fc Modifications`, `Conjugate Modification`, `Conjugate Description`, `Expression System`, `Target(s) (Protein/Molecule)`, `Mechanism of Action`, `Labelled as Biosimilar?`, `Progeny of`, `FDA approved`, `First FDA approval`, `EU approval`, `First EU approval` |

### Derived row contract

| Keys | Contract |
|---|---|
| `cohort_key`, `row_sequence`, `identity_issue` | Parse `IDC Row identifier` as `(CT[0-9]+)_(A[0-9]+)_([0-9]+)` (whole string). Require the trial prefix to equal `Trial ID` and a nonblank `Immunogenicity testing`. The key is the JSON tuple `[Trial ID, parsed arm ID, Immunogenicity testing]`; `row_sequence` is the final numeric component as an integer. No fallback to arm free text or to a trial prefix when it conflicts. If any prerequisite fails, key is null and mark `identity_issue` as `malformed_id`, `trial_mismatch` or `missing_ada_target` in that priority; otherwise null. Preserve the row. |
| `exposure`, `is_exposed` | Exact `Therapeutic Exposed` → `exposed`/true; `Therapeutic Naive` and `Therapeutic Naïve` → `naive`/false; all other or blank values → `excluded`/false. Excluded rows never participate in selection and are counted separately. |
| `has_ada_n`, `ada_n`, `ada_x`, `ada_rate_percent`, `source_ada_percent`, `ada_discrepancy_pp`, `ada_discrepancy_flag`, `count_issue` | `has_ada_n` means the source denominator cell is nonblank; parse whole nonnegative counts without rounding. A valid rate requires `n > 0` and `0 ≤ x ≤ n`. Missing n → `missing_n`; malformed/nonpositive n → `invalid_n`; otherwise missing x → `missing_x`; malformed or out-of-range x → `invalid_x`; otherwise null. Unusable typed counts/rates are null (retain a valid denominator if only x is invalid). `ada_rate_percent = 100*x/n`; source percent is independently parsed as a finite number in [0,100] or null. Where both rates exist, report the absolute difference in percentage points and flag **strictly greater than 0.5 pp** (compare before rounding using exact arithmetic). A missing source frequency does not disqualify valid counts. Never substitute the source percentage for a missing count. |
| `selected_timepoint`, `wilson95`, `cohort_wilson95` | In each valid key, select separately in the exposed and naive partitions. Rank valid count pairs by highest exact x/n (cross-multiply), then larger n, then lower numeric `row_sequence`; if still tied use earlier `source_index`, preserving all duplicates. Do not order by horizon. `wilson95` is the two-sided 95% Wilson score interval as `[lower_percent, upper_percent]` with z = 1.959963984540054, including x=0 and x=n; null for unusable counts. `cohort_wilson95` is that same interval on the selected row only; null on others. Do not round to display precision in A or use floating-point rounding to resolve maxima. |
| `has_assay_description`, `has_nab`, `has_titer`, `assay_reporting`, `nab_reporting`, `therapeutic_join_issue` | Nonblank meaningful assay description → present. Explicit `Not reported` and blank → `not_reported`; explicit `Not tested` → `not_tested` (after trimming and case-folding for classification, never altering raw text). For NAb, a valid test count pair, valid quantitative frequency, or explicit detection `Yes`/`No` is reported; only a numeric zero numerator with a positive valid denominator is `zero_positive`, never a bare `No`. For assay use `reported` when description is present. Remaining missing NAb is `not_reported` unless explicitly `Not tested`; a recorded result takes precedence. `has_nab` is true for `reported` or `zero_positive`; `has_titer` is true for a reported quantitative ADA or NAb titer result, not a denominator alone. Join issue is `unmatched`, `ambiguous` or null. |
| `pk_impact`, `efficacy_impact` | Same four-state mapping for each field, after trimming and case-folding: `Yes` → `documented`; `No` → `investigated_without_effect`; blank or `Not reported` → `not_reported`; `Inconclusive` and nonempty unclassified narratives → `inconclusive`. Preserve original text alongside the state. The default for narratives is conservative, not a claim of no effect; review the pinned narrative exceptions before freeze rather than inferring effect from keywords. |

### Metadata, reconciliation and compatibility

- `counts` exposes `source_rows`, `rows_with_ada_n`, `rows_by_exposure` (exposed/naive/excluded), exposed missing/invalid count rows, invalid-identity rows by exposure, and `selected_exposed` / `selected_naive`, each with `cohorts`, `distinct_trials`, `distinct_inns`, `sum_ada_n`, `with_assay_description`, `with_nab`, `with_titer`, `with_assay_sensitivity`, `with_pk_impact`, `with_efficacy_impact`, and `with_hypersensitivity`. Count nonblank verified INNs, not therapeutic IDs. Count source-level discrepancies among exposed valid pairs in `source_discrepancies_exposed` with `over_0_5_through_2_pp` and `over_2_pp`; do not count unparseable values as zero. Every count is derived from the same snapshot. PK/efficacy completeness means a state other than `not_reported`; other free-text presence excludes explicit missing/untested markers; numeric zero for hypersensitivity is reported.
- The pinned file has 3,334 source rows and the accented naive spelling appears once. Owner reference for count-derived discrepancy bins is 74 exposed rows in (0.5, 2] pp and 67 above 2 pp; use an independent recount as the oracle, not hardcoded response values. Reconcile selected rows against `aggregated_ada_values.csv` by key where matchable, documenting rate-source, denominator, tie and key differences. The aggregate CSV is a cross-check, not authoritative over the approved x/n rules.
- Proposed full snapshot replaces the earlier draft's v2 pagination, not the frozen v1 interface. Preserve v1 public responses, including `/`, pagination, source rates, notice and error semantics; extending `/openapi.json` with v2 operations is the only intended documentation difference.

## Acceptance criteria

- **AC1 — Frozen v1 regression.** Given existing 001 fixtures, when v1 and HTML routes are exercised with v2 installed, then every 001 assertion passes unchanged and v2 operations include their provenance in OpenAPI.
- **AC2 — Public projection.** Given joined, unmatched and ambiguous therapeutics and rows with duplicate IDs, blank values and multiple timepoints, when fetching `/api/v2/cohorts`, then the complete source-order allowlist, exact free text, null/diagnostic fields, versions and counts match the fixture without adding patient-level/sequence fields.
- **AC3 — Identity and exposure.** Given matching and conflicting trial prefixes, malformed IDs, repeated arm descriptions, distinct ADA targets and both naive spellings plus missing/unknown status, when deriving rows, then exact cohort keys, partition flags, diagnostics and excluded counts match the contract; no row is removed from the snapshot.
- **AC4 — Count-first selection and Wilson.** Given invalid counts, a misleading source rate, equal ratios with different n, equal ratios and n with different numeric suffixes, duplicate suffixes, and 0/all-positive cohorts, when deriving row/cohort results, then count-only maxima, tie order, paired counts and independent Wilson references match; test source gaps at exactly 0.5 pp, above 0.5 pp and above 2 pp, plus blank source frequency.
- **AC5 — Reporting and impact.** Given reported, blank, explicitly untested and numerically zero NAb results and each impact-state input including unclassified text, when v2 is fetched, then states, presence flags and unchanged raw values match the mapping. Do not conflate `No` detection alone with zero positives.
- **AC6 — Metadata and pinned reconciliation.** Given controlled source and dictionary fixtures, when `/api/v2/meta` is fetched, then all named values and counts independently reconcile with the complete snapshot. Given the pinned dataset, when independently comparing keys and maxima with the aggregate CSV and recomputing both discrepancy bands, then record match totals and explained exceptions, including the owner reference counts.
- **AC7 — Errors and transport.** Given healthy and unavailable inputs, when requesting both endpoints with unsupported queries, gzip negotiation or matching validators, then verify 422, negotiated representations and empty-body 304, and 503 with the exact public body for unavailable input; no paths or raw internal diagnostics escape. Compare decompressed representations to their identity responses.

## File plan

| Path | Purpose |
|---|---|
| `src/ida/api_v2.py`, `src/ida/data_v2.py` (proposed) | Read-only router, projection and tested derivations from pinned data. |
| `src/ida/app.py` | Ordered router integration after B, keeping v1 behavior. |
| `tests/test_api_v2.py`, `tests/fixtures/` (proposed additions) | Public HTTP, source mapping and independent derivation tests. |

## Breakdown (proposal)

1. Add projection, joins and compatibility tests (AC1–AC3).
2. Add selection, count reconciliation, reporting states and independent reference cases (AC4–AC5).
3. Expose metadata, snapshot transport and failure behavior; reconcile the pinned source (AC6–AC7).

## Risks and open points

Before freeze, confirm the conservative mapping of pinned free-text impact rows and review identity/selection exceptions rather than overriding source conflicts by guesswork. Check the proposed full snapshot's byte size and latency with the pinned source. If a compact projection or transport change is needed, revise the consumer contract explicitly before freeze. No dashboard-specific aggregates or new classifications are added here.

## Acceptance

Run controlled public HTTP/derivation tests offline, the existing 001 regressions, and a separately recorded reconciliation against the pinned public CSVs. Host holdout acceptance is separate. No browser/UI acceptance belongs to A. This draft does not claim runtime acceptance.
