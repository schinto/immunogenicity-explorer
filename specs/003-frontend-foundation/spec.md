# Spec 003: Server-rendered design system (workstream B)

| Field | Value |
|---|---|
| Status | **Frozen** |
| Risk | medium |
| Frozen on | 2026-12-01 |

## Goal

Researchers can browse, filter and page through the existing cohort table in the approved shell on desktop and phone. FastAPI/Jinja pages share CSS tokens and locally served fonts and follow the user's system theme without JavaScript.

## Non-goals

B ships no JavaScript, manual theme switch, Svelte, Vite, Node build, npm or new frontend runtime dependency. Preserve the existing 001 `inn`, `indication` and `route` filters; no new filters or sorting. No dashboard, KPI tiles, generic cards, chart frames, dashboard fixtures, ECharts, new data API, or new scientific comparisons. Workstream C owns the dashboard and its frontend components, toolchain and JavaScript/load-time budget.

## Context and governing contract

- [Frozen spec 001 revision 4](../001-cohort-table/spec.md) remains normative for [data access and paging](../001-cohort-table/spec.md#data-access-contract), [filters](../001-cohort-table/spec.md#filter-rules), [HTML, notice and attribution](../001-cohort-table/spec.md#page-and-markup-contract-get), [documentation routes](../001-cohort-table/spec.md#api-documentation-routes) and [public acceptance](../001-cohort-table/spec.md#acceptance-criteria). Preserve the v1 API, nullable and repeated source row IDs, source order, 50-row pages, 422 validation and 503 handling. ADA means anti-drug antibodies; the displayed rate is the source percentage formatted per 001, not recalculated.
- [The approved design handoff](DESIGN.md) is the visual reference for B's CSS tokens, shell and cohort table, except for the theme control, which is not part of B. Keep the seven columns in order: `Trial ID`, `Active substance`, `Indication category`, `Route`, `Patients analyzed`, `ADA+ patients`, and `ADA rate (%)`. Use [petrol for ADA rates and blue for quantities and categories](DESIGN.md#color-tokens). Keep the exact notice and source attribution required by 001, including on HTML 503. Link the visible DOI `10.3389/fimmu.2026.1816949` to `https://doi.org/10.3389/fimmu.2026.1816949`; the link is user-activated only and has its own 44 × 44 CSS px operable area at 390 CSS px.
- B neither depends on nor consumes Spec 002's read-only Data API v2. The approved dashboard image is a reference for C only. See the [roadmap](../../README.md#roadmap).

## Design and interfaces

- **Server owns the table and URLs.** FastAPI/Jinja renders the root and 503 HTML and preserves the 001 markup (`#total`, `#cohorts`, `#empty`, `#pagination`). Use the existing GET text inputs: `inn` labeled `Active substance`, placeholder `All substances`; `indication` labeled `Indication category`, placeholder `All categories`; `route` labeled `Route`, placeholder `All routes`. Placeholders are neutral italic and are not accessible names. Show applied values and preserve the 001 trim, blank, substring/exact-match and AND rules. `Primary` navigation has only `Cohorts` → `/`; mark it `aria-current="page"` on root views including filtered and paginated states.
- **Phone table.** Render one real table with one row per cohort and visible or programmatically exposed column headers. Assign stable header IDs and explicit `headers` associations on each cell; keep the original DOM field order. Use CSS to reflow each row while keeping a single set of values: indication and route each get a full-width wrapping line at 390 CSS px, and other cells also wrap or stack as width requires. Repeat visible field labels where the column heading is not in view, without duplicating the accessible name. If CSS changes table/row/cell display, preserve their accessibility roles and check header association in the mobile browser accessibility tree. Do not add alternate table markup, ellipsis or a horizontal scroll region.
- **Empty state.** Keep `#empty` as `No results` on every successful page without cohort rows and render `#pagination` even if it contains no links. Empty page 1 has neither `Previous` nor `Next`. An empty page above 1 has `Previous` to exactly `page - 1`, preserving the active filters, and no `Next`; do not jump to the last populated page. On these empty pages only, add a visible, focusable `Reset filters` link to bare `/`. Do not add reset to HTML 503.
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

Use the approved mockup's input fonts and retain their existing glyphs in `U+0000–00FF`, `U+0100–024F`, `U+1E00–1EFF`, `U+2000–206F`, `U+20AC`, `U+2122` and `U+2212` (Latin plus punctuation and symbols). Use system fallbacks outside the subset. **Check in the three final WOFF2 files and both OFL notices** under `src/ida/static/`; Docker and CI package those exact files without downloading or regenerating them. FontTools 4.60.1 and Brotli 1.1.0 describe the reference preparation only, not build or runtime dependencies. Retain required notices and the reserved-name-safe `LedgerSans` derivative name. Record source identifiers and source/output SHA-256 in the implementation handoff. If the installed image exceeds a cap, fail the gate; reduce asset size without dropping required typography or glyph coverage, or obtain an explicitly reviewed budget change. No remote fonts.

## Acceptance criteria

- **AC1 — Existing HTTP behavior.** Given the 001 baseline, when the public HTTP suite exercises `/`, `/api/cohorts`, `/health`, `/openapi.json` and disabled documentation URLs, then the 001 behavior is unchanged and root and HTML 503 show the required notice and attribution. Both an otherwise unmatched GET URL and a missing file under `/assets/` return **404**, media type `application/json`, and `{"detail":"Not Found"}`, without a redirect or HTML fallback.
- **AC2 — Reflow.** Given each state explicitly assigned to a browser profile below, when rendered in that profile, then required content is not clipped or obscured and neither the document nor a nested content region scrolls horizontally. On both 390 CSS px phone profiles all seven fields stay labeled and inside their row without overlap or loss of header association, including after filtering and paging.
- **AC3 — Navigation and URL state.** Given the `Primary` landmark, when a user follows `Cohorts`, then it reaches `/` and is marked current. Direct filtered URLs, reload, Back and Forward restore the URL-backed filters, page and results.
- **AC4 — Interaction and recovery.** Given equivalent inputs on desktop and phone, when applying all three filters, paging both ways and resetting, then semantics match 001 and reset returns to bare `/`. For empty page 1 assert present `#pagination` with zero links; for empty page 2 or a page beyond the last populated page assert one `Previous` link with the filters preserved and `page` decremented, and no `Next`. Both empty cases offer keyboard/touch reset; HTML 503 does not. Verify the three names, labels and placeholders above. No essential action requires hover or drag alone.
- **AC5 — Hit areas at 390 CSS px.** Given each applicable 390 CSS px state, when enabled controls are measured and tapped near their edges, then each has an actual non-overlapping area of at least **44 × 44 CSS px** and activates its intended action. Include navigation, filter inputs/submit, paging, reset and linked attribution. The 44 px minimum is an acceptance gate at 390 CSS px, not at the narrower accessibility probe widths in AC6.
- **AC6 — Accessibility.** Given Chromium narrow-width probes in both themes, when measuring the actual 360 CSS px viewport, then on default, filtered, paginated, both empty cases and HTML 503 the visible text and controls stay within their containers, without clipping, overlap or horizontal scrolling; verify the table's seven field/header associations where rows exist. At 320 CSS px on the same states, apply the geometry checks to the shell and controls (header/navigation, filters, paging, reset and footer; table cells are not a separate 320 px gate). Check region bounds and intrinsic scroll width, not a subjective readability score. At both widths verify visible keyboard focus and accessible names, at least 4.5:1 contrast for normal text (3:1 for large text) and 3:1 for required control/focus outlines against adjacent colors.
- **AC7 — Image and exclusion.** Given the production image, when root, HTML 503 and the four manifest URLs are requested, then the HTML references only local assets and all four manifest URLs return nonempty 200 responses with `text/css` or `font/woff2`, not HTML fallbacks. No `Mockup check` diagnostic, theme control, JavaScript or dashboard artifact is delivered by B. Query and dataset text is still escaped per 001.
- **AC8 — Viewport and system theme.** Given each B-owned HTML state, including 503, then exactly one viewport tag declares `width=device-width, initial-scale=1` without limiting zoom; actual phone layout width is 390 CSS px. Given light or dark system preference, initial load and reload use the corresponding CSS scheme. A system preference change updates the current page without reload, URL change, or loss of table/form state. No stored setting or script is involved.
- **AC9 — Network inventory and byte budget.** Given the production image, when the four manifest URLs are fetched with identity encoding, then the measured CSS and font totals meet the caps above. For fresh Chromium contexts, collect Playwright request and response events from before direct navigation through `load` and `document.fonts.ready` on default, filtered, empty and HTML 503 pages. Record URL, resource type and status, counting distinct requested URLs separately for documents, CSS, fonts and scripts. Require the one manifest CSS URL and only the manifest font URLs among CSS/font requests, with 200 responses; unused faces need not be requested on every page. Fail on any other automatic CSS/font URL, any script or automatic third-party request, or any failed or redirected CSS/font request. Report the unique body-byte totals from the direct asset requests separately from the browser request inventory.

### Pinned browser runner and minimum scenarios

Run Python Playwright **1.58.0** on Linux amd64 in `mcr.microsoft.com/playwright/python:v1.58.0-noble@sha256:cd8493e380df200a471821e2690b710eab8d793dde3c0946fd0a39a961022914`. Use its bundled [headless browsers](https://github.com/microsoft/playwright/blob/v1.58.0/packages/playwright-core/browsers.json): Chromium **145.0.7632.6** (revision **1208**) and WebKit **26.0** (**2248**). Keep one desktop profile for keyboard, history and narrow-width geometry and two phone profiles for touch on the major mobile engines. Desktop Firefox and desktop WebKit are not required B gates. Record browser/version, profile, system scheme and actual viewport; phone emulation is not physical-device acceptance.

| Profile | Minimum scenarios |
|---|---|
| Chromium desktop, 1440 × 900 | Light: default, filtered, paginated, empty page 1, empty later page and HTML 503. Dark: default and HTML 503. Verify keyboard/focus, navigation/history and in-place theme change. Run AC9 inventory and the 360/320 CSS px probes in both schemes. |
| WebKit `iPhone 13`, portrait 390 × 844 | Dark: default, filtered, paginated, both empty cases and HTML 503. Light: default and HTML 503. Retain mobile/touch behavior. Exercise filter, paging, direct URL/reload/Back/Forward, touch reset, all applicable hit areas and in-place theme change. |
| Chromium `Pixel 7`, portrait 390 × 844 | Light: default, filtered, paginated, both empty cases and HTML 503. Dark: default and HTML 503. Retain mobile/touch behavior. Exercise filter, paging, direct URL/reload/Back/Forward, touch reset, all applicable hit areas and in-place theme change. |

Use controlled data with multiple pages, long values, an empty result and missing data. Verify actual viewport metadata and reflow in each listed state. Check every distinct enabled phone control, including controls appearing only in an empty or later-page state. Unlisted state/profile/scheme combinations are not required.

### Test gate placement

- **Build prerequisite:** merge [the repository guidance update (PR #17)](https://github.com/schinto/immunogenicity-explorer/pull/17), which authorizes loopback-only browser tests under Rules 6 and 8, before starting any Spec 003 implementation slice.
- Keep `UV_OFFLINE=1 ./check.sh` as the Python format, lint and public HTTP/regression gate after locked dependencies are provisioned. It must not start Docker, install browsers or run `tests/frontend/`; the implementation must keep that directory outside default pytest collection for this gate.
- Add separate required GitHub Actions jobs for the browser matrix and production-image assertions. The browser job provisions the pinned runner, then runs `python -m pytest tests/frontend/ -m browser` inside it against a runner-managed loopback app and controlled data. The image job builds the production image with the test-controlled app inputs and runs `python -m pytest tests/frontend/ -m image` against its installed package and served assets. Run AC7 and AC9's byte and asset checks against that image; use the pinned Chromium runner for AC9's browser inventory. Provision dependencies before test execution; external requests are not part of either suite. Record the offline gate result and both required CI job results separately in the implementation handoff.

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
