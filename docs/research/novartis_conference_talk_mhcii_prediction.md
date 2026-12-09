# Novartis Conference Talk: MHC class II Prediction and LLM-Based Literature Mining (IgCheck)

This note lives in the Immunogenicity Explorer repository because the talk cites the same IDC
dataset this product is built on; see [`lessons_for_immunogenicity_explorer.md`](lessons_for_immunogenicity_explorer.md)
for what follows from it. The sibling notes referenced below (`reporting_gaps_and_hypotheses.md`,
`inference_and_comparison_designs.md`) belong to the immunogenicity evidence base in the
`software-factory` repository.

Source: 15 photographs of projected slides, taken 2026-10-13, stored outside this repository at
`/Users/schinto/Dev/adam/Novartis Slides/IMG_5952.HEIC` … `IMG_5966.HEIC`. The venue banner reads
"FESTIVAL OF …" (cut off in every frame). Several photos are duplicates or partial crops of the same
slide, so the 15 files cover **8 distinct slides**.

Status labels: **[slide]** = read directly off a slide, verbatim or near-verbatim; **[uncertain]** =
partly obscured, cropped, or blurred in every photo; **[inference]** = my reading, not stated on a slide.

Caveat for all of the below: this is a conference talk, not a peer-reviewed publication. None of the
internal numbers (12M peptides, 3.2M fine-tuning peptides, +10% AUC, 274,597 annotated peptides) have
a citable primary source attached. No spoken commentary was recorded; only the slides.

---

## 1. Framing: immunogenicity as a discovery problem, and the publication-bias argument

### Takeaway
The opening slide argues that published ADA data systematically understate the problem, because
high-immunogenicity programmes are discontinued during development and their ADA results stay
unpublished. The talk's conclusion follows from this premise: risk must be identified in discovery,
before clinical consequences become visible.

### Cited Findings
- **[slide]** Consequence spectrum, from least to most severe: no observable clinical consequence →
  altered pharmacokinetics (increased/decreased exposure, accelerated drug clearance) → reduced
  efficacy (direct neutralization, reduced durability of response) → adverse drug reactions (local
  inflammation, complement activation, immune-complex effects) → cross-reactivity with endogenous
  proteins (autoimmune effects). Attributed on the slide to refs [1,4]: Bray-French et al.,
  *J Pharm Sci* 2021;110:2575–2584, and Vaisman-Mentesh et al., *Front Immunol* 2020;11:1951.
- **[slide]** "4,146 ADA-related observations across 727 clinical trials, 1,788 cohorts and 218
  therapeutics in a standardized public dataset." Attributed to ref [3]: Agnihotri S et al.,
  *Front Immunol* 2026;17:1816949.
- **[slide]** Programme-failure examples named on the slide:
  - Pfizer — bococizumab: high-titer ADAs blunted LDL-C lowering; programme discontinued.
    (ref [5] Ridker PM et al., *N Engl J Med* 2017;376:1527–1539)
  - Eli Lilly — LY3415244: ADAs in all patients, anaphylaxis; trial terminated early.
    (ref [6] Hellmann MD et al., *Clin Cancer Res* 2021;27:2773–2781)
  - Aptevo — APVO414: neutralizing ADAs high, altered pharmacokinetics; study stopped.
    (ref [7] Aptevo Therapeutics, APVO414 phase 1 study, NCT02262910)
  - Novartis — brolucizumab: ADAs linked to intraocular inflammation and retinal vasculitis.
    (ref [8] Baumal CR et al., *Ophthalmology* 2020;127:1345–1359)
- **[slide]** "The true attrition burden remains hidden": published immunogenicity data are enriched
  for approved, lower-ADA therapeutics; high-immunogenicity programmes may be discontinued during
  development, while the corresponding ADA results often remain unpublished. Attributed to ref [2]:
  Tascedda S et al., *CPT Pharmacometrics Syst Pharmacol* 2026;15:e70184.
- **[slide]** Banner line across the bottom of the slide: "…risk needs to be identified and mitigated
  during discovery, before clinical consequences become visible." (left edge cropped in both photos)

