# Spec <nnn>: <Title>

| Field | Value |
|---|---|
| Status | Draft / **frozen** / implemented |
| Risk | low / medium / high |
| Frozen on | YYYY-MM-DD |

## Goal
One to three sentences: what can a user do afterwards that was not possible before?

## Non-goals
What is explicitly **not** part of this spec. Prevents scope creep.

## Context
What the implementer needs to know: domain background, relevant data fields with exact
column names, peculiarities of the data, existing building blocks in the code.

## Acceptance criteria
Every criterion is **machine-checkable** and gets at least one test.
Form: Given / When / Then.

- **AC1** Given … When … Then …
- **AC2** …

### Required baseline for UI specs

Desktop and phone are equally supported. For every new or changed user-facing flow,
include explicit Given / When / Then criteria covering desktop and a **390 CSS px**
portrait viewport. Layout may differ; actions, content, and outcomes must not.

- **Viewport:** Each in-scope HTML page, including error pages, declares a mobile
  viewport with `width=device-width` and `initial-scale=1`, without restricting
  zoom. Verify the actual 390 CSS px layout viewport in the phone scenarios.
- **Reflow:** At 390 CSS px, affected views and their expanded, loading, empty, and
  error states fit the viewport without horizontal scrolling or clipping required
  content. This also applies to data tables: use a vertical presentation if needed.
- **Navigation:** At 390 CSS px, all destinations offered on desktop are reachable
  by touch. Verify the active destination and, where applicable, direct links,
  reload, and browser Back/Forward with URL-backed state.
- **Touch:** Complete the same in-scope tasks on a touch-enabled 390 CSS px viewport
  and on desktop. No action or essential information may depend on hover or drag
  alone. Retain keyboard operation and visible focus.
- **Targets:** At 390 CSS px, every visible interactive control has an actual tap
  area at least **44 × 44 CSS px**, including icon buttons and expanded navigation
  items. Measure the operable area, not just the icon or its visual container.
- **Evidence:** Run the scenarios in both light and dark themes where supported.
  Both automated phone projects must pass at 390 CSS px: WebKit with an iPhone
  profile and Chromium with an Android profile. Report desktop and emulated
  phone evidence separately. The owner's brief real-device smoke check is a
  separate post-deploy follow-up, not a pre-deploy acceptance gate.

Translate these rules into named criteria for the routes and controls in scope;
link every criterion to a public test and record real-device checks separately.

## File plan
Which files are created or changed, with one sentence of purpose per file.

| File | Purpose |
|---|---|
| `src/...` | … |
| `tests/...` | … |

## Breakdown (proposal)
Small increments, each at most about 200 lines of diff, each testable on its own.

1. …
2. …

## Risks and open points
What can go wrong, and what to do when unclear (block and ask).

## Acceptance
How is it verified at the end that the spec is fulfilled? Reference to the holdout scenarios,
which live outside this repo.
