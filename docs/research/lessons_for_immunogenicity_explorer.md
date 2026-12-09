# Lessons from the Novartis conference talk for the Immunogenicity Explorer

Companion to [`novartis_conference_talk_mhcii_prediction.md`](novartis_conference_talk_mhcii_prediction.md).

These two notes live in this repository because their subject is this product. The sibling notes
they cross-reference — `assay_methodology.md`, `inference_and_comparison_designs.md` and
`reporting_gaps_and_hypotheses.md` — belong to the immunogenicity evidence base in the
`software-factory` repository and are not duplicated here.

Every proposal below carries two kinds of evidence: **[slide]** what the talk actually showed, and
**[project]** the file and line in this repository (or in the evidence base named above) that the proposal
touches. Where I could check a claim against the dataset itself, the check and its result are given as
**[check]**.

Dataset checks were run against the pinned IDC DS V1 1.0.0 files downloaded from commit
`f5a381206c37585b1fd2f120d9b188c86360534a`; all three SHA-256 digests matched the trusted values in
`scripts/fetch_data.py`, so the numbers below are from exactly the data the Explorer ships.

Proposals are ordered within each group by how much they change: documentation first, then new work.
Group E lists what the talk should **not** change.

---

## Group A — Our counts versus the counts a third party publishes about the same dataset

### A1. Reconcile the slide's dataset figures and publish our counting rule — **recommended, documentation**

A Novartis speaker quoted the IDC dataset — the Explorer's only data source — with numbers that do not
match ours. Anyone who sees both will assume one of us is wrong.

- **[slide]** IMG_5952: "4,146 ADA-related observations across 727 clinical trials, 1,788 cohorts and
  218 therapeutics in a standardized public dataset", attributed to Agnihotri et al.,
  *Front Immunol* 2026;17:1816949.
- **[project]** `DATA.md` scope table: `clinical_trials.csv` 3,334 rows "from 726 trials, 111 active
  substances (INN)"; `therapeutics.csv` 218. `PRODUCT.md` → Evidence on Hand repeats 3,334 and 218.
- **[check]** Recomputed from the pinned files: **3,334** clinical rows, **726** distinct Trial IDs,
  **111** distinct assessed INNs, **139** distinct assessed therapeutic IDs, **218** therapeutics in
  the catalog, **3,281** rows with an ADA denominator.
- **[check]** I could not reproduce 4,146 or 1,788 from DS V1 1.0.0 by any counting I tried. 4,146 is
  larger than the entire clinical table (3,334). For "cohorts", the candidate counts are: distinct
  trial arms **1,840**; distinct (trial, arm, ADA target) **1,974**; the same plus exposure status
  **2,332**; distinct `cohort_group_id` in `aggregated_ada_values.csv` **2,319**. None is 1,788.
- **[check]** The "218 therapeutics" figure is the catalog, not the evidence: only **139** of the 218
  have at least one clinical row; **79** have none at all.

Proposal: add a short "How we count" block to `DATA.md` and to the methods page, stating the four
headline counts, the exact rule behind each, and that published figures for this dataset differ
(most plausibly a later dataset version or a different unit of observation). Do not change our numbers
to match; state the rule and the pin.

Open: whether 4,146/1,788 are the publication's own figures for a superset, or a later release. The
reference check in section F addresses this.

### A2. Publish an unfiltered cohort count as a headline figure — **recommended, small**

- **[slide]** IMG_5952 treats "cohorts" as a headline unit alongside trials and therapeutics.
- **[project]** Spec 004 C1 counts "selected exposed cohorts" — i.e. after filtering and exposure
  selection. The methods page does not publish an unfiltered dataset-level cohort count.
- **[check]** With the Explorer's own cohort key (trial ID, arm ID, ADA target) the unfiltered count
  is **1,974**; 2,332 if exposure partitions are counted separately.

Proposal: show the unfiltered count once, on the methods page, beside rows and trials, with the key
definition. The Explorer's central argument is that the cohort — not the molecule — is the unit of
evidence; it currently never states how many cohorts exist.