### Inferences
- **[inference]** Novartis naming its own brolucizumab failure alongside three competitors' is a
  deliberate credibility move that sets up the closing "report transparently / share negative data"
  ask. The slide deck is structured as problem → own-fault admission → method → commitment.
- **[inference]** This slide is directly relevant to our own reporting-gap work: it is an industry
  statement of the same selection-bias mechanism, from the sponsor side. Cross-reference
  `reporting_gaps_and_hypotheses.md`.

### Verification (2026-12-09)
- **CONFIRMED, exact.** Ref [2]: Tascedda S, Hu Z, Grimm HP, Franssen LC. "Immunogenicity Publication
  Bias and Its Consequences for Predictive Models: A Call for Transparent Reporting."
  *CPT Pharmacometrics Syst Pharmacol* 2026 Feb;15(2):e70184. doi:10.1002/psp4.70184 (PMID 41603489).
  The abstract supports the slide's claim.
- **CONFIRMED.** Ref [3]: Agnihotri et al. The slide's four figures are the paper's own abstract
  figures, verbatim: "The IDC DS V1 contains 4,146 ADA-related datapoints spanning 1,788 cohorts,
  727 clinical trials, and 218 therapeutics." The paper says "datapoints", the slide "observations".
- **Caveat.** Those figures do not all reconcile with the released dataset DS V1 1.0.0 at the commit
  the Immunogenicity Explorer pins. See [`lessons_for_immunogenicity_explorer.md`](lessons_for_immunogenicity_explorer.md) §F.

### Gaps
- The slide asserts but does not quantify the publication bias — no estimate of how many discontinued
  programmes are missing from the public record.

---

## 2. Biology and the MAPPs assay

### Takeaway
Standard framing of the first steps of the T-cell-driven response, plus the MHC-Associated Peptide
Proteomics (MAPPs) workflow that supplies the internal training data for everything later in the talk.

### Cited Findings
- **[slide]** Left panel: dendritic cells present peptides from the antibody on MHC II; TCR
  recognition activates the T cell.
- **[slide]** Right panel, MAPPs workflow: healthy donors → donor genotyping / allele identification
  (examples shown: HLA-DRB1*01:01, HLA-DQB1*05:01) → dendritic cells incubated with the
  biotherapeutic → MHC-II presentation and peptide elution → LC-MS/MS → identified peptides.

### Gaps
- No assay-performance numbers (donor counts per experiment, peptide recovery, reproducibility) on
  this slide. Donor count appears only later (36 donors, section 3).

---

## 3. Benchmarking MHC class II prediction models

### Takeaway
The team built an internal MAPPs corpus of ~12M peptides, deduplicated it aggressively to avoid data
leakage, generated matched negatives, and benchmarked three public models. HLAIIPred (a cross-attention
transformer from Pfizer) won on every allele tested.

### Cited Findings
- **[slide]** Internal dataset: "~12M peptides from 36 [donors], [collect]ed over more than 15 years."
  (left edge of the slide cropped; the word before "ed over" is not legible — **[uncertain]**)
- **[slide]** Redundancy pyramid: 12M total → 9.5M with alleles → 0.65M unique peptides → 0.37M unique
  clusters. Clustering with cd-hit at >0.85 similarity.
- **[slide]** Bar chart "peptides per DRB allele by zygosity (top 10 alleles)", split homozygous vs
  heterozygous donors; homozygous contributions are visibly small. Allele labels partly cropped
  (…3:01, 01:01, 11:01, 04:01, 13:02, 11:04, 04:04).
- **[slide]** Negative data generation, three steps: (1) randomly sample peptides from SwissProt
  proteins, (2) match length and amino-acid distribution, (3) exclude exact overlaps with positive data.
- **[slide]** Models compared:
  - NetMHC2pan [1,2] — ensemble of single-hidden-layer neural networks, trained on ~7M public peptides.
  - MixMHC2pred [3] — probabilistic model with two neural networks, trained on ~0.6M public peptides.
  - HLAIIPred [4] — cross-attention transformer (Pfizer), trained on ~0.8M peptides.
