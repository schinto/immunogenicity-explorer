# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary users are **immunogenicity experts**: bioanalytical scientists, clinical
pharmacologists, translational immunologists and regulatory reviewers. They open the
explorer to put a reported anti-drug antibody (ADA) number into context: how it compares
with other cohorts of the same molecule, under which assay, dose, indication and
co-medication it was measured, and whether a pattern holds within a trial or only across
studies. They use it for orientation and hypothesis generation, not for clinical decisions.

## Product Purpose

The Immunogenicity Explorer makes the public Immunogenicity Database Collaborative (IDC)
Dataset V1 explorable, cohort by cohort and with its context. The same substance shows very
different ADA frequencies depending on indication, dosing, co-medication and assay;
aggregated single values per molecule hide that.

Success means:

- **Non-obvious insight.** Experts see how much of the variation comes from measurement and
  context, and which associations survive within the same trial. Rankings of the "most
  immunogenic" therapeutic are not a goal.
- **Equally usable on desktop and phone.** The full functionality works on desktop browsers,
  iPhone and Android.
- **Trustworthy and citable.** Every number carries its counts (x/n), an interval, its source
  and the attribution; nothing is invented or imputed.
- **Proof for the Software Factory.** The product is built spec-driven by agents and shows
  that this process delivers a real, maintained product.

## Positioning

A cohort-level view of public clinical ADA data that keeps context attached to every number
and makes missing evidence visible, instead of summarising each molecule into one rate.
Regulators (FDA, EMA) state that ADA incidence from different assays is not comparable; the
explorer is built around that rule rather than against it.

## Operating Context

- Public website at https://adam.entreater.com; no accounts, read-only.
- Data: IDC DS V1 version 1.0.0, pinned commit and SHA-256 verified (see `DATA.md`),
  licensed CC BY 4.0. Every page shows the attribution and DOI
  10.3389/fimmu.2026.1816949.
- Specs live in `specs/`; the design handoff for the visual system is
  `specs/003-frontend-foundation/DESIGN.md`.

## Capabilities and Constraints

- Existing: filterable cohort table and v1 JSON API (spec 001). Frozen and planned:
  server-rendered design system (003), read-only Data API v2 (002), overview dashboard at
  `/overview` (004).
- Terminology: values are "ADA frequency at a timepoint", not "incidence". Cohorts are
  trial arm × ADA target; therapeutic-naive (pre-dose or placebo) rows are never pooled with
  exposed rows.
- Comparisons across products are descriptive only and carry the regulatory caveat; causal
  or clinical claims are out of scope.
- Out of scope: own ADA prediction models, sequence or structure calculations, user
  accounts, write access to the data, medical advice.
- Runs in a 512 MB / 0.5 CPU container; no external requests from the browser (no CDN, no
  tracking).

## Brand Commitments

- Name: **Immunogenicity Explorer**.
- Voice: factual, descriptive and precise; states limitations plainly; never alarmist,
  never promotional, no clinical risk language.
- Light and dark appearance follow the operating-system setting only (no manual switch).

## Evidence on Hand

- The pinned IDC dataset under `data/idc/` (fetched by `scripts/fetch_data.py`), with
  3,334 clinical rows, 218 therapeutics and the data dictionary.
- The IDC publication (Agnihotri et al. 2026, Frontiers in Immunology 17:1816949).
- Approved design renders `specs/003-frontend-foundation/renders/spec-003-r3/`.
- Absent and not to be fabricated: user testimonials, usage figures, expert endorsements,
  numbers not derived from the dataset.

## Product Principles

1. Context travels with every number: counts, interval, assay and cohort design.
2. Missing is not zero: "not reported", "not tested" and "0 positive" stay distinct.
3. Contrast within a trial before comparing across studies; never rank therapeutics.
4. Describe, don't conclude: no causal claims, no clinical advice.
5. Fast and complete on a phone as on a desktop.

## Accessibility & Inclusion

WCAG 2.1 AA, full keyboard use, an accessible table or summary for every chart, and a
working server-rendered path without JavaScript. Touch targets of at least 44 × 44 CSS px
are a project rule.