---

## Group B — Positioning against in-silico prediction

### B1. Do not add prediction, sequence or epitope features — **recommended, a decision not to act**

The talk is the strongest available argument for keeping this out of scope, not for adopting it.

- **[slide]** IMG_5955/5956: the useful model performance rests on an internal MAPPs corpus of ~12M
  peptides from 36 donors collected over 15+ years, and fine-tuning on 3.2M internal peptides is what
  buys the +10 ± 5 % AUC. Without that proprietary corpus, the public models underperform.
- **[slide]** IMG_5958 concedes the core limitation in the deck's own words: "MHCII presentation ≠
  immunogenicity".
- **[project]** `PRODUCT.md` → Capabilities and Constraints, Out of scope: "own ADA prediction models,
  sequence or structure calculations". `README.md` repeats it.

Proposal: keep the exclusion and cite this talk in the product record as the reason — a well-resourced
industrial group needs 15 years of internal assay data to beat public baselines, and still cannot
close the gap from presentation to clinical immunogenicity.

### B2. Add a short "What this data can and cannot validate" section for model builders — **recommended, documentation**

The deck has no prospective clinical validation anywhere: every number is retrospective MHC-II binding
AUC against MAPPs labels. Clinical ADA frequencies with context are exactly what the Explorer holds,
and exactly what such work lacks. Saying so is documentation, not scope creep.

- **[slide]** Sections 3–4 of the talk note: AUC only, no PR-AUC, no calibration, no link from score to
  observed ADA rate.
- **[project]** Spec 004 C6 already names what the dataset does **not** capture: structured numeric
  assay sensitivity/tolerance/cut-point, drug concentrations, patient-level persistence, **HLA** and
  product quality. That list is already the honest answer to a modeller's question.
- **[project]** `PRODUCT.md` → Users names regulatory reviewers and translational immunologists but not
  computational groups; this section would address them without adding a user group or a feature.

Proposal: one methods-page subsection that states the grain (cohort, not patient; frequency at a
timepoint, not incidence), reuses C6's uncaptured-information list, and states plainly that the
dataset cannot supply peptide-level labels, HLA typing or patient-level outcomes, so it cannot
validate an epitope predictor directly — only the clinical end of a chain.

---

## Group C — Method practices worth copying

### C1. Lift the two discrepancy counts out of the filtered panel onto the methods page — **recommended, small**

The talk's most credible slide is the one that reports its own worst number (figure recall 0.53 ± 0.31)
on the same chart as its best. The Explorer has an equivalent self-measurement but keeps it inside a
filtered panel.

- **[slide]** IMG_5961: precision/recall reported per modality — text 0.91/0.95, tables 0.88/0.96,
  figures 0.75/0.53 — with the weak case shown, not omitted.
- **[project]** Spec 004 line 140: where the source-reported percentage differs from the unrounded x/n
  rate by more than 0.5 pp, the discrepancy is flagged; C6 counts flagged exposed source rows in
  (0.5, 2] and >2 pp bands, with unfiltered v1.0.0 references of **74** and **67**, "verified by
  recount rather than hardcoded".
- **[project]** Spec 004 C6 reports these inside the Data gaps panel, under the current filter scope.