- **[slide]** Headline: "HLAIIPred outperforms all models on all alleles." AUC bar chart over alleles
  01:01, 03:01, 07:01, 11:01, 13:01, 15:01. Read off the chart (**[uncertain]**, ±0.01): hlaiipred
  ≈ 0.89, 0.95, 0.89, 0.86, 0.84, 0.87; netmhc2pan ≈ 0.83, 0.90, 0.78, 0.74, 0.69, 0.76;
  mixmhc2pred ≈ 0.83, 0.90, 0.77, 0.78, 0.71, 0.73.
- **[slide]** References listed: 1. Reynisson B et al., NetMHCpan-4.1 and NetMHCIIpan-4.0,
  *Nucleic Acids Res* 2020. 2. Nilsson JB et al., *Sci Adv* 2023. 3. Racle J et al., Robust prediction
  of HLA class II epitopes by deep motif deconvolution, *Nat Biotechnol* 2019. 4. Haghighatlari M
  et al., HLAIIPred: cross-attention mechanism for modeling HLA class II–peptide interactions,
  *Commun Biol* 2025.

### Inferences
- **[inference]** The interesting result is not that a transformer wins, but that it wins while trained
  on roughly a tenth of NetMHC2pan's data — architecture over corpus size at this scale.
- **[inference]** Reporting AUC only is a weakness. MHC-II binder prediction on sampled negatives is
  strongly imbalanced; precision-recall AUC would be the more informative metric and is not shown.

### Gaps
- No confidence intervals or cross-validation spread on the benchmark AUCs.
- The negative-sampling ratio (negatives per positive) is not stated, which makes the AUC values hard
  to compare against the models' published numbers.

---

## 4. Fine-tuning on internal data

### Takeaway
Fine-tuning the chosen model on 3.2M internal peptides added **+10 ± 5 % AUC per allele**. The slide
also shows that the negative-sampling strategy materially changes the score distribution — i.e. the
reported performance of any such model is partly an artefact of how negatives were drawn.

### Cited Findings
- **[slide]** Procedure: (1) take all unique peptides per allele (3.2M), (2) filter alleles with known
  pseudo-sequences, (3) split into a held-out set (10%) and 5-fold cross-validation; **use cd-hit to
  prevent data leakage** (bolded on the slide).
- **[slide]** Per-allele AUC gain, pre-trained vs fine-tuned: 01:01 +6.2%, 03:01 +3.5%, 07:01 +6.3%,
  11:01 +9.7%, 13:01 +13.0%, 13:02 +19.9%, 15:01 +10.6%.
- **[slide]** Summary figure: "+10±5% AUC gain per allele after fine-tuning on 3.2M internal peptides."
- **[slide]** Density plot "Different performance on differently sampled negative data", comparing
  negative-sample types `random_proteome`, `protein_matched`, `aa_matched` across the prediction-score
  axis, with a "not binders | binders" divider. The `aa_matched` negatives sit much further to the
  right (higher scores) than `random_proteome` — i.e. they are the harder negatives.

### Inferences
- **[inference]** The largest gains are on the rarer alleles (13:02 +19.9%, 13:01 +13.0%) and the
  smallest on the best-covered one (03:01 +3.5%). Internal data is buying allele coverage, not general
  model quality — consistent with the public corpora being skewed toward common alleles.
- **[inference]** The negative-sampling panel is the methodological heart of the deck: it implies that
  cross-paper AUC comparisons of MHC-II predictors are largely meaningless unless the negative-sampling
  procedure matches. Relevant to `inference_and_comparison_designs.md`.

### Gaps
- Which model was fine-tuned is not stated on this slide. HLAIIPred is the obvious candidate given the
  previous slide, but the slide does not say so — **[uncertain]**.
- The ±5% is presented without saying whether it is SD across alleles or across CV folds.

---

## 5. Integration into the discovery pipeline

