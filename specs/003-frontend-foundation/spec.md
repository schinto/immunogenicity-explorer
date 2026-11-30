# Spec 003: Server-rendered design system (workstream B)

| Field | Value |
|---|---|
| Status | Draft |
| Risk | medium |
| Frozen on | — |

## Goal

Researchers can browse, filter and page through the existing cohort table in the approved shell, on desktop and phone, in light or dark mode. The server-rendered pages share CSS tokens and locally served fonts.

## Non-goals

No Svelte, Vite, Node build, npm, or new frontend runtime dependency. No live dashboard, KPI tiles, generic cards, chart frames, dashboard fixtures, ECharts, new data API, new cohort filters, sorting, or new scientific comparisons. The approved dashboard image is a visual reference for workstream C only. C owns those deferred components, Svelte, ECharts, any associated frontend toolchain, and the dashboard JavaScript/load-time budget.

## Context and governing contract

- [Frozen spec 001 revision 4](../001-cohort-table/spec.md) remains normative for [data access](../001-cohort-table/spec.md#data-access-contract), [filters](../001-cohort-table/spec.md#filter-rules), [HTML and attribution](../001-cohort-table/spec.md#page-and-markup-contract-get-), [documentation routes](../001-cohort-table/spec.md#api-documentation-routes) and its public acceptance criteria. Preserve the existing v1 API, nullable and repeated source row identifiers, source order, 50-row pages, 422 validation and 503 handling. ADA means anti-drug antibodies; the displayed rate is the source percentage formatted per 001, not recalculated.
- [The approved design handoff](DESIGN.md) supplies B's shell and cohort-table references and CSS tokens. Retain the seven columns in order: `Trial ID`, `Active substance`, `Indication category`, `Route`, `Patients analyzed`, `ADA+ patients`, `ADA rate (%)`. Use petrol for ADA rates and blue for quantities and categories. Keep the exact research notice, Immunogenicity Database Collaborative (IDC) attribution, CC BY 4.0 and DOI from 001, including on the HTML 503 response. If linked, use `https://doi.org/10.3389/fimmu.2026.1816949`.
- A is planned spec 002 (read-only Data API v2); B neither depends on it nor consumes it. C owns the dashboard and its desktop/phone acceptance. See the [roadmap](../../README.md#roadmap).

## Design and interfaces

- **Server owns the table and URLs.** FastAPI/Jinja renders the root and 503 HTML, a single semantic cohort table, the GET form (`inn`, `indication`, `route`) and the 001 markup (`#total`, `#cohorts`, `#empty`, `#pagination`). Filtering, paging and history work without JavaScript. The `Primary` navigation has only `Cohorts` → `/`; mark it `aria-current="page"` on the root, including filtered and paginated states. At 390 CSS px, give indication and route separate full-width lines with wrapping values, preserving labels and associations. Use the approved neutral italic placeholders, shell and context placement. Do not add script-driven table states or parallel table markup.
- **Empty state.** On a successfully rendered page with no cohort rows, retain 001's `No results` and any required paging links. Add a visible, keyboard-reachable `Reset filters` link to bare `/`. Native navigation drops all filters and `page`, returning to page 1. Keep visible focus; do not intercept the link or move focus with script.
- **Theme.** CSS starts light unless `prefers-color-scheme: dark` matches, and follows system changes whenever there is no explicit choice. A small dependency-free `theme.js` enhances the shell only; reveal the keyboard-operable toggle only once functional. A click selects the opposite of the active theme. Persist an explicit `light` or `dark` under `localStorage['ida.theme']`. A valid choice overrides the system after script initialization on same-origin reload and navigation, including the HTML 503 shell. Before initialization, with scripts disabled or blocked, or with missing, invalid or unreadable storage, use the system theme. If writing storage fails, apply the choice to the current page only. Theme state does not change the URL or table results.
- **Static assets.** `app.py` may change only to import/register one FastAPI `StaticFiles` mount at `/assets` (serving `/assets/…`) from `src/ida/static/` relative to the Python package, with directory HTML fallback off. Do not edit any existing route, handler, form or data logic there. Required URLs: `/assets/explorer.css`, `/assets/theme.js`, `/assets/source-sans-3.woff2`, `/assets/source-sans-3-italic.woff2`, `/assets/jetbrains-mono-regular.woff2`. Ship the applicable font notices. Use direct local references, no manifest or CDN; probe all five paths in the production image.
- **Ordering.** B can proceed without A. If A also changes `app.py`, B owns the single static-mount edit first; A integrates its routes only after that edit merges. No concurrent edits to `app.py`. Preserve all existing routes, including disabled interactive documentation. Roll back by redeploying the previous image; no data or URL migration is needed.

## Acceptance criteria

Use Chromium, Firefox and WebKit at **1440 × 900 CSS px** on desktop and touch-enabled WebKit iPhone and Chromium Android profiles at **390 × 844 CSS px**, portrait. Run the applicable AC2–AC6 and AC8 scenarios on all five profiles in both themes; AC5 measures phone targets and AC6 also checks the narrower widths named below. Use controlled data with multiple pages, long labels and values, an empty result and a 503 case. AC1 is the public HTTP suite; AC7 and AC9 are production-image checks. Record versions and actual layout viewport sizes separately for desktop and emulated phones.

- **AC1 — Existing behavior.** Given the 001 baseline, when the public HTTP suite exercises `/`, `/api/cohorts`, `/health`, `/openapi.json` and the disabled documentation URLs, then the 001 HTTP, markup, filter, paging, formatting, order and error contract is unchanged. Root and HTML 503 show the exact 001 notice and attribution. Given an otherwise unmatched `GET` URL, when requested without redirects, then it returns **404**, `Content-Type: application/json`, and the JSON object `{"detail":"Not Found"}`, not the cohort shell.
- **AC2 — Reflow.** Given default, filtered, paginated, empty and HTML 503 states, when rendered at the test widths in both themes, then neither the document nor a nested region scrolls horizontally or clips required content; all seven labeled fields remain visible in their row without overlap at 390 CSS px. Check again after filtering and paging.
- **AC3 — Navigation and URL state.** Given the `Primary` landmark, when a user follows `Cohorts` on desktop or phone, then it reaches `/` and is marked current. A copied filtered URL, reload, Back and Forward restore the URL-backed filters, page and results.
- **AC4 — Interaction and recovery.** Given equivalent inputs on desktop and phone, when a user applies all three filters, pages in both directions and activates `Reset filters` from an empty state, then the operations yield the same rows, counts and page state; reset navigates to bare `/` with cleared filters on page 1. Exercise recovery with keyboard only on desktop and touch on phone. No essential action requires hover or drag alone.
- **AC5 — Hit areas.** Given the applicable 390 CSS px states, when enabled controls are measured and tapped near their edges, then each has an actual non-overlapping area of at least **44 × 44 CSS px** and activates the intended control. Include navigation, theme toggle, filter inputs/submit, paging, reset and linked attribution.
- **AC6 — Accessibility.** Given both themes, when keyboard users operate the shell and table and content is reflowed down to 360 CSS px (320 CSS px for the shell and controls), then enabled controls have visible focus and layouts and text remain readable with WCAG 2.1 AA contrast. Keep accessible field names and table header associations in the phone layout.
- **AC7 — Production assets and exclusion.** Given the production image, when the root, HTML 503 and five named asset URLs are requested, then the HTML references only local assets and all five return nonempty 200 responses with appropriate CSS, JavaScript or WOFF2 media types, not HTML fallbacks. The browser makes no automatic third-party requests. Neither `Mockup check` nor its diagnostic script ships in rendered HTML or served assets. No dashboard or chart library is delivered.
- **AC8 — Viewport and theme.** Given each B-owned HTML state including 503, when rendered, then exactly one viewport tag has `width=device-width, initial-scale=1` without limiting zoom, and the phone profiles report a 390 CSS px layout viewport. Given clean storage, when the page loads under light or dark system settings, it follows the system. After toggling, the explicit choice survives reload and navigation without altering the results or URL. With JavaScript disabled or blocked, the toggle is absent and system theme, filters, paging and reset remain usable. Verify invalid storage falls back to system and blocked writes do not break current-page switching. Query and dataset values remain escaped text; the theme script does not read or insert them.
- **AC9 — CSS and font budget.** Given the production image, when the named files are fetched with `Accept-Encoding: identity` and response-body bytes counted, then `explorer.css` is at most **24 KiB (24,576 bytes)** and the combined bodies of `source-sans-3.woff2`, `source-sans-3-italic.woff2`, and `jetbrains-mono-regular.woff2` are at most **400 KiB (409,600 bytes)**. Check the shell's automatic requests for extra CSS/font URLs. These are uncompressed CSS and delivered WOFF2 file bytes; HTML, `theme.js` and load time are outside this budget.

## File plan

| Path | Purpose |
|---|---|
| `src/ida/static/` | CSS tokens, local font files/notices, standalone theme switch |
| `src/ida/templates/` | Shell, cohort and existing 503 presentation, empty-state reset |
| `src/ida/app.py` | Only the `/assets` mount and its required import |
| `tests/frontend/` | Public desktop and phone browser scenarios with controlled data |
| `tests/` and `.github/workflows/` | Public HTTP regressions and production-image asset/budget gates; preserve the existing offline gate |

## Breakdown (proposal)

1. Pin the static paths, font assets/notices, CSS tokens and image asset checks.
2. Apply the approved shell, navigation, notices and theme toggle with theme tests.
3. Reflow the single cohort table; add keyboard/touch empty-state reset and behavior checks.
4. Run and record the desktop/phone matrix and production-image budget checks.

## Risks and open points

- [Visual approval](DESIGN.md) covers the final 12-image `spec-003-r3` set. It does not establish runtime acceptance or authorize freeze, implementation or merge. B does not implement the dashboard reference.
- Pin the automated browser runner and profile versions before dispatching browser slices. The owner's real-device smoke check remains a separate post-deploy follow-up on iOS Safari and Android Chrome; route regressions for triage or rollback. Emulation does not replace that check, and that check is not a pre-deploy gate.

## Acceptance

Run public HTTP regressions, the pinned offline browser matrix and production-image checks with test-controlled inputs. Report results separately from Factory host holdout acceptance, a separate release gate outside this repository. Visual approval is not a substitute for either.
