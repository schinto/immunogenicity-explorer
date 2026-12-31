# Spec 009: Reading ADA results

| Field | Value |
|---|---|
| Status | **Draft** (not frozen, authorizes no build) |
| Revision | 2 |
| Risk | medium |
| Frozen on | – |

## Goal

A reader of Methods can see, in two pictures and one published example, why the same blood
samples can give different ADA titers and different ADA percentages when the test differs. A
reader of Home can reach this explanation from the sentence that states the rule. A reader of
Cohorts whose filters match nothing can see that an empty result is not evidence that ADA was not
studied or did not occur.

## Non-goals

- No new route, navigation entry, API, dataset field or calculation from IDC data.
- No assay taxonomy and no classification of IDC rows as one-tier or three-tier.
- No statement that one approach, assay format or medicine gives higher or better results.
- No clinical, regulatory or medical advice.
- No change to the existing Home copy, figures, citations or bibliography. Home gains one link.
- No picture for vidutolimod, ICH M10 or the FDA biomarker guidance; Home already covers them.
- No JavaScript, image request, font, dependency or build step.
- No change to the empty states of Overview and Therapeutics. Overview renders its text in Svelte;
  both need separate work.

## Context

### Why this is needed

Home states in one sentence that titers are assay-dependent relative measures and that one-tier
and three-tier frequencies are not directly comparable. A reader without assay knowledge cannot
see why. Methods says that assay methods differ between studies, also without an example.

### Terms

- **ADA:** anti-drug antibody, an antibody that binds to the medicine.
- **Titer:** here, the reciprocal of the last dilution at which a test still detects ADA. A
  last detected dilution of 1:80 is a titer of 80. Studies may define it differently.
- **Cut-off:** the signal above which a test step counts a sample as reactive or positive.
- **Three-tier testing:** a screening step, a confirmation step, then a titer. Confirmation adds
  the medicine to the sample. If that blocks the signal, the signal is specific to the medicine.
- **One-tier testing:** a single test step with one cut-off decides the result.

### What the data can and cannot supply

Checked on the pinned IDC DS V1 1.0.0: `Average ADA titers` is filled in 317 of 3,334 rows of
`clinical_trials.csv` and holds summary values, not dilution series of single samples. No example
of one sample group measured by two assays was found among the two molecules whose titer rows
name more than one assay description (adalimumab, bococizumab). Both pictures therefore use
invented numbers and say so. The golimumab example comes from the literature, not from IDC.

The cohort table shows 3,281 of the 3,334 rows. The other 53 do not report the number of patients
analyzed for ADA. Agalsidase alfa and mogamulizumab occur only in such rows, so filtering for them
gives 0 results although the dataset contains them. An empty result therefore must not be described
as missing from the dataset.

### Relation to frozen specs

- **[Spec 006](../006-home-and-methods/spec.md)** owns the Home and Methods bodies. All of its
  sections, IDs, counts, figures and copy stay. This spec adds to them.
- **[Spec 007](../007-evidence-information-design/spec.md)** says that the Methods body and
  headings are unchanged (A–C, AC3). That clause limits the scope of 007. When this spec is
  frozen, it permits exactly the additions in R1–R5; every other part of the clause stays.
- **[Spec 004](../004-overview-dashboard/spec.md)** already uses the golimumab percentages in its
  C5 note. That note is unchanged, and the numbers here must agree with it.
- **[Spec 001](../001-cohort-table/spec.md) and [Spec 003](../003-frontend-foundation/spec.md)** fix
  the text of `#empty` as `No results`. R7 keeps it and adds a separate paragraph.
- **[Spec 007](../007-evidence-information-design/spec.md)** leaves the empty state of Cohorts
  unchanged. When this spec is frozen, it permits exactly the paragraph in R7.

### Existing building blocks

- Methods reference `[3]` is FDA (2019) and `[6]` is Leu et al. (2019). Both keep their numbers.
- `.home-frequency` styles a figure card. `.eligibility-branches` places two items side by side
  and wraps them on a phone. `.home-method-link` gives a link a 44 px high target.
- The tokens in `explorer.css` follow the system theme. Inline SVG can use them directly, so one
  drawing serves both themes.
