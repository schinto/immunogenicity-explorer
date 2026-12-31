# Spec 008: Document evidence beside IDC

| Field | Value |
|---|---|
| Status | **Draft** (not frozen, authorizes no build) |
| Revision | 1 |
| Risk | high |
| Frozen on | – |

## Goal

A reader of a therapeutic page can open a separate view of ADA observations read from public
documents, each with its document, version, evidence class and verbatim quote. The view adds
trials that IDC does not hold, and never mixes its numbers with IDC's.

## Non-goals

- No merge into the IDC snapshot, `/cohorts`, `/overview`, API v1 or API v2.
- No combined count, rate, interval, chart or axis over IDC and document rows.
- No molecules without an IDC therapeutic page. They need their own spec.
- No derived indication category, dose conversion or assay taxonomy.
- No correction of document data in this application. Defects are fixed by the producer and
  arrive as a new release; a failing release is rejected, never repaired or trimmed.
- No change to specs 001–006 or to the frozen `/therapeutics/<slug>/data` schema.

## Context

### Two sources, two kinds of statement

IDC rows are curated and carry no quote. Document rows are read by software from trial
registry results, US product labels and other public documents, and carry the text they were
read from. Neither source corrects the other.

### Measurements behind this draft

Measured on 2026-12-28 on the current, **uncorrected** export (14,543 rows, 1,557 documents)
against IDC DS V1 1.0.0. They justify the design; they are not acceptance values and must be
measured again on the release that is adopted.

| Finding | Value |
|---|---:|
| IDC columns / columns the export shares by name | 43 / 20 |
| Fields required by the v2 snapshot that the export lacks | 22 of 42 |
| IDC INNs with at least one document row, after resolving codes and suffixes | 98 of 111 |
| Rows on those INNs | 5,574 |
| NCT trials in IDC / export / both | 578 / 1,316 / 461 |
| NCT trials absent from IDC, on those INNs | 190 (53 INNs, 1,321 rows) |
| Comparable rows in shared trials whose n and x also occur in IDC for that trial | 1,077 of 1,848 |
| Rows per INN, median / maximum | 28 / 991 |
| Registry rows matched by at least one screening rule for G4–G6 | 2,908 of 13,090 |

Two consequences: the export cannot be loaded by any existing loader, and merging it would
count many measurements twice.

### Existing building blocks

- `ida.therapeutics.inn_slug` and `build_identity_index` resolve a slug to one IDC INN.
- `ida.data_v2.read_verified_bytes` verifies a file against a trusted digest.
- `ida.idc_manifest` and `scripts/fetch_data.py` pin and fetch IDC at image build time.
- Spec 005 forbids unlisted keys in its `/data` schema. Document evidence therefore gets its
  own route instead of a new panel in that payload.

## Prerequisites

The build must not start until all of these hold.

- **P1 Policy.** The owner has changed rule 1 in `deploy/README.md` and the section "What this
  project does not use" in `DATA.md`. Both currently allow the IDC dataset only.
- **P2 Release.** The producer has published a versioned, immutable file at a public HTTPS
  address, with a stated license and a SHA-256 digest.
- **P3 Quality.** That release passes every gate G1–G9 below.
- **P4 Rights.** Reuse of quotes is confirmed for every document kind in the release. Kinds
  that are not confirmed are left out of it.
- **P5 Decisions.** D1–D4 below are answered and this spec is frozen.

## Input contract

One UTF-8 CSV file, `document_evidence.csv`, with exactly these columns. Blank means "not
stated"; a missing value is never written as 0.

| Column | Rule |
|---|---|
| `record_id` | non-blank, unique in the file |
| `idc_inn` | exact spelling of one IDC `Molecule Assessed for ADA INN Name` |
| `molecule_as_written` | non-blank; the name the document uses |
| `document_kind` | one value of the closed list in the release manifest |
| `document_id`, `document_version` | non-blank; version is a revision or a date |
| `document_url` | HTTPS address of the public document |
| `evidence_class` | one value of the closed list in the release manifest |
| `quote` | non-blank, verbatim |
| `endpoint` | `total_ada` or `neutralising_ada` |
| `n_analyzed` | whole number > 0, or blank |
| `n_positive` | whole number, 0 to `n_analyzed`, or blank |
| `rate_percent` | decimal from 0 to 100 |
| `rate_basis` | `printed` or `computed_from_counts` |
| `observation_phase` | `baseline`, `post_baseline`, `whole_study` or `not_stated` |
| `timepoint_as_written` | text or blank |
| `arm_role` | `exposed`, `placebo_or_control` or `not_stated` |
| `population_as_written` | text or blank |
| `indication`, `indication_basis` | text; basis is `row` or `whole_trial`, blank only with a blank value |
| `route`, `route_basis` | text; basis is `row` or `whole_product`, blank only with a blank value |
| `assay`, `assay_basis` | text; basis is `row` or `whole_section`, blank only with a blank value |
| `dose_as_written`, `comedication_as_written` | text or blank |

