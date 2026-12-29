# Published ADA ranges and immunogenicity risk models: what the literature says for this Explorer

Background research note. **Not binding.** Per `AGENTS.md`, a spec is never derived from these notes;
nothing below is a proposal to change `specs/`, and several items are recorded precisely because they
should *not* change the product.

Sibling note: [`lessons_for_immunogenicity_explorer.md`](lessons_for_immunogenicity_explorer.md).

Evidence is tagged as in the sibling note: **[paper]** what a source actually states, with the figure
or sentence; **[project]** the file or spec requirement it touches; **[check]** a claim I reproduced
against data, with the result. Where a secondary source misreports a primary one, that is recorded
too, because it bears on how such sources should be used here.

## Sources read

All four were read in full text, not from abstracts or from a secondary summary.

| Source | Identifier |
|---|---|
| Kuriakose, Chirmule & Nair, *Immunogenicity of Biotherapeutics: Causes and Association with Posttranslational Modifications* | *J Immunol Res* 2016;2016:1298473, doi [10.1155/2016/1298473](https://doi.org/10.1155/2016/1298473), PMID 27437405 |
| Rose, Shuaib, Wigbers, Khalifa, Kierzek & van der Graaf, *Towards new approach methodologies for biological therapeutics: a novel model-informed metric to assess immunogenicity risk* | *Front Immunol* 2025;16:1677925, doi [10.3389/fimmu.2025.1677925](https://doi.org/10.3389/fimmu.2025.1677925), PMID 41256850 |
| Villanueva-Flores, Sanchez-Villamil & Garcia-Atutxa, *AI-driven epitope prediction: a systematic review, comparative analysis, and practical guide for vaccine development* | *npj Vaccines* 2025;10:207, doi [10.1038/s41541-025-01258-y](https://doi.org/10.1038/s41541-025-01258-y), PMID 40885731 |
| FDA, *Immunogenicity Assessment for Therapeutic Protein Products* (risk-based approach) | Final, August 2014, docket FDA-2013-D-0092 |

The Explorer's Methods page already cites the **other** FDA document, *Immunogenicity Testing of
Therapeutic Protein Products — Developing and Validating Assays for Anti-Drug Antibody Detection*
(Final, February 2019, docket FDA-2009-D-0539). That is the one whose scope statement names
"screening assays, confirmatory assays, titration assays, and neutralization assays".
**[project]** `src/ida/templates/methods.html`, reference `[3]`. The citation is correct as it
stands; the 2014 guidance describes the risk-based approach and says nothing about assay tiers.
The two are easy to confuse and have been confused in secondary sources (see the last section).

## A. External corroboration of the product's central claim

The Explorer exists to make visible that one molecule shows very different ADA rates depending on
clinical context. Until now that claim is carried by the interface's design and by the dataset
itself. Two of the sources above document it independently, in peer-reviewed form.

**A1. Thirteen molecules with published across-study ranges.** **[paper]** Rose et al., Table 1,
gives for each drug the ADA incidence in a matched comparator study and the range reported across
multiple clinical trials:

| Drug | Comparator study (%) | Range across studies (%) |
|---|---|---|
| Adalimumab | 50 | 0 – 95.9 |
| Tocilizumab | 0.8 | 0 – 91.9 |
| Natalizumab | 9.1 | 3 – 92 |
| Infliximab | 35 | 5.1 – 61 |
| Bococizumab | 48 | 7 – 50.3 |
| Ustekinumab | 2.3 | 2.3 – 48.2 |
| Certolizumab pegol | 25.3 | 3.1 – 37 |
| Rituximab | 23 | 5.5 – 37 |
| Ixekizumab | 17.4 | 5 – 17.4 |
| Bevacizumab | 2.5 | 0 – 16.1 |
| Etanercept | 6.9 | 0 – 14.1 |
| Trastuzumab | 0.3 | 0 – 10 |
| Secukinumab | 0 – 1 | 0 – 2.3 |

The paper states it directly: "considerable variability in ADA incidence was reported across
different clinical trials for the same drug".

**A2. One molecule, three indications, in one table row.** **[paper]** Kuriakose et al., Table 1,
records infliximab as Crohn's disease 10%, psoriatic arthritis 15%, psoriasis 36–51%. This is the
clearest single published instance of the Explorer's thesis, because the context axis is named in
the source rather than inferred.

The same table also mixes percentages with raw fractions in the neutralising-antibody column
(vedolizumab 4% binding but `33/56` neutralising; secukinumab 0.4% and `3/10`; belimumab 4.8% and
`3/11`). Worth knowing when the table is used as a reference: the two columns are not uniformly
typed. Its widely quoted adalimumab figure of 5–89% appears in **both** the binding and the
neutralising column, which is most likely a table artefact, and the range spans several cited
studies rather than being a within-study finding. It should not be quoted as the latter.

**A3. What this does and does not license.** These ranges are per molecule. `/overview` aggregates
across products, so they are reference material for a per-therapeutic view, not for Overview.
**[project]** Spec 005 already defines that view — "Explore the clinical immunogenicity evidence for
one assessed active substance (INN) … explore study, product, indication and route context across
linked panels". Whether a published range belongs there as a reference marker is a spec question and
is not answered here.

## B. Context factors, with the direction the literature reports

**B1. Dose, and it runs counter to intuition.** **[paper]** Kuriakose et al.: "lower doses are
generally more immunogenic than higher doses, as typically seen with mAbs where the phenotype is
more tolerogenic", evidenced by a primate study of adalimumab in which 16/16 animals developed a
response at low dose against 2/16 at high dose. **[paper]** Rose et al. independently: doubling the
dose amount or halving the dosing interval reduced the fraction of virtual subjects with
[ADA]:[drug] above 1 **for all** drugs simulated. Two independent sources, same direction.

**[project]** Spec 004 C4 and the Methods supplement already state that "arms can differ in dose and
schedule" without giving a direction. A reader who meets a low-dose cohort with a high ADA rate will
otherwise read it as a dosing error. Note that a dose *axis* is not available: `Dosing Description`
and `Therapeutic Dosing Schedule Description` are free text, and both Spec 005 and Spec 008 exclude
a dose conversion ("No derived observation day, dose or interval: register these as follow-up work
only"). Any use of this finding is a sentence, not a chart.

**B1a. Measured: why a numeric dose axis is not available, and what is.** **[check]** Run against the
pinned IDC release fetched with `scripts/fetch_data.py`, which verified all SHA-256 digests against
the trusted values before loading; `clinical_trials.csv`, 3,334 rows. The raw data is gitignored and
not committed.

`Dosing Description` is prose, not a field: 99.2% filled, 1,681 distinct values, median 199
characters, p90 655, maximum 1,757. `Therapeutic Dosing Schedule Description` is more compact — 93.3%
filled, median 64 characters — but is a regimen narrative rather than a quantity:

| Property of the schedule cell | Share of 3,109 nonblank cells |
|---|---|
| two or more numbers | 84.7% |
| four or more numbers | 48.7% |
| contains a newline (several drugs or phases in one cell) | 34.6% |
| mg, flat | 54.4% |
| mg/kg | 27.7% |
| mg/m² | 14.8% |
| **mixes two or three of those unit systems in the same cell** | **16.7%** |
| no recognised unit at all | 19.6% |

Three incompatible unit systems coexist, and one cell in six carries more than one. Converting mg to
mg/kg needs a body weight; mg/m² to mg/kg needs weight and height. That is exactly the computation
PIPELINE.md declines to store as `Dose for a 70 kg person`, "because it is a rule over these two
values and belongs in code that can be re-run".

The decisive finding is attribution rather than units: **the assessed INN appears in the schedule
cell in only 72.6% of rows that name an INN.** In more than one row in four it is not possible to say
which of the listed doses belongs to the molecule whose ADA rate the row reports. With cells such as
"Atezolizumab 840 mg / lenalidomide 10 mg od orally / obinutuzumab 1000 mg", combination therapy is
the ordinary case in this corpus, not an edge case. A numeric dose axis would therefore manufacture
values where the source gives prose. **[project]** Spec 005 line 97, "do not parse dose, schedule or
assay prose", is supported by the data and not merely a cautious default.

An **ordinal** comparison inside one trial needs no conversion at all — only the same drug, the same
unit, the same trial and different numbers. Of **474** trial × assessed-INN groups with at least two
arms, **74 (15.6%)** are dose-orderable on those terms, and they are dose-ranging studies:
ofatumumab 0.3 / 3 / 30 / 60 / 100 mg; tanezumab 1 / 2.5 / 10 / 20 mg; otelixizumab 1.5 / 3 / 4.5 mg;
ustekinumab 45 / 90 mg. That is the only configuration in which the published dose finding is
testable at all, since neither source claims anything about milligrams across products.
**[project]** It is also already the `within-trial contrast` design tier that Spec 004 C4 defines; it
is the dose dimension that is absent, not the form.

Two limits of this measurement. The 15.6% is a floor, not a ceiling: the test required the INN to be
named in the cell and exactly one distinct number per arm, so curation would recover more, for
instance where the assessed drug is the trial's only drug and therefore goes unnamed. And the
grouping used `Trial Arm Description`, because `clinical_trials.csv` carries no arm ID column while
Spec 004 refers to a parsed arm ID obtained elsewhere; the secukinumab group reads
"150 mg, 150 mg, 300 mg, 300 mg", where that description is not unique. Whether 74 groups justify a
spec is a judgement and not a measurement, and **[project]** Spec 004 owner decision 4 places
curation in a follow-up spec with co-medication first in any case.

**B2. Route of administration, including a published dissent.** **[paper]** Kuriakose et al. rank
the probability of an immune response as subcutaneous > intramuscular > intranasal > intravenous,
with a mechanism (SC localises and prolongs exposure near lymph nodes and antigen-presenting cells).
The same section records that this is contested: "Schellekens argues that the immune reaction is not
predicated by route of administration but rather is inherent in a therapeutic molecule itself".
**[project]** Relevant to Spec 004 C4, whose whole SC/IV construction rests on route mattering. The
dissent does not undermine the panel — C4 claims no causation — but it should be known before the
route is described anywhere as settled.

**B3. Co-medication.** **[paper]** Rose et al. model methotrexate co-medication explicitly, with an
estimated IC50 of 283 nM capturing the reduction in ADA incidence across high, medium and low
methotrexate doses. **[project]** `Co-administered drugs` is among Spec 004's context fields; Spec
005 lists "co-medication classification" as a non-goal. Recorded as background only.

**B4. Immune status as a confounder of indication.** **[paper]** Kuriakose et al.: "patients with
impaired immune systems (e.g., cancer patients receiving chemotherapy) may be less likely to develop
antibodies to therapeutic proteins than immunocompetent individuals". Indication therefore carries
immune competence as well as disease, which is one reason indication category is informative and
also one reason it must not be read causally.

**B5. Target class.** **[paper]** Kuriakose et al.: "antibodies directed at cell surface markers are
deemed to have a higher risk of immunogenicity than those against soluble factors", with
internalisation and presentation by the target cell offered as a possible mechanism, explicitly not
established. Target localisation is a property of the target rather than of the patient, so it is
derivable from public sources. Recorded as an observation about the literature, not a proposal.

**B6. Product quality.** **[paper]** Kuriakose et al.: 50% of children treated with the first
clinical-grade human growth hormone developed an immune reaction, attributed to 40–70% aggregate
content; improved purification brought aggregates below 5% and slowed antibody onset. This is the
strongest clinical anchor in the source for the aggregation pathway.

## C. What the Explorer already does that the literature confirms

Recorded so that none of it is proposed again.

**C1.** **[project]** Spec 004 C6 names as uncaptured: structured numeric assay sensitivity,
tolerance and cut point, drug concentrations, patient-level persistence, HLA, and product quality.
That list matches, almost item for item, the gap list these sources imply — Kuriakose's
product-quality causes (B6) and Rose et al.'s HLA genetics and drug concentrations. The project
arrived at it independently.

**C2.** **[project]** The Methods page states that the observations are cohort-level frequency at a
timepoint, not patient-level incidence, and that they cannot directly validate an epitope predictor.
Both sources confirm the boundary: public labels, product information and registry entries report
proportions, never individuals.

**C3.** **[project]** Spec 004 C5 notes that newer drug-tolerant assays can detect more ADA, so
changes over calendar time may reflect measurement. **[paper]** Rose et al. show why this is not
theoretical: the ADA positivity threshold frequently has to be *assumed* at the FDA minimum
recommended sensitivity of 100 ng/mL because the clinical study does not report it.

**C4.** **[project]** Spec 004 C4's two-sided layout — an across-study distribution beside a
within-trial contrast for the same INN — is the product's argument drawn rather than asserted.
Nothing in these sources suggests a better presentation of it.

## D. What should not change

**D1. No model descriptors on the public site.** The ADAM prototype's Explainable Boosting
Classifier and its per-feature shape functions do not belong on any page of this product, for four
independent reasons, any one of which would be sufficient:

1. **Provenance and licence.** The prototype is trained on the internal RADAR spreadsheet, which
   must not reach any repository. Four of its nine active descriptors cannot be published at all:
   `immunogenicity_risk (GRAF II)` is internal and out of scope; `OASis_percentile_min` comes from
   TABS/NaturalAntibody under CC BY-NC 4.0 and is barred from this site; the two `in_silico_*Fv*`
   descriptors require sequences that are also out of scope.
2. **A frozen spec already excludes it.** Spec 005's non-goals name "multivariate model" and
   "epitope analysis" directly, alongside "ranking" and "clinical advice".
3. **A shape function is a ranking device by construction.** It assigns each feature value a
   contribution to risk, summed across features — a ranking of molecules stripped of clinical
   context, which the data rules prohibit.
4. **It cannot carry the page's evidence.** Every Overview panel shows paired counts, a
   count-derived percentage and a 95% Wilson interval, verified by recount. A model curve has
   neither denominator nor interval.

**D2. No prediction-performance figures beside measured rates.** Rose et al.'s predictive results are
instructive for modelling work and misleading next to observed data. For the record, and for
internal use only: across 13 drugs the model predicted whether ADA reduces plasma concentration
correctly in 10 cases, but ADA *incidence* poorly — adalimumab observed 50% against 3.2% predicted,
trastuzumab 0.3% against 44.8%, bevacizumab 2.5% against 37.2%; only 2 of 7 low-immunogenicity drugs
were correctly predicted as low, with 5 of 7 overpredicted. The paper's own conclusion is that
incidence is the harder target and clinical relevance the tractable one.

**D3. The epitope-prediction review is about vaccines.** Villanueva-Flores et al. concerns vaccine
antigen and epitope prediction, where immunogenicity is the goal. Its conclusions do not transfer to
anti-drug antibody incidence and it should not be cited here as though they did.

**D4. Nothing from TABS/NaturalAntibody.** CC BY-NC 4.0; read locally, never copied into this
repository, `data/`, or the deployed site.

## E. A caution about secondary sources

All four sources above were reached through a promotional article on a course-selling site. The
article's reference list was sound; its text was not. Two specific failures, recorded because they
are the kind that survives into a citation:

- It attributed "benchmark ROC-AUC values near 0.98 for tools such as MUNIS" to Villanueva-Flores et
  al. **[check]** The string `0.98` does not occur anywhere in that paper's 102,941 characters of
  article text. The paper's actual claim for MUNIS is "26% higher performance than the best prior
  algorithm"; the AUCs it does report are 0.945 for a B-cell model, ~0.85 for NetBCE and ~0.59–0.70
  for Deepitope.
- It reported that "only about 6% to 32% of top-ranked predicted antigens elicited measurable T-cell
  responses once anyone ran them in the clinic". **[check]** The figure exists but concerns something
  else: "only about 6–32% of top-ranked **neoantigens** predicted to bind **HLA-A\*02:01** elicit
  measurable T-cell responses", from high-throughput studies, not the clinic. The paper's very next
  sentence — "However, clinical trials involving neoantigen-based vaccines have reported more
  favorable outcomes" — was omitted.

It also cited the August 2014 FDA guidance for a point about screening versus confirmatory positives,
which that document does not make; the February 2019 assay guidance does.

**Practical consequence for this repository:** take the reference list from such a source and verify
every figure against the primary document before it enters a note, a template or a commit message.
This is the same discipline the pipeline applies to data, applied to literature.
