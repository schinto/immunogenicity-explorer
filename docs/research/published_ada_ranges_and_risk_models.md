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

Read in full text, not from abstracts or from a secondary summary, except where marked
otherwise in the last column.

| Source | Identifier | Read |
|---|---|---|
| Kuriakose, Chirmule & Nair, *Immunogenicity of Biotherapeutics: Causes and Association with Posttranslational Modifications* | *J Immunol Res* 2016;2016:1298473, doi [10.1155/2016/1298473](https://doi.org/10.1155/2016/1298473), PMID 27437405 | to §5.1 |
| Rose, Shuaib, Wigbers, Khalifa, Kierzek & van der Graaf, *Towards new approach methodologies for biological therapeutics: a novel model-informed metric to assess immunogenicity risk* | *Front Immunol* 2025;16:1677925, doi [10.3389/fimmu.2025.1677925](https://doi.org/10.3389/fimmu.2025.1677925), PMID 41256850 | full |
| Villanueva-Flores, Sanchez-Villamil & Garcia-Atutxa, *AI-driven epitope prediction: a systematic review, comparative analysis, and practical guide for vaccine development* | *npj Vaccines* 2025;10:207, doi [10.1038/s41541-025-01258-y](https://doi.org/10.1038/s41541-025-01258-y), PMID 40885731 | full |
| FDA, *Immunogenicity Assessment for Therapeutic Protein Products* (risk-based approach) | Final, August 2014, docket FDA-2013-D-0092 | landing page |
| Wang, Wang, Hon, Zhou, Fang & Ahn, *Evaluating and Reporting the Immunogenicity Impacts for Biological Products — a Clinical Pharmacology Perspective* | *AAPS J* 2015;18(2):395–403, doi [10.1208/s12248-015-9857-y](https://doi.org/10.1208/s12248-015-9857-y), PMID 26721560 | full |
| Saxena, Janik, Krantz, St-Pierre, Jadhav, Michaut & Bender, *ADA assays for high-dose biologics: redefining drug tolerance through clinical insights* | *Bioanalysis* 2026;18(7):593–605, doi [10.1080/17576180.2026.2690269](https://doi.org/10.1080/17576180.2026.2690269), PMID 42390068 | to §3.1 |
| Stader, Liu, Derbalah, Momiji, Pan & Gardner, *A Physiologically Based Pharmacokinetic Model Relates the Subcutaneous Bioavailability of Monoclonal Antibodies to the Saturation of FcRn-Mediated Recycling in Injection-Site-Draining Lymph Nodes* | *Antibodies* 2024;13(3):70 | **search summary only, not read** |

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

A further reason not to read such a gradient as biology is given in **F4** below: the assay's drug
tolerance pushes measured ADA in the same direction as the biological dose effect, so the two are
confounded in observational data and cannot be separated without the assay and drug-concentration
information that Spec 004 C6 records as uncaptured. **F4a measures that information and finds none of
it**, so with this release the question is closed rather than deferred; these 74 groups are recorded
as a measurement of the data, not as a candidate panel. Section H1 measures the one context quantity
that does arrive complete and needs no parsing, which is where a numeric axis would have to start
instead.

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
   descriptors are derived quantities whose method is not published here. Their *input* is
   available: **[check]** IDC ships `data/idc/sequences.csv` — 222 chains, 122 INNs, every row
   carrying an amino acid sequence with its `Sequence Source` (Thera-SAbDab, IMGT, WHO INN lists,
   DrugBank, NCATS), fetched and digest-verified by `scripts/fetch_data.py` like every other table.
   75 of the 111 INNs assessed for ADA in `clinical_trials.csv` have a sequence, covering 2,783 of
   the 3,281 rows with a valid x/n pair (84.8%); `therapeutics.csv` adds `Antibody Backbone`,
   `Fc Modifications`, `Species`, `Protein Modality`, `Target(s)` and `Mechanism of Action`. Spec
   005's "No sequence calculations" is therefore a statement about *scope*, not about availability,
   and should not be read as one. The structural objection is in G5; it does not depend on access.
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

**D5. The descriptor state of the art does not change D1.** Newer antibody-specific descriptor
families — language-model embeddings, Tregitope filters, surface and paratope metrics, repertoire
distances — were checked against D1 in section G and strengthen reason 1 and reason 3 rather than
weakening any of the four. Section G5 records why, and section G6 records how such material may be
used at all.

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

## F. Pharmacokinetics, ADME and the measured rate

Three couplings, not one. The third is not biology at all and bears most directly on this dataset.

**F1. ADA change drug exposure.** **[paper]** Wang et al. 2016 reviewed the prescribing information
and FDA clinical pharmacology reviews of 121 approved biological products (43 monoclonal antibodies,
26 enzymes, 11 cytokines, 12 growth factors and hormones, 29 other). Reporting frequency fell sharply
across the five elements: ADA incidence 89% (108), NAb incidence 60% (73), safety impact 60% (73),
efficacy impact 49% (59), **pharmacokinetic impact 26% (31)**. Of the 29 products with a stated PK
effect, 13 (42%) had **drug-clearing** ADA with increased clearance and reduced exposure, 10 (32%)
had no effect, and 6 (19%) had **drug-sustaining** ADA, where the drug–ADA complex has a prolonged
half-life and clearance *falls*. ADA can therefore raise exposure as well as lower it — though "no
monoclonal antibodies developed drug-sustaining ADA", which matters because this corpus is
antibody-heavy.

The same paper establishes that PK is the more sensitive endpoint: of 59 products reporting an
efficacy impact, 16 (27%) called the clinical significance unclear or undeterminable, against 2 of 31
(<7%) for the PK endpoint. In the adalimumab time course it cites from Bartelds et al., median
pre-dose concentrations were 4–7 µg/mL in all three groups at week 4 but by week 16 were 12 µg/mL in
the ADA-negative group, 6 in the low-titer group and below 2 in the high-titer group, staying there
through week 156 — while the dropout rate for treatment failure only separated at week 28. The PK
change precedes the efficacy failure.

**[project]** This paper is already Methods reference `[9]`, and it is the origin of the product's
own comparison caveat: "almost all prescribing information of biological products cautioned that
comparison of incidence of ADA across products may be misleading."

**F2. Disposition influences ADA formation — plausibly, and less well quantified.** The established
factors are in section B: route, dose, dosing rhythm, aggregates. One further mechanism is
suggestive but **not demonstrated**: a 2024 PBPK model attributes the reduced subcutaneous
bioavailability of monoclonal antibodies to transient saturation of FcRn-mediated recycling in
antigen-presenting cells of the injection-site-draining lymph nodes, the same compartment Kuriakose
et al. invoke for the higher immunogenicity of the subcutaneous route. **No source found in this
search links FcRn recycling directly to ADA formation**, and that paper was not read in full here,
so the bridge is recorded as unbuilt rather than drawn.

**F3. Drug concentration changes the measured rate, in both directions.** **[paper]** Saxena et al.
2026, a case study of NIS793 (a human IgG2 against TGFβ in oncology). Its Table 2 records, for one
molecule: Phase I/Ib dose escalation up to 30 mg/kg Q3W, actual trough concentrations 64.1–908
µg/mL, an ADA-to-drug molar ratio at trough of **1:641 to 1:9080** against a 100 ng/mL positive
control, and an observed ADA incidence of **9.1%** as single agent and 5.1% in combination — against
**0, 0 and 0** in two Phase II studies and one Phase III study at a flat 2,100 mg Q2W dose the paper
describes as comparable to 30 mg/kg. At those ratios a sensitivity of 100 ng/mL is not analytically
attainable. The paper argues that the FDA's 100 ng/mL is a recommended *minimum sensitivity*, not a
universal drug-tolerance threshold, and that the strict reading is an over-interpretation of the 2019
guidance. **This is a documented instance of a reported 0% ADA rate that is an assay artefact.**

Target interference produces the opposite error. In denosumab studies soluble RANKL led to **up to
50% apparent ADA positivity**, resolved by osteoprotegerin inhibition; the same class of problem
affected tocilizumab (IL-6R) and fulranumab (NGF) assays. Kuriakose et al. list denosumab at <1%,
which is the figure after the fix. Acid dissociation raises drug tolerance by up to twentyfold but
can reduce recovery of some ADA types and introduce bias.

**F4. The two dose effects are confounded.** Biology says lower dose, more ADA (B1). The assay says
higher dose, less *detected* ADA (F3). Both push the observed number the same way, so a dose–ADA
gradient in observational data cannot distinguish them. This does not make the 74 orderable dose
groups of B1a infeasible; it makes them uninterpretable without the drug concentration at the ADA
sampling time and the assay's validated tolerance. **[project]** Spec 004 C6 records exactly those as
uncaptured.

**F4a. Measured: the information F4 requires is not in the release.** **[check]** Same provenance as
B1a, applied to the same 74 dose-orderable groups.

```
dose-orderable groups                          : 74
  assay sensitivity recorded on ALL dosed arms : 14
  on some arms only                            :  2
  on no arm at all                             : 58   (78 %)
```

The 14 do not survive inspection. Exactly one of them (CT0162, romosozumab) holds a value containing
a concentration unit, and that value is a methods sentence — "Binding anti-romosozumab antibody
titers were assessed using a validated electrochemiluminescen…" — rather than a reported sensitivity.
What the column actually holds in this subset is of three other kinds: timepoints ("Month 3,
Positive", "Treatment period-week 8", "Treatment period-week 80"); category labels
("Treatment-Emergent Response", "ADA incidence (should equal treatment emergent)", "Participants with
a positive sample at time of entry into the study (Baseline)"); and positivity definitions ("ADA
positive was defined as a titer >=50 at any point in the study", "Persistent positive:
Treatment-emergent ADA detected at 2 or more consecutive sampling time points").

**No group of the 74 carries a usable assay sensitivity figure.** With this release the dose question
is therefore settled and not merely deferred: the quantity F4 says is needed to interpret a dose
gradient is absent, and the drug concentration at ADA sampling is not a field of this dataset at all.

Two observations follow. First, the column name has two halves and the data is almost entirely the
second: `sensitivity or calculation` holds the *calculation*, meaning how positivity was defined.
**[project]** Spec 004 C6 states this precisely when it names "structured numeric assay
sensitivity/tolerance/cut-point information (free text may exist)" as uncaptured — the free text
exists and the structured number does not.

Second, the half that is present has value for a different question. "ADA positive was defined as a
titer >=50 at any point in the study" is a cut point; "Persistent positive: detected at 2 or more
consecutive sampling time points" is a persistence rule. Studies use different thresholds and
different definitions, which is the comparability problem itself, sitting in a column that is not
read. Whether that warrants curation belongs in the same queue as co-medication under Spec 004 owner
decision 4; it is not proposed here.

As context, 40 of the 74 groups name the same detection assay across all dosed arms and 41 name one
at all. That does not help with F4: a constant assay leaves the drug-tolerance bias untouched,
because it is the drug concentration that varies with dose. A shared assay makes the confounding
cleaner, not smaller.

**F5. Measured against the pinned release.** **[check]** Same provenance as B1a.

```
rows with a valid x/n pair           : 3274 of 3334
  of those, x == 0                   : 1284  (39.2 %)
  zero rates with n >= 20            :  645

ADA interpreted to impact PK         :  165 / 3334  ( 4.9 %)   88 Yes / 74 No / 71 Not reported
ADA interpreted to impact Efficacy   :  134 / 3334  ( 4.0 %)
ADA assay sensitivity or calculation :  767 / 3334  (23.0 %)
ADA detection assay used             : 1558 / 3334  (46.7 %)
```

Two of every five measured rates are zero, and 645 of those come from cohorts of at least 20
patients, so they are not small-cohort artefacts. At the same time 95% of rows say nothing about PK
impact and 77% nothing about assay sensitivity. Wang et al.'s 26% at product level has a sharper
counterpart at cohort level here. Denosumab (48 rows, 20 trials) and tocilizumab (141 rows, 24
trials) are both in the corpus; NIS793 is too recent for IDC v1.0.0.

**F6. What follows.** The project rule "never set missing values to 0; missing is missing" guards
against *assigning* zero to an absent value. It does not guard against a source that itself reports
zero when it means "below detection in the presence of 908 µg/mL of circulating drug". Those zeros
are recorded faithfully and are 39.2% of the measured rates, and the information that would separate
a biological zero from an assay-limited one is absent from the large majority of rows. A proposal in
the bioanalytical literature is to treat an ADA-negative result as *inconclusive* when the drug
concentration exceeds the assay's validated tolerance — the same category distinction the extraction
pipeline applies at the row level, one layer up. High rates can be artefacts too, and denosumab at
50% versus under 1% depending on assay generation is this product's own thesis extended to an axis it
does not currently show. For a prediction model, both papers argue the same way from opposite ends:
Rose et al. that incidence resists prediction while clinical relevance does not, Wang et al. that the
PK endpoint is the more sensitive and the less often inconclusive.

## G. A convergence with the descriptor literature, and three corrections to it

This section records a cross-check against material that is **not a source**: two generated
overviews of "state-of-the-art immunogenicity descriptors" and "what is still unused", pasted into a
working session on 2026-12-29. No paper was read for this section. The material cites conference
pages and vendor pages alongside journal articles and gives no figure that can be traced, so nothing
in it is tagged **[paper]**. It is recorded because the *shape* of what it claims is independently
informative, and because three of its claims can be checked against sources already read above.

**G1. The convergence.** Both overviews name the same blind spot without being prompted to: host and
context factors — HLA allele frequency in the population, dose, administration route, co-medication,
the cytokine milieu, and whether the target itself is immunostimulating or immunosuppressing — are
absent from sequence and structure models. One of them states it as the field's largest unexploited
data layer. That is the same gap as section C6 of this note, reached from the opposite direction: C6
lists what the clinical literature cannot capture, this material lists what the computational
literature does not use, and the two lists are substantially the same. **[check]** It also matches
the ADAM prototype's saved feature set: of nine active predictors, eight describe the molecule and
exactly one (`IndicationType`) describes the context. Context columns including
`AdministrationRoute`, `Dose for a 70 kg person`, `Comedication type`, predicted T-cell epitopes and
Fc allotype are present in its input and absent from that set.

**The prototype is a research artefact, not a draft.** Its *active* feature set is quotable as a
fact about the saved state. Its *commented-out* state is not: the owner confirms the notebook was
experimental and lines were switched in and out freely, and one cap in it has two sort orders with
one commented beside the other. No intent may be inferred from what is commented out, here or
anywhere else in this note. An earlier revision of this section read the absent context columns as
having been deliberately deactivated; that reading is withdrawn and the illustration carries no
weight beyond the count. The convergence itself rests on C6 and on the two overviews, which do not
share a source; the prototype is the third and weakest of the three.

This is the Explorer's premise, corroborated from the modelling side rather than the clinical one.

**G2. A claim our own sources contradict.** The material asserts that checkpoint inhibitors
"artificially drive the ADA rate up" because they release the immune system, offered as a paired
rule with anti-CD20 suppressing the response. The second half holds: Kuriakose Table 1 gives
ofatumumab at 0%. The first half does not: the same table gives ipilimumab at **1.1% of 1024
patients**, at the low end of the table, with the 6.9% subgroup appearing at the *lowest* dose of 58
patients — the dose direction of B1, not a checkpoint effect. **[paper]** Kuriakose Table 1. A
mechanism argued in one direction and measured in the other is exactly what section B records
direction for, and the asymmetry is the point: the suppressive arm is observed, the stimulating arm
is inferred.

**G3. The same misattribution as D3.** The material cites *npj Vaccines* 2025;10:207 twice — once
for biologics descriptors, once for graph-based interaction features. That paper was read in full
for this note and is a vaccine and neoantigen review; it is the source D3 already flags as not
transferable to anti-drug antibodies against humanized therapeutics. **[project]** Section D3. That
this misattribution appears again, in material produced independently, supports treating it as a
recurring failure mode of the secondary literature rather than a one-off, alongside the two
misquotations in section E.

**G4. A bridge still not built.** The material asserts that antibodies losing FcRn binding at
endosomal pH are processed and presented differently, and names pH-dependent molecular-dynamics
descriptors as missing. Section F2 records the same link as **not established**: no source found for
this note connects FcRn recycling to ADA formation. The material concedes as much in its own
wording — it lists the descriptors as absent, which is a hypothesis about what should be measured,
not a finding. The target-mediated-disposition claim (internalisation with a cell-surface target
delivering more peptide to antigen-presenting cells) is the same case and is the more interesting
one, because it would give B5's target-class direction a mechanism. Neither is evidence today.

**G5. Why none of it reaches the product, and why that is not a close call.** The named techniques —
antibody language-model embeddings, Tregitope filters, TAP-style surface descriptors, OAS repertoire
distances, AlphaFold3 structures, molecular-dynamics flexibility — differ in what they would need.
Modelled structures, simulation output and repertoire databases are not in the corpus. Sequences
are: see the correction in D1 reason 1. Availability is therefore **not** a ground for refusing
sequence-derived descriptors, and neither is provenance, since they arrive in the same licensed
delivery as every other IDC table.

One structural ground carries the refusal on its own. **[project]** A sequence-derived quantity is
one number per molecule, so it is constant across *every* comparison this product makes: constant
within a trial's arms, constant within a product, and constant across indications of the same INN.
`IndicationType` at least varies in the third of those; an epitope count varies in none. Fitted as
an interaction it can modulate a context effect, but it cannot generate within-molecule variation,
and within-molecule variation is the whole of what this Explorer exists to show. What such a
descriptor can separate is one molecule from another — which the data rules forbid presenting as a
ranking. Two further obstacles are real but secondary: 36 of the 111 assessed INNs have no sequence,
so the feature would be empty for a third of the molecules and the project rule forbids filling it
with zero; and the licence of a prediction tool such as NetMHCII for a publicly reachable site is to
be checked, not assumed. Spec 005's non-goals name "multivariate model", "epitope analysis" and "no
sequence calculations" explicitly — a scope decision a later spec could revisit, unlike the
constancy. The tool names in the
material are reported as given and were **not verified** for this note; several of its links are
marketing or conference pages, and at least one attribution (OASis to a contract-research vendor
rather than to the published method) is wrong on its face.

**G6. How material of this kind should be used here.** It is admissible as a description of where a
field believes its gaps are, and inadmissible as a source for any figure, direction or citation.
The practical rule this section follows: every claim either resolves to a primary source already
read above, or is recorded as unverified and carries no weight. Of the four substantive claims
checked here, one converged with the project's own measurement (G1), one was contradicted by a
primary source (G2), one repeated a known misattribution (G3), and one restated an open question as
if it were settled (G4). That ratio is the reason for the rule.

## H. The context columns IDC actually ships

Sections B1a and F4a measured two context fields and found both unusable as an axis. This section is
the complete inventory, measured against `data/idc/` at IDC v1.0.0 with
`dtype=str, keep_default_na=False, na_values=[]` — the loader the application itself uses.
**[project]** `src/ida/data.py:149`. All figures are **[check]**: counts over the 3,334 rows of
`clinical_trials.csv`, of which 3,281 carry a valid x/n pair.

**H1. One numeric context value arrives complete and unparsed.**

```
Immunogenicity Assessment Reported Up To (Days)
  non-empty        : 3277 of 3334   (98.3 %)
  purely numeric   : 3277           (100 % of non-empty), 293 distinct
  range            : 0 .. 4245 days, median 252
```

This is the only context quantity in the corpus that is numeric, nearly complete and needs no
parsing at all — the opposite of the dose fields in B1a, where 19.6% of schedule cells carry no unit
and only 72.6% name the assessed INN. Observation length drives the measured rate directly: B and F
record that a longer window finds more seroconversions, and F3 that the rate is a function of when
and under what drug concentration the sample was drawn. Note also what the Spec forbids: Spec 005's
non-goal is "No **derived** observation day" **[project]**, and this column is stated by the source,
not derived. Of everything measured for this note it is the strongest candidate for a context axis.
Recorded as a measurement, not as a proposal; a spec decision is the owner's.

**H2. `Co-administered drugs` asserts absence with a literal string, and a default loader destroys
it.** The column holds the text `None` in **2,227 of 3,334 rows**; only 23 rows are genuinely empty.
`None` is in pandas' default NA list, so a plain `read_csv` silently converts an asserted absence
into a missing value — which is the exact confusion the project rule "never set missing values to 0;
missing is missing" exists to prevent, running in the opposite direction. This note's own first
measurement of the column made that mistake and reported 32.5% fill before the recheck.

With the correct loader, Spec 004's figure reproduces exactly:

```
exposed rows with a measured value : 2653
  literal "None"                   : 1771   <- spec 004 states 1,771
  empty                            :   22
  a named drug                     :  860
```

**[project]** Spec 004 line 20 is therefore precise, and "explicit `None`" is meant literally. The
application handles it correctly: the loader keeps the string, `_text()` passes any non-blank value
through (`src/ida/therapeutics.py:566`), and the detail template renders the source text with
`{{ obs.co_medication or "Not reported" }}` — so an asserted "None" and an empty field are
distinguishable on the page, which is what the data rules require. One presentation question remains
open and is not a data defect: in the compact context line the truthy string renders as a chip
reading "None" (`src/ida/templates/therapeutics_detail.html:128`).

**H3. Inventory by usability.** Controlled vocabulary and complete, usable as a factor without any
curation:

| Column | Filled | Values |
|---|---|---|
| `Disease Indication Category` | 100% | 13 of 14 allowed; Cancer 1319, Inflammation/autoimmunity 1229, Neurological 230 |
| `Therapeutic Route of Administration` | 100% | IV 1959, SC 1284, Ophthalmic 51, IM 38 |
| `Therapeutic Exposure Status` | 100% | Exposed 2705, Naive 628 |
| `Trial External Source` | 100% | ClinicalTrials.gov 2873, EU-CTR 324, Journal 107, FDA Label 30 |

Effectively categorical but not in the controlled vocabulary: `Prospective or Retrospective`
(91.9%, 2 values), `Trial Blinding Type` (91.5%, 4), `Randomized or Not Randomized` (81.2%, 2),
`Therapeutic Comparator` (80.3%, 3), `nADAs detected` (28.0%, 3).

Free text, curation-bound: `Trial Arm Description` (100%, 1,551 distinct), `Disease Indication
Description` (100%, 354), `Immunogenicity testing` (100%, 147), `Trial Arm Timepoint Description`
(98.6%, 744), `Patient Population` (97.8%, 693), `Trial Primary Endpoint` (92.8%, 607), plus the two
dose fields of B1a.

Sparse: the assay columns after discarding explicit placeholders such as "Not reported" —
`ADA detection assay used` 1,558 substantive of 1,670 non-empty (46.7%), `ADA assay sensitivity or
calculation` 767 of 834 (23.0%); `ADA interpreted to impact PK` 88 Yes / 74 No / 71 Not reported,
`…Efficacy` 54 / 79 / 103. The placeholder count is why the same columns appear with two different
fill rates in this note: the higher figure counts any non-empty cell, the lower only substantive
ones. Only the lower is meaningful.

**H4. Vocabulary violations, small but of a known family.** Four rows carry a free-text sentence in
a three-value controlled column — three in `ADA interpreted to impact PK` ("antibodies to infliximab
was associated with low serum infliximab conc…"), one in `…Efficacy`. That is the same defect type
the extraction work addresses at row level, one layer upstream, in the published dataset. Two route
values fall outside the vocabulary ("Not Applicable", "Subcutaneous or Intravenous"), and one
`Therapeutic Naïve` is written with a diacritic against 628 without. The vocabulary itself carries
the typo `Metobolic and endocrine disorders`, which any interface showing the category inherits.

**H5. An arm identifier exists, and the row identifier is not unique.** An earlier message from this
note's author stated that the corpus has no arm identifier. That was wrong, and is corrected here:
`IDC Row identifier` encodes it as `CT0736_A3_001`; `aggregated_ada_values.csv` carries an explicit
`Trial Arm Identifier`, filled on all 3,334 rows, 22 distinct, median 2 arms per trial and 22 at the
maximum; and `cohort_group_id` spells it out as `PR_0127_Therapeutic Naive_CT0001_A1`. The claim had
been checked only against `clinical_trials.csv` read as a flat table and was stated too broadly.

**[check]** `IDC Row identifier` is **not unique**: 22 rows share 11 identifiers. The two tables
both have 3,334 rows but are not positionally aligned on that key, so any join or deduplication
keyed on it must handle the collisions.

`aggregated_ada_values.csv` also carries IDC's own aggregation scaffolding, not mentioned elsewhere
in this note: `cohort_group_id` (2,319), `trial_group_id` (1,127), `PR_group_id` (226),
`INN_group_id` (187), with the matching rolled-up rates `cohort_ADA`, `trial_ADA`, `PRID_ADA`,
`INN_ADA` and the pair `max_ADA_time` / `N_at_max_ADA`. The Explorer computes its own aggregates; the
dataset's are an independent cross-check against them, which no section of this note has used yet.

**H6. What the inventory changes.** It does not reopen D1 or G5: every column above is context, and
none of it is a molecular descriptor. It does sharpen the order recorded in F4a. Spec 004's deferred
curation names co-medication first and assay taxonomy second, and the measurements agree with that
order for a different reason than the spec gives — co-medication is a single, nearly-binary
distinction once the literal `None` is read correctly, while the assay columns are both sparse and
prose. What the inventory adds is a third item that needs no curation at all, the observation window
of H1, and four factors that need none either because they are already controlled vocabulary.