A manifest committed to this repository holds the release version, address, SHA-256, license,
closed lists and expected row count.

## Release gates

A check script runs over the complete release before its digest is committed. G1–G6
run again when the image is built, and the application repeats G1–G3 at startup; the pinned
digest ties the running file to the checked one. Any violation rejects the **whole file** and names the
gate, the `record_id` and the column, never the cell content.

- **G1 Integrity.** Digest, header, row count and strict UTF-8 CSV framing match the manifest.
- **G2 Types.** Every column follows the input contract.
- **G3 Arithmetic.** With both counts present, `rate_percent` and `100 * x / n` differ by at most
  0.5 percentage points, compared exactly.
- **G4 Positive result.** A row states people with antibodies. Rows that report a missing,
  inconclusive or negative category, or another endpoint such as a glycaemic target, are
  violations.
- **G5 Endpoint.** `neutralising_ada` requires that the quote names neutralising antibodies as
  the measured result.
- **G6 Phase.** `baseline` is a violation where the quote's own category names a
  post-baseline result.
- **G7 Identity.** A reviewed table maps every distinct `molecule_as_written` to its `idc_inn`.
  An unmapped or ambiguous name is a violation.
- **G8 Sample.** A person compares at least 200 rows with their documents: 100 drawn at random
  and 100 spread evenly over document kinds and evidence classes. A wrong value, molecule,
  endpoint or phase rejects the release. The seed, the rows and the verdicts are kept with it.
- **G9 Confidentiality.** The producer confirms in writing that every row comes from a public
  document and that no withheld name appears. This repository receives the confirmation, not
  the list of names.

G4–G6 use text rules and cannot prove that a release is correct. G8 exists for that reason. The
text rules are reviewed test data and belong to the check script, not to the runtime.

## Interface

### Route

`GET /therapeutics/<slug>/documents` renders the view with Jinja. It needs no JavaScript and
loads no dashboard assets. Query names: `trial=all|shared|new` and `page`. Defaults are `all`
and 1. Filters from the IDC page are not carried over, because the two sources do not share
their meaning.

The therapeutic page gains one block, "Evidence from public documents", with one sentence, the
number of observations and a link. It shows no rate, and the IDC key figures do not change.

### Content

1. Heading "Public-document evidence for <INN>", then this notice before any value: "These
   observations were read by software from public documents. They are not part of the IDC
   dataset and are not comparable with it without their clinical context."
2. A source line with release version, license and link. The page footer keeps the IDC
   attribution and is labeled as applying to IDC.
3. Two sections: "Trials also in IDC" and "Documents not linked to an IDC trial".
4. Observations grouped by document, in document order and never ordered by rate.

Every observation shows endpoint, x/n, rate, phase, timepoint, arm role, population, evidence
class, document link with version, and the quote in a disclosure. Blank fields read "Not
reported". `computed_from_counts` reads "calculated from x/n". A basis other than `row` is
written next to its value, for example "stated for the whole trial". Total and neutralising ADA
stand in separate tables. No Wilson interval is shown for rows without both counts.

### Links between the sources

- A trial is shared when the INN and the NCT number both match. Its section links to the IDC
  trial on the therapeutic page.
- If `n_analyzed` and `n_positive` also occur in IDC for that INN and trial, the row reads "Same
  counts also reported in IDC" and lists the IDC row identifiers. This is not a claim that both
  rows describe the same measurement.
- Rows with equal INN, endpoint, quote, counts and rate in several documents are shown once,
  with all their documents.

## Acceptance criteria

- **AC1 — Separation (`d_separation`).** Given a valid release, when all existing HTML and JSON
  routes are requested with and without it, then their responses are byte-identical except for
  the new block on therapeutic pages.
- **AC2 — Closed loading (`d_closed_loading`).** Given a file that is absent, has another digest
  or breaks one of G1–G3, when the application starts, then the documents route answers 503 with
  a plain message, all IDC routes work, the therapeutic page shows "Document evidence is not
  available", and logs contain no cell content.
- **AC3 — Release gates (`d_release_gates`).** Given one fixture per gate G1–G7 with a single
  defect and one valid fixture, when the check script runs, then each defect fails with its own
  gate name and the valid file passes.
- **AC4 — Provenance (`d_provenance`).** Given rows with every evidence class and basis value,
  when the view renders, then each row shows its document, version, evidence class, quote and
  every non-`row` basis, and the notice stands before the first value.