Proposal: state the two unfiltered numbers once on the methods page as a dataset-quality headline
("in 141 of 3,334 source rows the published percentage disagrees with its own counts by more than
0.5 pp"), linking to C6 for the filtered view. No new computation — the recount already exists.

### C2. Show the eligibility cascade as one figure — **recommended, small**

- **[slide]** IMG_5955/5956: the redundancy pyramid (12M → 9.5M → 0.65M → 0.37M) and the
  negative-sampling density plot make the point that the reported performance is a function of which
  rows survived selection. It is the clearest artefact in the deck.
- **[project]** Spec 004 C6 already counts every stage separately: `missing_ada_n`,
  `excluded_exposure`, `null_cohort_key`, plus the discrepancy bands — but as parallel diagnostics,
  not as one ordered cascade.
- **[check]** The cascade is real and small enough to show: 3,334 rows → 3,281 with an ADA denominator
  → exposure split 2,705 exposed / 629 naive (628 `Therapeutic Naive` plus 1 `Therapeutic Naïve`,
  a spelling variant in the source).
- **[project]** `DATA.md` already records the 3,281 figure, so the first step is published; the rest
  is not.

Proposal: render the existing C6 counts as a single top-to-bottom cascade on the methods page. Note
the `Naive`/`Naïve` spelling variant as a worked example of the project rule that source spellings are
not corrected (`DATA.md`: "The spelling comes from the dataset and is not corrected").

### C3. Keep the deterministic/judgement split if extraction work is ever added — **note for later**

- **[slide]** IMG_5959/5960: IgCheck uses regex for the thing that must not be wrong (the peptide
  string, paper and position) and an LLM only for validation, context and classification, with the
  exact peptide and position handed to the model so its task is verification rather than retrieval.
- **[project]** The Explorer has no extraction step: it consumes a curated CSV verified by SHA-256
  (`scripts/fetch_data.py`). Nothing to change today.
- **[project]** Spec 005 already applies the same spirit to joins: E8 resolves published aggregates
  through an exact-case product ID index and "an absent ID, no candidate, or missing or disagreeing
  INN excludes the row and produces a diagnostic, never a name-only assignment".

Proposal: record the rule in `AGENTS.md` or the product record so it is in force before any future
work touches literature or free-text fields — deterministic extraction, model only for judgement,
with a manually annotated benchmark reported per source modality.

---

## Group D — Evidence-base work

### D1. Replace the slide with the primary source for the publication-bias claim — **recommended**

- **[slide]** IMG_5952: "Published immunogenicity data are enriched for approved, lower-ADA
  therapeutics. High-immunogenicity programmes may be discontinued during development, while the
  corresponding ADA results often remain unpublished." Attributed to Tascedda et al.,
  *CPT Pharmacometrics Syst Pharmacol* 2026;15:e70184.
- **[project]** `reporting_gaps_and_hypotheses.md` §2 covers how often publications report the required
  parameters, and its Gaps section does not yet carry a source for survivorship bias in the ADA
  literature.

Proposal: add the verified reference (section F) to `reporting_gaps_and_hypotheses.md` as the citable
source. A conference slide is not citable; the paper behind it may be.

### D2. Test the survivorship-bias claim against our own dataset — **done here; publish the result**

I checked the four discontinued programmes the slide names. The result is more interesting than the
slide's claim.

- **[check]** In IDC DS V1 1.0.0: **bococizumab is present with 64 rows** (63 exposed, 51 with a
  reported frequency; median 33.3 %, max 100 %). **Brolucizumab is present with 17 rows** (14 exposed,
  all with a frequency; median 65.9 %, max 75.0 %). **LY3415244 and APVO414 are absent** — no INN
  match for either.
- **[slide]** IMG_5952 names all four as cases where ADA ended the programme, under a heading that the
  attrition burden "remains hidden".
- **[project]** `PRODUCT.md` principle 2, "Missing is not zero", and the positioning claim that the
  Explorer "makes missing evidence visible".

Proposal: use this as a worked example on the methods page. The honest version of the claim is that
the public record is **partial, not empty**: two of the four best-known ADA failures are in the
dataset, with frequencies far above the dataset median of 2.36 % (`DATA.md`), and two are not. That
is a sharper and better-evidenced statement of the dataset's limits than a general warning, and it
demonstrates the product's core argument — bococizumab's 51 reported frequencies span 0 % to 100 %, so
a single number per molecule would hide the entire finding.

Caveat before publishing: confirm that the two absent agents genuinely have no entry under another
name or ID, rather than under a code name the INN column does not carry.

---

## Group E — What not to take from this talk

### E1. The shared-epitope claim is the exact failure mode our principles forbid

- **[slide]** IMG_5964: an atezolizumab peptide predicted by HLAIIPred matches the same article as the
  adalimumab peptide, presented as "potential shared epitope!" — one sequence-similarity hit against
  one article, with no experimental follow-up shown and the peptide sequence not even legible.
- **[project]** `PRODUCT.md` principle 4, "Describe, don't conclude"; spec 004 R12 forbids causal
  claims, clinical risk advice and medical recommendations in all panel copy and generated tooltips.

Proposal: keep it as a named negative example in design review. It is a useful one precisely because
the rest of the deck is methodologically careful — the slip happens in the "novel discovery" slide,
which is where the pressure to over-claim is highest.

### E2. Do not adopt a single headline metric

- **[slide]** The whole model section reports AUC only, on an imbalanced task with synthetic negatives,
  with no precision-recall curve and no calibration.
- **[project]** Spec 004 R12 already requires that pooled summaries, if ever approved, use a logit or
  GLMM method with prediction intervals and explicitly exclude Freeman–Tukey; spec 005 forbids a pooled
  ADA headline in the KPI line.
- **[project]** Spec 005 E8 goes further and puts the IDC authors' own warning inside the panel before
  any published aggregate is shown.

No action. Recorded because the talk is a live example of the failure the specs already guard against.

---

## Already covered — validation, no action needed

These slide lessons map onto rules the project already has. Listing them is the point: the talk
independently arrives at practices the Explorer froze into its specs.

| Slide lesson | Already in the project |
|---|---|
| "Missing is not zero" / report gaps | `PRODUCT.md` principle 2; spec 004 R7: `Not reported`, `Not tested` and `0 positive` stay distinct; a blank NAb field is never rendered as 0 |
| Benchmark on your own data, don't trust published numbers | Spec 004 line 140: discrepancy references "verified by recount rather than hardcoded" |
| Keep the source one click away with the exact location | Spec 004 revision 2 cohort source links; spec 005 E2 links each contributor's source and forbids guessing a trial-level URL |
| Don't rank, don't conclude | `PRODUCT.md` principles 3–4; spec 004 R12 |
| Single aggregates hide heterogeneity | Spec 005 E8 shows the IDC Discussion warning before any aggregate value |
| Human oversight over automated pipelines | `AGENTS.md`: the spec is the contract, `./check.sh` must be green, tests are never weakened |

---

## F. Reference verification

All three references on the slides exist and all four model references check out. Verified against
the Frontiers full texts, Europe PMC records and the local PDF of the IDC paper.

| Slide citation | Verdict |
|---|---|
| Makuch M, van Beek J, … Parren PWHI | **Corrected and completed.** The slide gave no journal, year or DOI, and the author list is missing the last and corresponding author. Full citation: Makuch M, van Beek J, Wijbrandts CA, Aalbers M, Stas P, Meijer AB, ten Brinke A, Rispens T, Tak PP, Wolbink G, Schuurman J, Parren PWHI, **van Ham SM**. *Front Immunol* 2025;**16**:1549781. doi:10.3389/fimmu.2025.1549781. PMID 40688071, PMCID PMC12273444 (online 4 Jul 2025). |
| Tascedda S et al., *CPT Pharmacometrics Syst Pharmacol* 2026;15:e70184 | **Confirmed, exact in every element.** Full citation: Tascedda S, Hu Z, Grimm HP, Franssen LC. "Immunogenicity Publication Bias and Its Consequences for Predictive Models: A Call for Transparent Reporting." 2026 Feb;15(2):e70184. doi:10.1002/psp4.70184. PMID 41603489. The abstract supports the slide's claim: it compares Roche-internal with approved mAbs, finds published data biased toward lower ADA incidence, attributes this partly to early trials stopped for high immunogenicity rarely being published, and models how the bias distorts ADA time-course prediction. |
| Agnihotri S et al., *Front Immunol* 2026;17:1816949 | **Confirmed.** The slide's four figures are the paper's own abstract figures, verbatim: "The IDC DS V1 contains **4,146 ADA-related datapoints** spanning **1,788 cohorts**, **727 clinical trials**, and **218 therapeutics**." Wording nit: the paper says "datapoints", the slide says "observations". |
| Reynisson B et al., *Nucleic Acids Res* 2020 | Confirmed. 2020;48(W1):W449–W454, doi:10.1093/nar/gkaa379. |
| Nilsson JB et al., *Sci Adv* 2023 | Confirmed. 2023;9(47):eadj6367, doi:10.1126/sciadv.adj6367. |
| Racle J et al., *Nat Biotechnol* 2019 | Confirmed. 2019;37(11):1283–1286, doi:10.1038/s41587-019-0289-6. The slide truncates the title ("…of immunopeptidomes"). |
| Haghighatlari M et al., *Commun Biol* 2025 | Confirmed. 2025;8(1):1133, doi:10.1038/s42003-025-08500-2. The slide paraphrases the title. |

### Two substantive corrections to the slides themselves

1. **Makuch et al. authorship and details** — add van Ham SM and the *Front Immunol* 2025;16:1549781
   reference, which the slide omits entirely.
2. **The adalimumab example is narrower than the slide implies.** In Table 3, the GIRNYLAWY-containing
   light-chain L18-39 family (RASQGIRNYLAWYQQK and truncations) was eluted from **one of five**
   mass-spectrometry donors (donor 2), while the heavy-chain H41-62 family was seen in **four of
   five**. The MS donors are five healthy monocyte-derived-DC donors, not the RA patients; the T-cell
   part of the study used 11 adalimumab-treated RA patients and 11 HLA-matched healthy controls.
   Table 3 and its caption are exactly as shown on the slide, and all five quoted peptide sequences are
   genuinely in it — the source light-chain peptide is RVTITC**RASQGIRNYLAWYQQK**.

### What this does to proposal A1

The verification turns A1 from "someone quoted our dataset wrongly" into something sharper: **the
slide is faithful to the IDC paper, and the paper's abstract disagrees with the dataset release the
Explorer pins.** Reconstruction against the pinned files:

| Paper abstract | Reproducible from DS V1 1.0.0 at the pin? |
|---|---|
| 1,788 cohorts | **Yes, exactly.** 1,788 = distinct `cohort_group_id` in `aggregated_ada_values.csv` restricted to `Therapeutic Exposed` rows. (All exposure statuses give 2,319; distinct (trial, arm, ADA target) among exposed gives 1,791.) |
| 218 therapeutics | **Yes**, but it is the catalog: only 139 of the 218 have a clinical row, 79 have none. |
| 727 clinical trials | **Off by one.** The data has 726 distinct Trial IDs, no blanks, and 726 distinct External Source Identifiers. Among exposed rows only, 722. |
| 4,146 ADA-related datapoints | **No.** The clinical table has 3,334 rows. I tested every 2- and 3-column combination of non-blank counts across all 43 columns; none sums to 4,146. Closest plausible composite: ADA frequencies (3,295) + nADA frequencies (621) = 3,916. |

So "cohorts" is a defined, reproducible unit and we should adopt the paper's definition; "datapoints"
is not reproducible from the released files and most likely refers to a superset or an earlier
internal cut. The methods-page text should say this plainly, with the pin, rather than quietly showing
different numbers.

Revised A1 proposal: in `DATA.md` and on the methods page, print the paper's four abstract figures
beside our recomputed ones, state that 1,788 is reproduced exactly under the definition "distinct
exposed `cohort_group_id`", that 727 is one more than the 726 trial IDs in the release, and that 4,146
cannot be reconstructed from DS V1 1.0.0 at commit `f5a3812`. Do not adjust our numbers.

Revised A2 proposal: adopt **1,788** as the published exposed-cohort figure, since it is both the
paper's number and exactly reproducible, and show our own key-based count (1,974 unfiltered, 1,791
exposed) alongside it with the key definition. This makes the Explorer agree with its own source
publication on the one unit that matters most to the product's argument.