- `explorer.css` has 23,699 bytes at `be96aff`. Since Spec 007 revision 1 the cap is 26,624 bytes
  from its slice 3 on. The remaining slices of Spec 007 also need this space.

### Design reference

[design/reading-ada-results.html](design/reading-ada-results.html) and its renders show the
layout: [desktop light](design/desktop-light.png), [desktop dark](design/desktop-dark.png),
[phone light](design/phone-light.png), [phone dark](design/phone-dark.png). They are a mockup, not
production code. Do not copy its style block. Colors and fonts come from the site's tokens. This
spec takes precedence where the two differ.

## Requirements

### R1 — Section on Methods

Add one section with the ID `methods-results` and the `h2` **Reading ADA results** between
`methods-xn` and `methods-terms`. It contains the R2, R3 and R4 figures in this order. Each figure
has an `h3` and, directly below it, its data label. The content is visible on load, not inside a
disclosure.

### R2 — Figure: What a titer tells you

- **Data label:** `Illustrative example, not study data`
- **Text:** “The lab dilutes a blood sample step by step. The titer marks the last dilution at
  which the test still detects antibodies. Here, two different tests check the same sample.” [3]
- **Picture:** Test A and Test B, each with six tubes: 1:10, 1:20, 1:40, 1:80, 1:160, 1:320.
  Test A detects antibodies through 1:80, Test B through 1:20. The last detected tube is framed.
- **Results:** `Titer 80` for Test A and `Titer 20` for Test B.
- **Message:** “Same sample, different titers. A titer is a relative measure that depends on the
  test.” [3]

Do not name an assay format such as ELISA or ECL. That would suggest a general difference between
formats.

### R3 — Figure: Same samples, different percentage

- **Data label:** `Illustrative example, not study data. Each study sets its own cut-offs.`
- **Text:** “A lab looks for antibodies that bind to the medicine in the same 10 blood samples. A
  stronger signal means more binding was detected. The two approaches use different rules for
  ‘positive’.” [3]
- **One-tier panel:** “One rule: is the signal above the cut-off?”
- **Three-tier panel:** “Two rules: above a cut-off, then confirmed”, with the confirmation row
  “Confirm: does added medicine block the signal?” and the note “Tier 3 then measures the titer of
  the positive samples. It does not change the percentage.”
- **Picture:** the same ten signal bars in both panels, each with its own cut-off line, and a
  “Counted as positive” row. Samples 3, 5 and 6 are framed in both panels.
- **Results:** `4 of 10 positive = 40%` and `5 of 10 positive = 50%`.
- **Message:** “Samples 3, 5 and 6 change sides only because the rules differ. In other studies the
  gap can be larger, smaller or reversed.”

The values below are fixed. Signals have no unit; the one-tier cut-off is 5.6 and the screening
cut-off is 3.2.

| Sample | Signal | One-tier | Screen | Confirm | Three-tier |
|---:|---:|---|---|---|---|
| 1 | 9.2 | positive | above | yes | positive |
| 2 | 8.1 | positive | above | yes | positive |
| 3 | 6.9 | positive | above | no | negative |
| 4 | 6.4 | positive | above | yes | positive |
| 5 | 4.6 | negative | above | yes | positive |
| 6 | 4.2 | negative | above | yes | positive |
| 7 | 3.9 | negative | above | no | negative |
| 8 | 2.2 | negative | below | not tested further | negative |
| 9 | 1.6 | negative | below | not tested further | negative |
| 10 | 1.2 | negative | below | not tested further | negative |

### R4 — Published example: golimumab

- **Heading:** `A real example: golimumab`
- **Data label:** `Published study data, three phase 3 trials in rheumatic diseases`
- **Text:** “Researchers retested samples from these trials with a newer test. Medicine left in the
  blood can hide antibodies from a test. The newer test was less affected by this.” [6]
- **Picture:** two bars on one scale from 0 to 100%: `Original test` 4.1% and `Newer, drug-tolerant
  test` 31.7%, labeled “Reported share testing ADA-positive, scale 0 to 100%”.
- **Message:** “The medicine and the trials were the same. The test was different.”
- **Limit, always visible:** “This example compares two test designs, not one-tier with three-tier
  testing.”

Show the positive and tested counts for both tests once P1 supplies them. Do not calculate counts
from the percentages. State that this example is not part of the IDC dataset.