- **AC5 — Missing is not zero (`d_missing`).** Given a rate without counts, x = 0 with n > 0 and
  blank context fields, when the view renders, then missing counts read "Not reported", zero
  reads 0/n, and no interval is shown for the row without counts.
- **AC6 — Endpoint, phase and arm (`d_partitions`).** Given total and neutralising rows, baseline
  and post-baseline rows and a placebo arm, when the view renders, then endpoints are in
  separate tables, phase and arm role are visible text on every row, and no summary combines them.
- **AC7 — Links (`d_links`).** Given a shared trial with equal counts, a shared trial with
  different counts, a trial shared only under another INN and one quote in three documents, when
  the view renders, then only the first carries the same-counts note, only the first two are
  listed as shared, and the repeated quote appears once with three documents.
- **AC8 — Navigation (`d_navigation`).** Given an INN with more than 50 observations, when paging
  and filtering, then 50 are shown per page, the URL restores the state after reload and
  Back/Forward, a page past the end offers a link to page 1, an invalid value answers 422 and an
  unknown slug 404. An INN without rows reads "No observations in this release", not zero.
- **AC9 — Phone and accessibility (`d_phone`).** Given desktop and 390 CSS px portrait, light and
  dark themes, WebKit/iPhone and Chromium/Android, when AC4–AC8 are carried out by touch and by
  keyboard, then no page scrolls horizontally, all fields stay available, targets measure at
  least 44 × 44 CSS px, focus is visible, zoom is not restricted and automated WCAG 2.1 AA checks
  report no violation.
- **AC10 — Operation (`d_operation`).** Given the production image with 512 MB and 0.5 CPU, when it
  runs read-only without network, then it starts, stays below 384 MB resident memory after
  every therapeutic page was requested once, and makes no external request. The browser requests
  only same-origin resources until the reader opens a document link.

## File plan

| File | Purpose |
|---|---|
| `src/ida/document_manifest.py` | Release version, address, digest, license and closed lists. |
| `src/ida/document_evidence.py` | Verified loading, gates G1–G3, grouping and links to IDC. |
| `src/ida/app.py` | The new route and the block's data. |
| `src/ida/templates/therapeutics_documents.html` | The separate view. |
| `src/ida/templates/therapeutics_detail.html` | The linking block only. |
| `src/ida/static/explorer.css` | Styles for the view, using existing tokens. |
| `scripts/check_document_release.py` | Gates G1–G7 over a complete release. |
| `scripts/fetch_data.py`, `Dockerfile` | Fetch the pinned release and run G1–G6 at build time. |
| `tests/fixtures/documents/` | Small invented rows, marked as such. |
| `tests/test_document_evidence.py`, `tests/frontend/test_documents_browser.py` | AC1–AC10. |
| `DATA.md`, `src/ida/templates/methods.html` | Source, license, method and limits of the second source. |

## Breakdown (proposal)

1. Manifest, input contract and gates G1–G3 with fixtures (AC2, AC3 in part).
2. Gates G4–G7 and the check script (AC3).
3. Grouping and links to IDC as pure functions (AC5–AC7).
4. Route and view for shared trials, then the block on the therapeutic page (AC1, AC4).
5. Trials not in IDC, filter and paging (AC8).
6. Phone, accessibility and operation evidence (AC9, AC10).

After slice 4 the owner reviews the view on real data before slice 5 starts.

## Risks and open points

- **A clean file can still be wrong.** Gates find known defects. G8 lowers the remaining risk but
  does not remove it. After publication, one confirmed wrong row withdraws the release.
- **Read as an update of IDC.** Readers may take the second source for a newer IDC. The separate
  route, the notice and the missing combined figures address this; slice 4 tests the wording.
- **Selection.** The documents are not a systematic or representative sample. The methods page
  must say so.
- **Drift.** Labels and registry entries change. The page shows the version that was read, and the
  link may lead to a newer one.
- **Enhanced page.** The therapeutic page is taken over by its JavaScript view. The linking block
  must survive that takeover without changing the frozen `/data` schema. If it cannot, block and ask.

### Decisions for the owner

| | Question | Proposal |
|---|---|---|
| D1 | Which document kinds are in the first release? | Registry results and US labels. Add others after P4. |
| D2 | Under which name and license is the release published? | A versioned public release separate from this repository. |
| D3 | How does the methods page describe how molecules and documents were selected? | State how the starting list was compiled and that it is not a representative sample. |
| D4 | Is a separate page right, or should the view be a panel on the therapeutic page? | Separate page: up to 991 rows per INN and a frozen data schema speak against a panel. |

## Acceptance

`./check.sh` is green, the browser suites pass for AC9, the check script passes on the adopted
release, and AC10 is measured on the production image. Holdout scenarios live outside this
repository.
