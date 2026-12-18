# Data source and license

## Source
Immunogenicity Database Collaborative (IDC), Dataset V1 (IDC DS V1).

- Website: https://immunogenicitydb.org
- Repository: https://github.com/Immunogenicity-Database-Collaborative/IDC-DB
- Dataset version: **1.0.0**
- Pinned commit: `f5a381206c37585b1fd2f120d9b188c86360534a`

The data is loaded by `scripts/fetch_data.py` from the pinned commit and verified via
SHA-256. The raw data then lives under `data/idc/` and is not part of the repo.

## License
The IDC dataset is licensed under **CC BY 4.0** (https://creativecommons.org/licenses/by/4.0/).
The license requires attribution. Every publication or redistribution of analyses
of this data names the source and cites the accompanying publication:

> Agnihotri S, Gonzalez-Nolasco B, Monian B, Pattijn S, Ackaert C, Wu P, Kettenberger H,
> Tourdot S, Hickling T, Hu Z, Higgs RE, Leventhal DS (2026).
> The immunogenicity database collaborative: a standardized, publicly available database
> for clinical immunogenicity observations and insights.
> *Frontiers in Immunology* 17:1816949. doi:10.3389/fimmu.2026.1816949

The application shows this notice in the footer of every page.

## Scope (as of version 1.0.0, counted ourselves)
| Table | Rows | Content |
|---|---|---|
| `therapeutics.csv` | 218 | therapeutics with format, species, backbone, approval status |
| `clinical_trials.csv` | 3334 | cohort data points from 726 trials, 111 active substances (INN) |
| `aggregated_ada_values.csv` | 3334 | aggregated ADA values per trial arm; one row per `clinical_trials.csv` row, plus the published cohort/trial/INN/product group IDs and their aggregates |
| `sequences.csv` | 222 | amino acid sequences of the chains |
| `variables_explained.csv` | 75 | column descriptions, the data dictionary |
| `controlled_language.csv` | 111 | allowed values of the categorical fields |

In `clinical_trials.csv`, 3281 rows have a value in
`Number of Patients analyzed for ADA` and therefore count as a cohort with a measured value.

## How we count

Each headline figure follows one rule. The rules are stated here so that our numbers can be
reproduced from the pinned files, and so that they can be told apart from the figures
published about this dataset (next section). Every count is version-labeled documentation of
the pinned release, not the output of an on-request dataset load.

| Figure | Count | Rule |
|---|---|---|
| Rows | 3,334 | data rows in `clinical_trials.csv`. One clinical source row is not one paper datapoint and not one person. |
| Rows with a measured value | 3,281 | of those, rows with a non-blank `Number of Patients analyzed for ADA`. |
| Trials | 726 | distinct non-blank `Trial ID`. No row has a blank one, and `External Source Identifier` yields the same 726. |
| Active substances (INN) | 111 | distinct non-blank `Molecule Assessed for ADA INN Name` in the clinical table. |
| Assessed therapeutics | 139 | distinct non-blank `Therapeutic Assessed for ADA ID` in `clinical_trials.csv`. |
| Therapeutics in the catalog | 218 | rows in `therapeutics.csv`. 139 of them carry at least one clinical row; **79 carry none**. The catalog is larger than the evidence. |
| Explorer cohort keys | 1,974 / 1,791 | distinct (`Trial ID`, `Trial Arm Identifier`, `Immunogenicity testing`) recorded across every row of `aggregated_ada_values.csv`, unfiltered and restricted to `Therapeutic Exposed`. These are key counts, not tested denominators, selected Overview cohorts or the paper's cohort definition. Three exposed rows are not valid runtime identities (two record a trial ID that disagrees with their clinical row, one has no ADA target), so the application's non-null runtime identity keys are 1,973 unfiltered and 1,788 exposed. |
| Published exposed cohorts | 1,788 | distinct `cohort_group_id` in `aggregated_ada_values.csv` restricted to `Therapeutic Exposed` rows. This is the publication's definition, see below. |
| Exposure split | 2,705 / 629 | `Therapeutic Exposed` / naive. The naive rows carry two spellings, `Therapeutic Naive` (628) and `Therapeutic Naïve` (1); the spelling comes from the dataset and is not corrected. |

The exposure split is not a partition of the 3,281 rows with a measured value. Missing
denominators, exposure filtering and missing cohort keys are separate eligibility
considerations.

## Source percentage discrepancies

Of the 3,334 source rows, **74** exposed rows differ from the unrounded positive/tested source
percentage by more than 0.5 and at most 2 percentage points, and **67** by more than 2
percentage points, before timepoint selection and without user filters. The recount covers
every exposed source row, including rows without a cohort key. These are row counts,
not cohort counts, and the total table size is not the denominator for a discrepancy rate.

A row is comparable only with valid typed counts (`n > 0`, `0 <= x <= n`) and a finite parsed
source percentage `s` in `[0, 100]` from the existing pinned source-percentage parser. That
parser keeps its trimmed, unsigned decimal grammar: digits with an optional fractional part,
or a leading decimal point followed by digits, with no exponent and no percent sign. As in
the deployed C6 panel, the exact decimal and `100 * x/n` are converted to rational numbers
and `abs(s - 100 * x/n)` is compared in percentage points, without binary floating-point or a
rounded intermediate. Missing or invalid values do not flag, exactly 0.5 does not flag, and
exactly 2 belongs to the lower band; display or wire rounding does not set membership. These
flags are diagnostics, not exclusions.

## Published figures versus this release

The abstract of the accompanying publication states: "The IDC DS V1 contains **4,146
ADA-related datapoints** spanning **1,788 cohorts**, **727 clinical trials**, and **218
therapeutics**." We report our own counts and do not adjust them.

| Published | This release at commit `f5a3812` |
|---|---|
| 1,788 cohorts | **Reproduced exactly** as distinct `cohort_group_id` among `Therapeutic Exposed` rows. Counting all exposure statuses gives 2319. |
| 218 therapeutics | **Matches**, but it is the catalog: only 139 of the 218 have a clinical row. |
| 727 clinical trials | **One more than the release holds.** `clinical_trials.csv` has 726 distinct `Trial ID` values and no blank ones. |
| 4,146 ADA-related datapoints | **reported by the paper; not reconstructed from this data release.** The clinical table has 3,334 rows; we do not assert a derivation for the published figure. |

Checked on 2026-12-18 against the three CSV files from the pinned commit, with all SHA-256
digests matching the trusted values in `src/ida/idc_manifest.py`:

- `clinical_trials.csv`: `5b6433c2378cf1e3787253eea4b24eed7eccb2aaf5e932d69516258ad87d4c3f`
- `aggregated_ada_values.csv`: `ff8cf45392beffebad5d4b7670285ae6c72abee917a7e478d6d325b0f55a4390`
- `therapeutics.csv`: `6641dc2fa89fa4cebe6453658351d7a3e222f26e292a826a19e4b87741ded5d7`

## Important domain notes
- `Frequency of ADA+ patients` is a **percentage** from 0 to 100 (median 2.36; mean 11.66).
- Categories in `Disease Indication Category` (13 values, largest first):
  Cancer and neoplasms, Inflammation and autoimmunity, Neurological, Cardiovascular,
  Healthy Volunteer, Musculoskeletal, Unspecified, Metobolic and endocrine disorders,
  Infectious diseases, Renal and urogenital, Non-inflammatory respiratory diseases,
  Non-inflammatory skin diseases, Blood Disorders.
  The spelling comes from the dataset and is not corrected.
- Categories in `Therapeutic Route of Administration`: Intravenous, Subcutaneous,
  Ophthalmic, Intramuscular, Not Applicable, "Subcutaneous or Intravenous".
- The authors explicitly point out that ADA rates are comparable **only in context**,
  i.e. with assay, indication, dose and concomitant medication. A direct comparison
  between therapeutics without this context is not valid from a domain perspective.

## What this project does not use
Internal or unpublished data collections are not used here. The basis is exclusively
the public dataset named above.