### R5 — References and links

- Keep the nine Methods references with their numbers, targets and text, and add none. Several public
  tests fix this list.
- Below the R3 message, add one same-tab link: “Published one-tier example: Valentine et al. (2026),
  Home source 12” → `/#source-12`. That entry already exists on Home.
- On Home, add one link after the claims in **Interpreting ADA findings**: “See how the test can
  change the result” → `/about/methods#methods-results`. It is a normal same-tab link and not a
  citation marker.

### R6 — Pictures and text

- Draw the pictures as inline SVG or HTML in the template. Use existing tokens, no fixed colors.
- Never use color alone: detected and not detected, positive and negative, and “not tested
  further” differ in shape. Framed samples are also named in the message.
- Each SVG has `role="img"` and its own title and description. The dilution at which each test
  stops, the results of all ten samples and all percentages are also available as text.

### R7 — Empty cohort results

On `/cohorts`, when the filters match no cohort (the total is 0), show one paragraph with the ID
`empty-scope` directly after `#empty` and before the reset link, with exactly this copy:

“No cohort in this table matches these filters. The table covers only IDC dataset records that
report how many patients were analyzed for ADA. An empty result does not show that ADA was not
studied or did not occur.”

- `#empty` stays `No results`. The total, reset link, order notice and API stay unchanged.
- Do not show the paragraph on an empty page above page 1 when the total is greater than 0, or in
  the unavailable state.
- Add no script and no CSS rule.

## Prerequisites

Before the freeze:

