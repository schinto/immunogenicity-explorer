# Spec 002: Read-only Data API v2 (workstream A)

| Field | Value |
|---|---|
| Status | Draft |
| Risk | medium |
| Frozen on | — |

## Goal

Give the dashboard a deterministic, versioned contract over the pinned public IDC source rows, including all timepoints, typed measurements and tested cohort-level selection. Preserve the existing cohort table and v1 exactly.

## Non-goals

No dashboard, charts, UI filters, patient-level records, therapeutic ranking, sequence data in responses, write operations, co-medication classification or assay taxonomy. Reporting and impact states describe whether a result was reported and how the source interpreted it; they do not classify the assay method. A selects cohort timepoints and computes baseline metadata; C owns filtered dashboard aggregates. B does not consume v2.

## Context

[Spec 001 revision 4](../001-cohort-table/spec.md) remains binding for `/`, `/api/cohorts`, `/health`, `/openapi.json` and disabled interactive documentation. [DATA.md](../../DATA.md) pins IDC DS V1 `1.0.0`, CC BY 4.0, source commit and DOI. V2 must not change v1 parsing, validation, source percentages, paging, filters, or error behavior. The current consumer is [Spec 004 / PR #16](https://github.com/schinto/immunogenicity-explorer/pull/16); freezing this contract is an entry condition for freezing and building 004, not permission to start 004 before A's implementation is available.

### Glossary and source inputs

- **A / 002:** Data API v2. **B / 003:** frontend foundation and shared shell. **C / 004:** overview dashboard. **D:** cohort explorer and later homepage change. **Freeze:** owner-authorized, reviewed transition to `Frozen`; changes after that require the factory revision workflow.
- `data/idc/clinical_trials.csv` supplies observation rows; `therapeutics.csv` supplies joined product metadata. Exact projected headers are below. `controlled_language.csv` maps `Table` and `Column Header` to `Allowed Value` ordered by `Value Order`; `variables_explained.csv` maps `Table` and `Column Header` to `Explanation`. Publish the metadata for exposed source columns; do not introduce raw sequence fields.
- `aggregated_ada_values.csv` is the published maximum-frequency reference (`cohort_ADA`, `N_at_max_ADA` and identity columns), used for independent reconciliation, not as a selection input. `sequences.csv` is included in pinned-file verification but never parsed or exposed by v2. All file names above are relative to `data/idc/`.

## Proposed interface

- `GET /api/v2/cohorts` returns the versioned source projection in source order, with `contract_version: 1`, `dataset_version`, `total_rows`, and `items`. Default proposal: one response if the transport gates below are met. Keep duplicate, invalid and unselected rows with diagnostics; never silently truncate, deduplicate or synthesize observations. If pagination is triggered, choose and document the paginated mode before contract freeze (or through a new revision if already frozen); do not change modes at runtime.
- `GET /api/v2/meta` returns `contract_version`, `dataset_version`, `source_commit`, `license`, `doi`, `clinical_context_notice`, `controlled_values`, `column_definitions`, and `counts` below. Use table-qualified groups to avoid mixing same-named columns. In snapshot mode reject any query key on both endpoints with HTTP 422 and `{"detail":"Unsupported query parameter"}`. Include provenance and comparability limits in both OpenAPI operation descriptions.
- On startup, verify SHA-256 over the original bytes of **all six pinned files** against the single trusted manifest corresponding to [`FILES` in `scripts/fetch_data.py`](../../scripts/fetch_data.py); the runtime build must share that manifest, not compute expected digests from loaded data. Missing/unreadable file, checksum mismatch, or structural failure (invalid CSV/encoding, missing required headers, or malformed record width in the four runtime CSVs) makes both v2 routes unavailable: HTTP 503, `{"detail":"Data not available"}`, no paths, raw rows or exceptions. Keep the process able to serve the existing v1/HTML/health behavior; no v2 data before verification and no automatic refetch. Bad identity/count cells in otherwise valid, verified inputs are diagnostics, not structural failures. Support gzip, representation-specific `ETag`, empty `304` on a matching validator and `Vary: Accept-Encoding` for cacheable responses. No runtime filesystem writes. Integrate shared `app.py` after B's `/assets` mount.

### Transport gate and measured baseline

The full `GET /api/v2/cohorts` snapshot must be **≤ 2 MiB (2,097,152 bytes) gzip-encoded** and **p95 ≤ 900 ms** through the last response byte. If either is exceeded, use pagination: `page` is a positive integer (default 1), 250 rows per page in original order; add `page` and `page_size` to the envelope, keep `total_rows` snapshot-wide, return 200 with empty `items` for a page past the end, and reject invalid or repeated `page` with 422. Compute selections across the complete snapshot, never per page. In this mode report full traversal separately and apply the size/latency caps to each page, probing first, middle and last; carry the chosen mode into C's consumer contract before C freezes.

Local transport probe on checksum-verified V1 `1.0.0`: 3,334 projected rows, 42 clinical / 16 joined / 24 derived fields, **15,273,128 bytes** compact UTF-8 JSON, **1,208,034 bytes** gzip level 6, warm loopback HTTP **p50 0.89 ms / p95 0.98 ms** (5 warmups, 20 timed GETs, nearest-rank p95 through complete body). This disposable probe served a pre-encoded payload with the proposed field shape under CPython 3.14.9/Linux x86-64; it is evidence about payload size and warm transfer, not a measurement of the unimplemented production API. Numeric serialization and the final service can differ. Docker was unavailable in the spec environment. Before locking the transport mode at freeze, repeat against a representative route/production image under **512 MB / 0.5 CPU**, one client, pinned data, same encoding and sample method. Report startup time and peak memory separately; do not infer production compliance from the loopback probe.

### Field allowlist and types

Each item carries one-based `source_index`, `clinical` (exact headers below), `therapeutic` (exact headers below or null) and `derived`. Keep original source text, including explicit `None`, empty strings and original numeric strings. For identity comparisons strip surrounding whitespace from identifiers; compare case exactly, with no Unicode normalization or internal whitespace changes. Join `Therapeutic Assessed for ADA ID` to `Therapeutic ID` on this form. Missing/blank clinical ID or no match → `unmatched`; ignore blank lookup IDs. Any repeated nonblank therapeutic ID → `ambiguous`, even for identical records. Both states yield null `therapeutic` and a diagnostic. Never join by INN or trade name.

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
| `cohort_key`, `row_sequence`, `identity_issue` | `cohort_key` is a **JSON array of exactly three strings or `null`**: `[Trial ID, parsed arm ID, Immunogenicity testing]`. **`Immunogenicity testing` = ADA target**, from its own column, not from the row identifier. After stripping surrounding whitespace from identifiers, parse the entire `IDC Row identifier` as `(CT[0-9]+)_(A[0-9]+)_([0-9]+)` and require its trial prefix to equal the stripped `Trial ID`. Require a nonblank ADA target; preserve its original text as the third string and match it exactly. `row_sequence` is the parsed final component as an integer (null if the pattern fails), not a unique identifier. On failed identity prerequisites, key is null and `identity_issue` is `malformed_id`, `trial_mismatch` or `missing_ada_target` in that priority; otherwise the issue is null. Preserve the row, without fallback to arm free text. |
| `exposure`, `is_exposed` | Exact `Therapeutic Exposed` → `exposed`/true; `Therapeutic Naive` and `Therapeutic Naïve` → `naive`/false; all other or blank values → `excluded`/false. Excluded rows never participate in selection and are counted separately. |
| `has_ada_n`, `ada_n`, `ada_x`, `ada_rate_percent`, `source_ada_percent`, `ada_discrepancy_pp`, `ada_discrepancy_flag`, `count_issue` | `has_ada_n` means the source denominator cell is nonblank. Parse whole nonnegative counts without rounding. Missing n → `missing_n`; malformed/nonpositive n → `invalid_n`; otherwise missing x → `missing_x`; malformed or out-of-range x → `invalid_x`; otherwise null. If n is missing/invalid, typed n, x and rate are null. If only x fails, retain n and set typed x and rate to null. A valid pair has n > 0 and 0 ≤ x ≤ n and produces `100*x/n`. Parse source percentage independently as exact finite decimal in [0,100] or null. If either rate is null, discrepancy value and flag are both null; otherwise the flag is true iff the absolute difference is strictly greater than 0.5 pp, false otherwise. Source frequency never fills missing counts or disqualifies a valid pair. |
| `selected_timepoint`, `wilson95`, `cohort_wilson95` | In each valid key, select separately in the exposed and naive partitions. Rank valid count pairs by highest exact x/n (cross-multiply), then larger n, then lower numeric `row_sequence`; if still tied use earlier `source_index`, preserving all duplicates. Do not order by horizon. `wilson95` is the two-sided 95% Wilson score interval as `[lower_percent, upper_percent]` with z = 1.959963984540054, including x=0 and x=n; null for unusable counts. `cohort_wilson95` is that same interval on the selected row only; null on others. Do not round to display precision in A or use floating-point rounding to resolve maxima. |
| `has_assay_description`, `has_nab`, `has_titer`, `assay_reporting`, `nab_reporting`, `therapeutic_join_issue` | Nonblank meaningful assay description → present. Explicit `Not reported` and blank → `not_reported`; explicit `Not tested` → `not_tested` (after trimming and case-folding for classification, never altering raw text). For NAb, a valid test count pair, valid quantitative frequency, or explicit detection `Yes`/`No` is reported; only a numeric zero numerator with a positive valid denominator is `zero_positive`, never a bare `No`. For assay use `reported` when description is present. Remaining missing NAb is `not_reported` unless explicitly `Not tested`; a recorded result takes precedence. `has_nab` is true for `reported` or `zero_positive`; `has_titer` is true for a reported quantitative ADA or NAb titer result, not a denominator alone. Join issue is `unmatched`, `ambiguous` or null. |
| `pk_impact`, `efficacy_impact` | After checking the pinned exceptions below, trim and case-fold for classification: `Yes` → `documented`; `No` → `investigated_without_effect`; blank or `Not reported` → `not_reported`; `Inconclusive` and any other unclassified narrative → `inconclusive`. Preserve original text alongside the state. |

For example `Trial ID = CT0001`, row `CT0001_A1_002`, target `Anti-Efalizumab Antibodies` gives `["CT0001","A1","Anti-Efalizumab Antibodies"]`, `row_sequence = 2`. With the same row ID and `Trial ID = CT0002`, key is null (`trial_mismatch`); with blank target it is null (`missing_ada_target`, assuming the trials match). Multiple rows with the same valid key are candidates for **one** selected row per exposure partition; no valid pair means no selected row and null cohort interval. Exact duplicate suffixes fall back to source order.

Use integer/rational arithmetic for ratios, maxima and bin boundaries; parse decimal source lexemes exactly and compare discrepancy thresholds as exact rational values before any serialization. Emit non-Wilson fractional JSON values as decimal numerals (round nonterminating results half-even to at most 12 decimal places); serialized approximations never drive selection, flags or band counts. Binary floating point is used only for Wilson bounds; check both bounds against independent references with absolute tolerance 0.000001 percentage points.

### Proposed pinned impact exceptions

Match the row identifier, the named source field and exact original text (not a keyword search). Proposed `documented` records a reported association in the source, not a causal or clinical conclusion. Owner confirmation of these four mappings is part of freeze; preserve the original text unchanged.

| IDC row ID | Impact field | Original text | Proposed state |
|---|---|---|---|
| `CT0684_A1_001` | PK | `antibodies to infliximab was associated with low serum infliximab concentrations over time and undetectable steady-state trough concentrations at week 22` | `documented` |
| `CT0714_A1_001` | PK | `In ATI-positive patients, infliximab was rapidly eliminated from the serum, and had fallen below the limit of quantitation (0.1μg/mL) at the time of 8 weeks postinfusion` | `documented` |
| `CT0717_A1_001` | Efficacy | `Among patients who achieved PASI 75 at week 10, 39% (20) who were positive for antibodies to infliximab maintained this response through week 50 compared with 81% (106) and 96% (22) of antibody-negative and inconclusive patients, respectively.` | `documented` |
| `CT0719_A2_001` | PK | `Trough levels of patients with  anti-infliximab antibodies were significantly lower than those without the antibodies` | `documented` |

### Metadata, reconciliation and compatibility

- `counts` exposes `source_rows`, `rows_with_ada_n`, `rows_by_exposure` (exposed/naive/excluded), exposed missing/invalid count rows, invalid-identity rows by exposure, and `selected_exposed` / `selected_naive`, each with `cohorts`, `distinct_trials`, `distinct_inns`, `sum_ada_n`, `with_assay_description`, `with_nab`, `with_titer`, `with_assay_sensitivity`, `with_pk_impact`, `with_efficacy_impact`, and `with_hypersensitivity`. Count nonblank verified INNs, not therapeutic IDs. Count source-level discrepancies among exposed valid pairs in `source_discrepancies_exposed` with `over_0_5_through_2_pp` and `over_2_pp`; do not count unparseable values as zero. Every count is derived from the same snapshot. PK/efficacy completeness means a state other than `not_reported`; other free-text presence excludes explicit missing/untested markers; numeric zero for hypersensitivity is reported.
- The pinned file has 3,334 source rows and the accented naive spelling appears once. Informational reference only: 74 exposed rows in (0.5, 2] pp and 67 above 2 pp. The independent recount of verified source rows using exact count/decimal rules is authoritative; do not use any fixed reference totals as acceptance thresholds. Reconcile selected rows against `aggregated_ada_values.csv` by key where matchable, recording rate-source, denominator, tie and key differences. The aggregate CSV is a cross-check, not an oracle over x/n.
- The v2 transport choice never changes v1. Preserve existing `/`, pagination, source rates, notice and error semantics; adding v2 operations to `/openapi.json` is the only intended documentation difference.

## Acceptance criteria

- **AC1 — Frozen v1 regression.** Given existing 001 fixtures, when v1 and HTML routes are exercised with v2 installed, then every 001 assertion passes unchanged and v2 operations include their provenance in OpenAPI.
- **AC2 — Public projection.** Given joined, unmatched and ambiguous therapeutics and rows with duplicate IDs, blank values and multiple timepoints, when fetching `/api/v2/cohorts`, then the complete source-order allowlist, exact free text, null/diagnostic fields, versions and counts match the fixture without adding patient-level/sequence fields.
- **AC3 — Identity and exposure.** Given matching and conflicting trial prefixes, malformed IDs, repeated arm descriptions, distinct ADA targets and both naive spellings plus missing/unknown status, when deriving rows, then exact cohort keys, partition flags, diagnostics and excluded counts match the contract; no row is removed from the snapshot.
- **AC4 — Count-first selection and Wilson.** Given invalid counts, a misleading source rate, equal ratios with different n, equal ratios and n with different numeric suffixes, duplicate suffixes, and 0/all-positive cohorts, when deriving row/cohort results, then count-only maxima, tie order, paired counts and independent Wilson references match; test source gaps at exactly 0.5 pp, above 0.5 pp and above 2 pp, plus blank source frequency.
- **AC5 — Reporting and impact.** Given reported, blank, explicitly untested and numerically zero NAb results, each impact state, the four pinned exact narratives and a changed-text control, when v2 is fetched, then states, flags and raw values match the approved mapping. Do not conflate `No` detection alone with zero positives.
- **AC6 — Metadata and reconciliation.** Given controlled metadata fixtures and the pinned data, when comparing metadata to a separate recount and comparing keys and maxima to the aggregate CSV, then the independent recount governs all assertions and divergences from the aggregate CSV are recorded. Informational reference totals are not test gates.
- **AC7 — Errors and transport.** Given healthy inputs, one missing required file at a time, a digest mismatch and structurally invalid CSV, when starting the app and requesting both routes, then verify the public 503 body for unavailable inputs and unchanged v1 behavior. On healthy inputs verify 422 validation, gzip/identity equivalence and empty-body 304. Verify the measured gate; in paginated mode also verify ordering, boundaries, empty past-end pages, and cohort selection across pages.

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

Before freeze, confirm the proposed impact exception table, review identity/selection diagnostics, and decide transport mode using the measured gate. Do not change the public v2 shape in place after freeze. No dashboard-specific aggregates or assay/co-medication taxonomy are added here.

## Acceptance

Run controlled public HTTP/derivation tests offline, the existing 001 regressions, and a separately recorded reconciliation against the pinned public CSVs. Host holdout acceptance is separate. No browser/UI acceptance belongs to A. This draft does not claim runtime acceptance.
