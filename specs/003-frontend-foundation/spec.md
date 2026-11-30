# Spec 003: Server-rendered design system (workstream B)

| Field | Value |
|---|---|
| Status | Draft |
| Risk | medium |
| Frozen on | — |

## Goal

Researchers can browse, filter and page through the existing cohort table in the approved shell on desktop and phone. FastAPI/Jinja pages share CSS tokens and locally served fonts and follow the user's system theme without JavaScript.

## Non-goals

B ships no JavaScript, manual theme switch, Svelte, Vite, Node build, npm or new frontend runtime dependency. No dashboard, KPI tiles, generic cards, chart frames, dashboard fixtures, ECharts, new data API, filters, sorting, or new scientific comparisons. Workstream C owns the dashboard, the deferred manual theme switch and components, Svelte, ECharts, any associated frontend toolchain, and the dashboard JavaScript/load-time budget.

## Context and governing contract

- [Frozen spec 001 revision 4](../001-cohort-table/spec.md) remains normative for [data access and paging](../001-cohort-table/spec.md#data-access-contract), [filters](../001-cohort-table/spec.md#filter-rules), [HTML, notice and attribution](../001-cohort-table/spec.md#page-and-markup-contract-get), [documentation routes](../001-cohort-table/spec.md#api-documentation-routes) and [public acceptance](../001-cohort-table/spec.md#acceptance-criteria). Preserve the v1 API, nullable and repeated source row IDs, source order, 50-row pages, 422 validation and 503 handling. ADA means anti-drug antibodies; the displayed rate is the source percentage formatted per 001, not recalculated.
- [The approved design handoff](DESIGN.md) is the visual reference for B's CSS tokens, shell and cohort table, except for the theme control, which is not part of B. Keep the seven columns in order: `Trial ID`, `Active substance`, `Indication category`, `Route`, `Patients analyzed`, `ADA+ patients`, and `ADA rate (%)`. Use [petrol for ADA rates and blue for quantities and categories](DESIGN.md#color-tokens). Keep the exact notice and source attribution required by 001, including on the HTML 503 response. If linked, use `https://doi.org/10.3389/fimmu.2026.1816949`.
- B neither depends on nor consumes Spec 002's read-only Data API v2. The approved dashboard image is a reference for C only. See the [roadmap](../../README.md#roadmap).

## Design and interfaces

- **Server owns the table and URLs.** FastAPI/Jinja renders the root and 503 HTML, a single semantic cohort table, the GET form (`inn`, `indication`, `route`) and the 001 markup (`#total`, `#cohorts`, `#empty`, `#pagination`). `Primary` navigation has only `Cohorts` → `/`; mark it `aria-current="page"` on root views, including filtered and paginated states. At 390 CSS px, give indication and route separate full-width lines with wrapping values, preserving labels and associations. Use the approved neutral italic placeholders, shell and context placement. Do not add dynamic table states or parallel table markup.
- **Empty state.** On a successfully rendered page with no cohort rows, retain the 001 empty message and its required paging links. In that state only, add a visible, keyboard-reachable `Reset filters` link to bare `/`. Native navigation clears the query and returns to page 1. Keep visible focus.
- **Theme.** The default is light. Use only CSS `@media (prefers-color-scheme: dark)` to select dark tokens and set the matching `color-scheme` for native controls. Follow the system on initial load, reload and system preference changes without changing the URL or table. No theme control, `theme.js`, inline script, JavaScript bundle, cookie, `localStorage` or server-side preference. The theme button depicted in `spec-003-r3` is intentionally omitted; the approved PNGs stay unchanged.
- **Static assets and ordering.** The only B change to `app.py` is the import and registration of one FastAPI `StaticFiles` mount at `/assets` from the installed package's `ida/static/`, with directory HTML fallback disabled. No existing route, handler or data logic changes. **B owns and merges this mount first; Spec 002 integrates its `app.py` work only after that merge.** Specs can be reviewed independently; there is no concurrent `app.py` integration.
- **Packaging.** Keep assets in `src/ida/static/` as checked-in package data. The existing Hatchling wheel includes `src/ida` as package `ida` and must include its `static/` tree, including `OFL-Source-Sans-3.txt` and `OFL-JetBrains-Mono.txt`. The existing [Dockerfile](../../Dockerfile) copies `src/` and runs `pip install .`; after installation, a build step must resolve the installed `ida` module and fail if any of the four served files listed below or either notice is missing, not a regular file, or empty in the installed package. A source-tree-only check is not sufficient. Mount the installed directory; use direct same-origin references, no asset manifest or CDN. Keep the existing [`check.sh`](../../check.sh) offline gate.
- **Mockup exclusion.** `Mockup check` is the mockup footer diagnostic (`#mockup-check`) and its host-render audit function (`auditMockup` in the mockup's `fixture.js`). Do not import or ship the markup, script or mockup sources; grep the built HTML and served assets for both markers and assert that no script is delivered by B.

### Asset manifest and budgets

Measure the response bodies with `Accept-Encoding: identity` against the installed production image. The CSS cap is **24 KiB (24,576 bytes)**; the three WOFF2 bodies combined must not exceed **400 KiB (409,600 bytes)**. HTML and load time are outside these byte budgets.

| Served URL | Content / cut | Measured Latin reference bytes |
|---|---|---:|
| `/assets/explorer.css` | Shared tokens and page styles | Implementation not measured |
| `/assets/source-sans-3.woff2` | Source Sans 3 `3.052R`, upright variable weight 200–900, Latin; subset family `LedgerSans` | 40,532 |
| `/assets/source-sans-3-italic.woff2` | Source Sans 3 `3.052R`, italic variable weight 200–900, Latin; subset family `LedgerSans` | 40,220 |
| `/assets/jetbrains-mono-regular.woff2` | JetBrains Mono Regular, upright weight 400, Latin; use the approved mockup input | 34,824 |
| **Fonts combined** | Reference subsets, not production-image results | **115,576** |

Use the approved mockup's input fonts and retain their existing glyphs in `U+0000–00FF`, `U+0100–024F`, `U+1E00–1EFF`, `U+2000–206F`, `U+20AC`, `U+2122` and `U+2212` (Latin plus punctuation and symbols). Use system fallbacks outside the subset; missing glyph coverage must not hide cohort data. The reference sizes were measured with FontTools 4.60.1 and Brotli 1.1.0, retaining names/notices and renaming the modified Adobe family to comply with its reserved font name. Record source and output checksums in the implementation handoff. If the measured image exceeds either cap, fail the gate; reduce asset size without dropping required typography or Latin coverage, or obtain an explicitly reviewed budget change. Do not silently raise the cap or use remote fonts.

## Acceptance criteria

- **AC1 — Existing HTTP behavior.** Given the 001 baseline, when the public HTTP suite exercises `/`, `/api/cohorts`, `/health`, `/openapi.json` and disabled documentation URLs, then the 001 behavior is unchanged and root and HTML 503 show the required notice and attribution. Both an otherwise unmatched GET URL and a missing file under `/assets/` return **404**, media type `application/json`, and `{"detail":"Not Found"}`, without a redirect or HTML fallback.
- **AC2 — Reflow.** Given default, filtered, paginated, empty and HTML 503 states, when rendered in the matrix below, then required content is not clipped or obscured and neither the document nor a nested region scrolls horizontally. At 390 CSS px, all seven labeled fields stay within their row without overlap; recheck after filtering and paging.
- **AC3 — Navigation and URL state.** Given the `Primary` landmark, when a user follows `Cohorts`, then it reaches `/` and is marked current. Direct filtered URLs, reload, Back and Forward restore the URL-backed filters, page and results.
- **AC4 — Interaction and recovery.** Given equivalent inputs on desktop and phone, when a user applies all three filters, pages in both directions and activates `Reset filters` from an empty state, then results and page state match; reset navigates to bare `/` with no filters on page 1. Exercise recovery with keyboard on desktop and touch on phone. No essential action requires hover or drag alone.
- **AC5 — Hit areas at 390 CSS px.** Given each applicable 390 CSS px state, when enabled controls are measured and tapped near their edges, then each has an actual non-overlapping area of at least **44 × 44 CSS px** and activates its intended action. Include navigation, filter inputs/submit, paging, reset and linked attribution. The 44 px minimum is an acceptance gate at 390 CSS px, not at the narrower accessibility probe widths in AC6.
- **AC6 — Accessibility.** Given both themes, when keyboard users operate the shell and table and content is reflowed down to 360 CSS px (320 CSS px for shell and controls), then enabled controls have visible focus and layouts and text remain readable with WCAG 2.1 AA contrast. Keep accessible field names and table header associations.
- **AC7 — Image and exclusion.** Given the production image, when root, HTML 503 and the four manifest URLs are requested, then the HTML references only local assets and all four manifest URLs return nonempty 200 responses with `text/css` or `font/woff2`, not HTML fallbacks. No `Mockup check` diagnostic, theme control, JavaScript or dashboard artifact is delivered by B. Query and dataset text is still escaped per 001.
- **AC8 — Viewport and system theme.** Given each B-owned HTML state, including 503, then exactly one viewport tag declares `width=device-width, initial-scale=1` without limiting zoom; actual phone layout width is 390 CSS px. Given light or dark system preference, initial load and reload use the corresponding CSS scheme. A system preference change updates the current page without reload, URL change, or loss of table/form state. No stored setting or script is involved.
- **AC9 — Network inventory and byte budget.** Given the production image, when the four manifest URLs are fetched with identity encoding, then the measured CSS and font totals meet the caps above. For fresh Chromium contexts, collect Playwright request and response events from before direct navigation through `load` and `document.fonts.ready` on default, filtered, empty and HTML 503 pages. Record URL, resource type and status, counting distinct requested URLs separately for documents, CSS, fonts and scripts. Require the one manifest CSS URL and only the manifest font URLs among CSS/font requests, with 200 responses; unused faces need not be requested on every page. Fail on any other automatic CSS/font URL, any script or automatic third-party request, or any failed or redirected CSS/font request. Report the unique body-byte totals from the direct asset requests separately from the browser request inventory.

### Pinned browser runner and minimum scenarios

Run Python Playwright **1.58.0** on Linux amd64 in `mcr.microsoft.com/playwright/python:v1.58.0-noble@sha256:cd8493e380df200a471821e2690b710eab8d793dde3c0946fd0a39a961022914`. Use its bundled [headless browsers](https://github.com/microsoft/playwright/blob/v1.58.0/packages/playwright-core/browsers.json) only: Chromium **145.0.7632.6** (revision **1208**), Firefox **146.0.1** (**1509**), WebKit **26.0** (**2248**). Provision the runner before the offline suite; the tests use a runner-managed local app and controlled data. Record browser name, version, profile, system scheme and actual layout viewport in results; these profiles are not physical Safari/Chrome on phones.

| Profile | Minimum scenarios |
|---|---|
| Chromium desktop, 1440 × 900 | Default in both schemes; full filtered, paginated, empty/reset and 503 journeys in light with keyboard, navigation/history and focus; 503 in dark; change system preference in-place and reload. Run AC9's network inventory and the 360/320 CSS px probes here in both schemes. |
| Firefox desktop, 1440 × 900 | Default in both schemes; dark filtered view, next page, empty/reset and visible keyboard focus. |
| WebKit desktop, 1440 × 900 | Default in both schemes; light filtered view, next page and HTML 503 reflow/attribution. |
| WebKit `iPhone 13`, portrait 390 × 844 | Override the profile viewport to 390 × 844; retain touch and mobile behavior. Default and 503 in both schemes. In dark, exercise all filters, paging both ways, direct URL/reload/Back/Forward, empty/reset and all applicable 390 px hit areas; verify an in-place system preference change. |
| Chromium `Pixel 7`, portrait 390 × 844 | Override the profile viewport to 390 × 844; retain touch and mobile behavior. Default and 503 in both schemes. In light, exercise all filters, paging both ways, direct URL/reload/Back/Forward, empty/reset and all applicable 390 px hit areas; verify an in-place system preference change. |

Use controlled data with multiple pages, long values, an empty result and a missing-data case. Verify actual viewport metadata and reflow in every listed state; check hit areas for every distinct enabled phone control, including controls that only appear in an empty or later-page state. AC1 runs in the HTTP suite. AC7 and AC9's body-size gate run against the built image. The table specifies the minimum; do not multiply every combination across all browsers and schemes.

## File plan

| Path | Purpose |
|---|---|
| `src/ida/static/` | CSS and the listed local WOFF2 files and notices; no script |
| `src/ida/templates/` | Shell and existing table/503 pages, empty-state reset |
| `src/ida/app.py` | Only the `/assets` mount and required import |
| `Dockerfile` | Installed-package asset presence gate after the existing Python install |
| `tests/frontend/` | Public pinned browser scenarios with controlled data |
| `tests/` and `.github/workflows/` | Public HTTP, image checks and resource budgets; retain offline gate |

## Breakdown (proposal)

1. Package static assets and the single mount; establish image asset and HTTP checks.
2. Apply the approved shell with CSS-only system themes, navigation and notices.
3. Reflow the single cohort table and cover the empty-state reset with keyboard and touch.
4. Run and record the minimum pinned browser scenarios and image budget results.

## Risks and open points

- [Visual approval](DESIGN.md) covers the 12 existing `spec-003-r3` images, with the theme-button exception for B; dashboard work is C-only. Visual approval is neither runtime acceptance nor authorization to freeze, implement or merge.
- **Accepted residual phone risk.** The owner accepts the two emulated phone profiles as pre-deploy evidence. After deployment the owner checks the actual site on an iPhone with Safari and an Android device with Chrome: theme, reflow, filtering, paging and touch reset. Record device/browser, release and outcome. If either smoke check fails, the owner initiates rollback through the [deployment procedure](../../deploy/README.md) by restoring the previous known-good image, verifies `/health` and repeats the affected check. No physical-device check is required before deployment.

## Acceptance

Run public HTTP regressions, the pinned offline browser scenarios and production-image checks with test-controlled inputs. Report these separately from official Factory-host holdout acceptance outside this repository. No runtime acceptance is claimed by this draft.