- **P1 — Golimumab source.** Someone reads the full text of
  [Leu et al. (2019)](https://doi.org/10.1093/rheumatology/key309). So far
  only the abstract was read. Confirm both percentages, the positive and tested counts, whether the same samples were tested twice, and that the R4 text is accurate.
- **P2 — Assay review.** A person with ADA assay experience reviews R2 and R3, above all the
  one-tier rule and the confirmation step.
- **P3 — Citations.** Check that `[3]` supports the titer and tier statements and
  Home source 12 the one-tier statement. Only part of Valentine et al. was read directly.
- **P4 — Design approval.** The owner approves the renders.

Before the build: the owner orders this work relative to the open slices of Spec 007.

## Acceptance criteria

- **AC1 — Section.** Given `/about/methods` without JavaScript and without a loaded dataset, when
  the page is requested, then it returns 200 with one `#methods-results` section between
  `#methods-xn` and `#methods-terms`, one `h2` and the three figures in the order R2, R3, R4.
- **AC2 — Titer figure.** Given that section, when reading the R2 figure, then its data label, copy,
  six dilutions per test and both titers match R2, and it names no assay format.
- **AC3 — Tier figure.** Given the R3 table as the test oracle, when reading both panels, then each
  sample has the listed result, the totals are 4 of 10 and 5 of 10, exactly samples 3, 5 and 6 are
  framed in both panels, and each bar is above or below its cut-off line as listed.
- **AC4 — Golimumab.** Given the R4 figure, when reading it, then it shows 4.1% and 31.7% on a
  common scale from 0 to 100%, the limit sentence, the statement that it is not IDC data, a link to
  `#ref-6`, and the counts confirmed under P1. Both percentages match the C5 note of Spec 004.
- **AC5 — Labels.** Given each figure, when read in document order, then its data label comes before
  its first number. The R2 and R3 labels contain `Illustrative example, not study data`; the R4
  label does not.
- **AC6 — References.** Given Methods, when walking its bibliography, then its nine entries are
  unchanged and no entry is added. Every `#ref-` citation in the new section resolves on the page, and
  the Valentine link opens Home at `#source-12`.
- **AC7 — Home link.** Given Home without JavaScript, when the R5 link is activated by mouse, touch or
  keyboard, then Methods opens with the **Reading ADA results** heading visible, and Back returns to
  Home. The existing Home citations and sources are unchanged.
- **AC8 — Text alternative.** Given the accessibility tree, when reading each figure, then every
  picture has a unique name and description and all information in R6 is exposed as text.
- **AC9 — Delivery.** Given an installed image, when loading Home and Methods, then neither makes a
  new asset or external request, Methods contains no script, and `/assets/explorer.css` grows by at
  most 200 bytes against the build base and stays within 26,624 bytes.
- **AC10 — Desktop and phone.** Given Methods at 1440 CSS px in Chromium and at a measured 390 CSS px
  in iPhone WebKit and Android Chromium, in light and dark, when viewing the section, then both pages
  keep their viewport declaration, nothing scrolls horizontally, no label is clipped or covers
  another label or a bar, and panels sit side by side on desktop and stack on the phone.
- **AC11 — Phone use.** Given the same phone profiles, when using touch or keyboard, then both R5
  links have a target of at least 44 × 44 CSS px, focus is visible, all five navigation destinations
  stay reachable with Methods marked as current, and direct load, reload, Back and Forward keep the
  `#methods-results` position.
- **AC12 — Contrast.** Given both themes, when measuring text and the shapes that carry meaning, then
  text reaches 4.5:1 and shapes reach 3:1 against their background.
- **AC13 — Unchanged content.** Given the public tests at the build base, when this work is complete,
  then they pass without a removed, replaced or weakened assertion. If one conflicts with R1–R7, stop
  and ask the owner.
- **AC14 — Empty cohort results.** Given controlled data without JavaScript, when filters match
  nothing, including a substance whose only records lack the number of patients analyzed, then
  `#empty` reads `No results` and `#empty-scope` shows the R7 copy once, between `#empty` and the
  reset link. With matches, on a page beyond the last one, or with status 503, `#empty-scope` is
  absent. At 1440 and a measured 390 CSS px in light and dark, the text is fully visible and nothing
  scrolls horizontally.

## File plan

| File | Purpose |
|---|---|
| `src/ida/templates/methods.html` | New section, three figures and one link to Home. |
| `src/ida/templates/home.html` | One link to the new section. |
| `src/ida/templates/index.html` | The R7 paragraph. |
| `src/ida/static/explorer.css` | Only rules that existing classes cannot cover, at most 200 bytes. |
| `tests/test_home_and_methods.py` | AC1–AC8 on the server-rendered pages. |
| `tests/test_web.py` | AC14 on the server-rendered page. |
| `tests/frontend/test_cohort_table.py` | AC14 layout. |
| `tests/frontend/test_home_and_methods_browser.py` | AC3 geometry, AC7, AC8, AC10–AC12. |
| `tests/frontend/test_home_and_methods_installed_assets.py` | AC9. |

## Breakdown (proposal)

1. **Section and titer figure:** R1, R2 and the parts of R6 that apply; AC1, AC2.
2. **Tier figure:** R3 and its link to Home; AC3, AC6.
3. **Golimumab and Home link:** R4, rest of R5; AC4, AC7, then the full AC5 and AC8–AC13 evidence.

4. **Empty cohort results:** R7; AC14. Independent of slices 1–3 and separately releasable. Start it
   only after Spec 007 slice 3 is merged, because both change `index.html`.

Slices 1–3 are reviewed separately and released together, so the Home link never leads to an
incomplete section. SVG markup may exceed 200 lines; keep it in its own commit.

## Risks and open points

- **False general rule.** Readers may conclude that three-tier testing always gives higher results.
  The R3 message rules this out; do not shorten it away.
- **Invented and real numbers next to each other.** The data labels and separate figures keep them
  apart. Do not merge R3 and R4.
- **CSS space.** Spec 007 needs the same budget. If 200 bytes are not enough, stop and bring a
  measured proposal to the owner; do not raise the cap or add a style block to Methods.
- **Methods is less visible than Home.** Lay readers may not find the section on their own. The Home
  link is the only bridge.

### Decisions for the owner

1. **Place:** Methods, as drafted, or Home. Home reaches more lay readers but is already long and has
   tightly fixed layout tests.
2. **Golimumab without counts:** if the full text gives no counts, show the percentages with the note
   “Counts not stated in the source” or drop R4. The draft prefers the note, because Spec 004 already
   shows these percentages.

## Acceptance

AC1–AC14 are covered by public tests as listed in the file plan, with `./check.sh` green and the
browser and installed-image jobs passing on the release candidate. Desktop and emulated phone
evidence is reported separately. The owner compares the result with the approved renders. A short
check on real devices follows after deployment and is not a gate. Holdout scenarios live outside
this repository. Freeze, build, merge and deployment each need a separate owner decision.