### Takeaway
"From cool to tool." The MHC-II prediction models are deployed directly into the biologics discovery
platform, running in silico screening *before* production and characterization.

### Cited Findings
- **[slide]** Pipeline arrow: Design / display → **In silico screening** (highlighted; "Models run here
  before production and characterization") → production of predicted candidates → functional assays.
  The axis beneath runs from "Earlier prediction" to "Later, costlier assays".
- **[slide]** Closing line: "Models only **create value** once they are **integrated** — the earlier
  immunogenicity is predicted, the more risk and cost can be avoided."

### Gaps
- No numbers on realized impact: no candidate counts screened, no deprioritization rate, no cost or
  cycle-time saving. The value claim is asserted, not evidenced.

---

## 6. The gap: MHC II presentation ≠ immunogenicity

### Takeaway
Bridging slide. Presentation on MHC II does not by itself predict an immune response; the T-/B-cell
epitope knowledge that would close the gap is scattered across millions of published articles.

### Cited Findings
- **[slide]** "Predicting T-/B-cell epitopes is challenging, but essential for immune response
  prediction."
- **[slide]** "There is a lot [of] knowledge in the literature about epitopes and immune response.
  However, finding the relevant peptide means searching across millions of published articles."

---

## 7. IgCheck: the literature-mining pipeline

### Takeaway
A five-stage pipeline that turns the published literature into a searchable, context-annotated peptide
database. Regex does the extraction; an LLM does validation, summarization and classification; BLAST
serves user queries.

### Cited Findings
- **[slide]** Stage 1 — combine literature: PMC, PubMed, Springer, Wiley. "Total ~50M articles +
  supplemental data."
- **[slide]** Stage 2 — filter relevant papers by keywords, e.g. T cell, immune response, MAPPs,
  mimicry.
- **[slide]** Stage 3 — peptide detection by regex extraction rules, yielding (source, potential
  peptide) pairs. "Exact peptide, paper and position are input to LLM."
- **[slide]** Stage 4 — validation and context enrichment with an LLM, explicitly **Claude Sonnet 4.5
  and Haiku**. Output adds a context column per (source, peptide): examples shown are "human",
  "HLA bind", "B cell epit." The slide states: article summarization, peptide summarization, and
  classification based on **33 pre-defined categories** (examples given: "organism name",
  "is_biotheraputic" — sic, misspelled on the slide).
- **[slide]** Stage 5 — BLAST-based search for user-defined peptides, returning similarity score,
  alignment length and mismatch count. The example shows a user sequence aligned against an IgCheck
  match with two highlighted mismatch positions.

### Inferences
- **[inference]** The architecture is deliberately conservative: deterministic regex for the extraction
  that must not hallucinate (the peptide string itself), LLM only for judgement and context. The LLM
  is given the exact peptide, paper and position, so its task is verification rather than retrieval.
  This is the same split we should hold ourselves to for any extraction work in this evidence base.
- **[inference]** Two model tiers (Sonnet for the hard calls, Haiku presumably for bulk classification)
  implies a cost-driven routing step that the slide does not describe.

### Gaps
- The 33 categories are not listed; only two examples are shown.
- No statement on cost, runtime or token volume for processing 600K papers (see section 8).
- No description of how regex false positives (ordinary words that look like peptide strings) are
  handled beyond "LLM validates".

---

## 8. IgCheck results and benchmark

### Takeaway
274,597 annotated peptides extracted from 20K papers (of >600K processed). A manual gold-standard
benchmark over >1500 peptides shows strong performance on text and tables and **poor recall on
figures (0.53 ± 0.31)** — reported openly on the slide.

### Cited Findings
- **[slide]** "Extracted from 20K papers published after 2021, out of more than 600K processed."
- **[slide]** "igcheck: Peptides with Annotation per Group (total = 274,597)":
  Biotherapeutic 23.5k (8.6%), Autoimmune Disorder 22.3k (8.1%), T Cell 90.3k (32.9%),
  B Cell 35.3k (12.9%), MHC Binder 78.1k (28.5%), Mimicry 11.5k (4.2%).
  (Percentages sum to >100%, so a peptide can carry several annotations — **[inference]**.)
- **[slide]** Source-organism pie: human 22.8%, virus 20.4%, Unknown 19.1%, animal 14.9%,
  bacterium 8.2%, protist 7.4%, plant 5.7%. Slide comment: "A lot of peptides originate from human and
  SARS-CoV-2 sources, reflecting the post-2021 literature bias."
- **[slide]** Benchmark against >1500 manually extracted and annotated peptides, precision / recall
  with error bars:
  - Text: precision 0.91 ± 0.02, recall 0.95 ± 0.04
  - Tables: precision 0.88 ± 0.10, recall 0.96 ± 0.04
  - Figures: precision 0.75 ± 0.24, recall 0.53 ± 0.31

### Inferences
- **[inference]** Figures are the known blind spot and the error bars there are enormous (recall
  0.53 ± 0.31 is barely distinguishable from chance on some documents). Any downstream claim of
  "complete" literature coverage is bounded by this.
- **[inference]** The post-2021 cutoff plus the SARS-CoV-2 skew means the database is not a
  representative sample of epitope literature; it is a sample of recent epitope literature. For
  biotherapeutic-specific questions, the relevant subset is the 23.5k biotherapeutic peptides, i.e.
  under 9% of the corpus.

### Gaps
- Why 20K of 600K papers yielded peptides is not explained — keyword filter, regex hit rate, or both.
- No inter-annotator agreement for the manual gold standard.
- No breakdown of how much of the 274,597 total came from text vs tables vs figures, which would let
  one weight the per-modality scores into an overall error estimate.

---

## 9. Worked example: adalimumab GIRNYLAWY and a possible shared epitope with atezolizumab

### Takeaway
End-to-end demonstration: HLAIIPred predicts a peptide, IgCheck finds the primary evidence with the
exact location in the article, and a second peptide from a different antibody matches the same article
— presented as a potential shared epitope.

### Cited Findings
- **[slide]** "GIRNYLAWY is [a] peptide from adalimumab (highly immunogenic Ab) predicted to bind to
  multiple alleles by HLAIIPred."
- **[slide]** IgCheck record for ASQGIRNYLAWYQQ: "This 14-mer peptide is a truncated form of the L18-39
  peptide from adalimumab's light chain CDR-L1 region. It was identified via mass spectrometry as being
  naturally processed and presented on HLA-DR molecules by dendritic cells." Record columns:
  T Cell Epitope = Predicted, B Cell Epitope = –, MHC Binder = Confirmed, Peptide Source = "table on
  page 5".
- **[slide]** Supporting article: Makuch M, van Beek J, Wijbrandts CA, Aalbers M, Stas P, Meijer AB,
  ten Brinke A, Rispens T, Tak PP, Wolbink G, Schuurman J, Parren PWHI — "The TNFα-binding domain of the
  therapeutic antibody adalimumab elicits CD4 T-cell responses in rheumatoid arthritis patients."
- **[slide]** The article's Table 3 ("Analysis of adalimumab-derived, HLA-DR-bound peptides by mass
  spectrometry") is shown with the matching entry circled, columns H41-62 and L18-39, donors 1 and 2.
  L18-39 column entries for donor 2 include RASQGIRNYLAWYQQK, ASQGIRNYLAWYQQK, ASQGIRNYLAWYQQ and
  SQGIRNYLAWYQQK.
- **[slide]** "Article is one click away with exact location of peptide extracted -> Quick confirmation
  of extraction and context."
- **[slide]** Second finding, text partly cropped on the left in the only photo that shows it:
  "[…] is peptide from **atezolizumab** (highly immunogenic Ab) predicted by HLAIIPred -> search in
  IgCheck -> fou[nd] […] match to the **same article about adalimumab** -> potential shared epitope!"
  The atezolizumab peptide's own sequence is cut off in the photo — **[uncertain]**.

### Inferences
- **[inference]** The "known" half of the example (adalimumab) validates the pipeline; the "novel" half
  (atezolizumab) is the actual claim, and it is the weakest-evidenced item in the deck: a sequence
  similarity hit against one article, with no experimental follow-up shown.

### Verification (2026-12-09)
- **CONFIRMED and completed.** Makuch M, van Beek J, Wijbrandts CA, Aalbers M, Stas P, Meijer AB,
  ten Brinke A, Rispens T, Tak PP, Wolbink G, Schuurman J, Parren PWHI, **van Ham SM**.
  *Front Immunol* 2025;**16**:1549781. doi:10.3389/fimmu.2025.1549781 (PMID 40688071). The slide omits
  the journal, year and DOI entirely, and drops the last and corresponding author.
- **CONFIRMED.** Table 3 exists with exactly the caption shown; all five quoted peptide sequences are
  genuinely in it. The source light-chain peptide is RVTITC**RASQGIRNYLAWYQQK**.
- **Narrower than the slide implies.** The L18-39 light-chain family was eluted from **one of five**
  MS donors (donor 2); the H41-62 heavy-chain family from **four of five**. The five MS donors are
  healthy monocyte-derived-DC donors, not the RA patients; the T-cell work used 11 adalimumab-treated
  RA patients and 11 HLA-matched healthy controls.

### Gaps
- The atezolizumab peptide sequence and the similarity/mismatch numbers from the BLAST step are not
  readable in any photo.

---

## 10. Stated takeaways and next steps

### Cited Findings — "What we have learned"
- **[slide]** "Immunogenicity is a discovery problem — not only a clinical one. Report risks,
  uncertainty and failures transparently."
- **[slide]** "Not all SOTA models perform well on the internal data. Always thoroughly benchmark any
  methods on your own data, carefully address data leakage problem."
- **[slide]** "Including internal data improves prediction. Fine-tuning on 3.2M peptides added
  +10±5% AUC per allele."
- **[slide]** "GenAI can dramatically accelerate evidence discovery. The literature is rich — but human
  review and proper benchmarking remain essential."
- **[slide]** "AI creates value only when it is integrated. Run prediction early in discovery, the
  earlier the better."

### Cited Findings — "What we do next"
- **[slide]** "Join forces — share curated positive and negative data, including clinical and
  pre-clinical data across companies."
- **[slide]** "Report transparently — standardize disclosure of models, negative-data choices,
  uncertainty and benchmark results."
- **[slide]** "Scale with human oversight — AI models are powerful; automate their integration wherever
  possible, monitor performance closely, and keep human checks in place."

---

## Open questions this deck does not answer

1. **Prospective clinical validation.** Nothing links model scores to observed ADA rates in humans.
   The entire evaluation is retrospective MHC-II binding AUC against MAPPs-derived labels. The talk's
   own slide 6 concedes that presentation ≠ immunogenicity, which makes the missing link conspicuous.
2. **PR-AUC and calibration.** AUC only, on an imbalanced task with synthetic negatives.
3. **Which model was fine-tuned**, and whether the +10% holds on the held-out 10% as well as in CV.
4. **Cost and throughput** of the 600K-paper IgCheck run, and the Sonnet/Haiku routing rule.
5. **Figure extraction.** Recall 0.53 ± 0.31 is the pipeline's stated weak point; no mitigation plan
   is given.
6. **The shared-epitope claim** (adalimumab/atezolizumab) has no experimental follow-up in the deck.

## Relevance to this evidence base

- Section 1 is an industry-side statement of the same selection bias we document in
  `reporting_gaps_and_hypotheses.md`, including a sponsor naming its own failed programme.
- Section 4's negative-sampling panel is a concrete argument that cross-study comparisons of predictor
  performance need matched negative-sampling procedures — see `inference_and_comparison_designs.md`.
- Section 7's regex-extraction / LLM-validation split, with a manually annotated benchmark reported
  per modality including the bad numbers, is a usable template for our own extraction work.
- Converted JPEGs from this session were written to a scratchpad directory and are not durable; the
  HEIC originals remain at the path given at the top of this file.
