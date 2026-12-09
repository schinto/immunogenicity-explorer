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
published about this dataset (next section).

| Figure | Count | Rule |
|---|---|---|
| Rows | 3334 | data rows in `clinical_trials.csv`. |
| Rows with a measured value | 3281 | of those, rows with a non-blank `Number of Patients analyzed for ADA`. |
| Trials | 726 | distinct non-blank `Trial ID`. No row has a blank one, and `External Source Identifier` yields the same 726. |
| Active substances (INN) | 111 | distinct non-blank `Molecule Assessed for ADA INN Name`. |
| Assessed therapeutics | 139 | distinct non-blank `Therapeutic Assessed for ADA ID` in `clinical_trials.csv`. |
| Therapeutics in the catalog | 218 | rows in `therapeutics.csv`. 139 of them carry at least one clinical row; **79 carry none**. The catalog is larger than the evidence. |
| Cohorts | 1974 | distinct (`Trial ID`, arm ID, ADA target), the cohort key used by the application. 1791 of them are `Therapeutic Exposed`. |
| Published exposed cohorts | 1788 | distinct `cohort_group_id` in `aggregated_ada_values.csv` restricted to `Therapeutic Exposed` rows. This is the publication's definition, see below. |
| Exposure split | 2705 / 629 | `Therapeutic Exposed` / naive. The naive rows carry two spellings, `Therapeutic Naive` (628) and `Therapeutic Naïve` (1); the spelling comes from the dataset and is not corrected. |

## Published figures versus this release

The abstract of the accompanying publication states: "The IDC DS V1 contains **4,146
ADA-related datapoints** spanning **1,788 cohorts**, **727 clinical trials**, and **218
therapeutics**." Three of those four figures can be checked against the pinned files, and one
cannot. We report ours as counted and do not adjust them.

| Published | This release at commit `f5a3812` |
|---|---|
| 1,788 cohorts | **Reproduced exactly** as distinct `cohort_group_id` among `Therapeutic Exposed` rows. Counting all exposure statuses gives 2319; our own cohort key gives 1791 exposed and 1974 in total. |
| 218 therapeutics | **Matches**, but it is the catalog: only 139 of the 218 have a clinical row. |
| 727 clinical trials | **One more than the release holds.** `clinical_trials.csv` has 726 distinct `Trial ID` values and no blank ones. |
| 4,146 ADA-related datapoints | **Not reproducible.** The clinical table has 3334 rows. No combination of two or three non-blank column counts across its 43 columns sums to 4146; the closest plausible composite is ADA frequencies (3295) plus nADA frequencies (621) = 3916. The figure most likely refers to a superset or an earlier cut of the data. |

Checked on 2026-12-09 against the three CSV files downloaded from the pinned commit, with all
SHA-256 digests matching the trusted values in `scripts/fetch_data.py`.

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
