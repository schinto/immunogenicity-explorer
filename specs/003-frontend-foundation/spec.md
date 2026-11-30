# Spec 003: Frontend foundation and design system

| Field | Value |
|---|---|
| Status | Draft |
| Risk | medium |
| Frozen on | — |

## Goal

Users can explore the existing cohort table in a responsive, accessible shell in a desktop browser or on a phone, with the same actions, content, and results. Later UI specs can reuse the shell and its design-system components.

## Non-goals

No live dashboard, additional cohort filters, new scientific comparisons, or profile or trial pages. Do not ship Apache ECharts or any other chart library in B. The dashboard images preview the design system, not a production route.

## Context and governing contract

- Workstream A (planned spec 002) adds the read-only Data API v2. B (this spec) delivers the frontend foundation and keeps the cohort table on the existing contract; it does not consume v2. Workstream C (Overview dashboard) will implement live charts, dashboard filtering, and its own desktop/phone acceptance.
- [Frozen spec 001 revision 4](../001-cohort-table/spec.md) is normative for [data access](../001-cohort-table/spec.md#data-access-contract), [filters](../001-cohort-table/spec.md#filter-rules), [HTML and attribution](../001-cohort-table/spec.md#page-and-markup-contract-get-), [API documentation routes](../001-cohort-table/spec.md#api-documentation-routes), and the [acceptance criteria](../001-cohort-table/spec.md#acceptance-criteria). B changes the presentation, not that public behavior. Preserve nullable and repeated source row identifiers, source order, 50-row pages, query semantics, and status codes (including 422 for invalid page and 503 for unavailable data).
- The seven columns in order are `Trial ID`, `Active substance`, `Indication category`, `Route`, `Patients analyzed`, `ADA+ patients`, and `ADA rate (%)`. Retain the exact notice and IDC / CC BY 4.0 / DOI attribution specified by 001, including on the 503 page. If the DOI is linked, use `https://doi.org/10.3389/fimmu.2026.1816949`.

## Design and interfaces

- **Server owns the table and URLs.** FastAPI/Jinja renders the shell, the GET filter form (`inn`, `indication`, `route`), `#total`, `#cohorts`, `#empty` when applicable, and the `#pagination` links. Filters and paging remain normal GET navigations with the existing `page` query behavior; history and reload use that URL. The table, filters, pagination and notices work without JavaScript. The root uses stylesheet rules for mobile reflow, not a second client-rendered copy of the table.
- **Client enhances the shell.** Svelte mounts only into dedicated enhancement roots, outside those server-owned regions. It supplies the theme control and reusable components; it does not hydrate, replace, or duplicate the table or own filter/paging events. If scripts fail, the server shell and default or system-derived theme remain usable. Production image verification must fail if required build artifacts are missing. Treat URL and dataset text as data, not HTML, on both rendering paths. Do not introduce client HTML insertion from those values; a new CSP is not required by this spec.
- **Navigation.** The production primary navigation has one item in B: `Cohorts` → `/`. Mark it with `aria-current="page"` on the root view, including filtered and paginated URLs. Use a navigation landmark named `Primary`; keep the sole destination directly tappable at 390 CSS px. No placeholder destinations or catch-all routes. Future specs add explicit destinations without shadowing API, assets, health, or disabled documentation routes.
- **Stack and alternatives.** Keep FastAPI/Jinja and use Svelte, TypeScript and Vite for the reusable frontend foundation. A Jinja/CSS-only change would satisfy B's table requirements at lower build and test cost, but would leave component state and chart integration to be rebuilt for C. A separate shell URL would split the entry point and break the continuity of existing links. Keep a lightweight shell and prove the payload budget rather than converting the table into an SPA.
- **Image and dependencies.** Build with a digest-pinned Node stage and a checked-in lockfile using `npm ci`. Declare direct frontend dependencies and versions in the manifest; review lockfile changes and run a dependency advisory check in CI separate from offline tests. Do not accept untriaged high or critical findings in shipped dependencies. Serve local assets from FastAPI; no CDN, analytics, remote fonts, runtime installation, or automatic third-party browser requests.
- **Design scope.** The owner approved the Operate-mode visual reference in [the design handoff](DESIGN.md). Apply its light/dark tokens: petrol accents ADA rates; blue encodes quantities and categories. The `Mockup check` footer and its diagnostic script are mockup-only and must not ship. Provide reusable navigation, card, KPI tile, chart frame, data table, filter chip, and empty/error components. KPI tiles, generic cards, filter chips, and the chart frame may be demonstrated in a test fixture so C can reuse them without B inventing production dashboard behavior. A chart frame provides an accessible table or equivalent text summary.
- **Phone layout and rollback.** At 390 CSS px, present all seven fields without sideways scrolling or truncation; use a vertical layout if needed and retain field labels and row associations. Roll back by redeploying the previous image; no data or URL migration is required.

## Acceptance criteria

Run AC2–AC5 and AC8 in both light and dark at **390 CSS px**, portrait and touch-enabled, in both automated phone profiles. Use test-controlled data with multiple pages, long labels and values, matching and empty results, and an unavailable-data case.

- **AC1 — Existing behavior.** Given the 001 baseline and test-controlled data, when the direct root and v1 URLs are requested, then the linked 001 HTTP, markup, filtering, paging, formatting, ordered rows, and error behavior is unchanged. `/health`, `/openapi.json`, and the disabled documentation 404 policy remain intact. HTML pages owned by B, including the 503 page, show the exact context notice and attribution.
- **AC2 — No horizontal scrolling.** Given default, filtered, paginated, empty, and 503 views and any expanded states exposed by B, when loaded and operated at 390 CSS px, then the document scrollable width does not exceed its layout viewport width. No nested scroller, clipping, masking, or truncation hides any control, column label, or cohort value. The same holds after applying a filter and changing pages.
- **AC3 — Navigation.** Given the `Primary` landmark, when a user taps `Cohorts` at 390 CSS px, then it reaches `/` and the item is marked current. Desktop offers the same destination. A copied filtered URL, reload, and browser Back/Forward restore the URL-backed filters and page with corresponding results.
- **AC4 — Touch parity.** Given the same fixture on desktop and phone, when a user enters and applies all three filters, pages forward and back, and switches theme, then the same operations are available and equivalent inputs produce identical rows, counts, and page state. Empty-state recovery is reachable without a mouse. No action or essential information requires hover or drag alone; desktop keyboard operation and visible focus remain available.
- **AC5 — Target dimensions.** Given each applicable 390 CSS px state, when the actual enabled hit areas are measured, then each is at least **44 × 44 CSS px**, without overlapping another control. Include primary/other shell links, theme control, filter inputs and submit, pagination, interactive attribution, and state actions. Measure the operable area, not a decorative wrapper; verify a tap near its edge triggers the intended control.
- **AC6 — Responsive accessibility.** Given both themes, when the shell and table are used at desktop widths and down to 360 CSS px, then content reflows and navigation, forms, states, and attribution remain usable with readable contrast and visible focus. Verify WCAG 2.1 AA, including shell and control reflow at 320 CSS px. The component fixture exposes each chart frame's accessible equivalent.
- **AC7 — Local assets and routing.** Given the production image, when the table loads and its controls are exercised, then required build assets are served by FastAPI, automatic browser requests stay same-origin, and no chart library is transferred. Following the attribution link intentionally is not an automatic request; unknown routes do not render the cohort shell as a success page.
- **AC8 — Mobile viewport.** Given each B-owned HTML state, including the 503 page, when loaded on either phone profile, then `<head>` contains exactly one `meta[name="viewport"]` with `width=device-width` and `initial-scale=1`, without disabling or limiting user zoom, and the browser reports a 390 CSS px layout viewport. Do not rely only on the configured emulation width.
- **AC9 — Script failure and text safety.** Given JavaScript disabled or the application script blocked, when a user loads `/`, submits a filter, and follows pagination, then the server-rendered form and one copy of the table remain usable and preserve the 001 contract. With enhancement enabled, query and dataset text containing HTML-like characters remains literal text or a form value; it is not inserted as HTML.
- **AC10 — Performance budget.** Given the production image limited to 512 MB and 0.5 CPU and a separate pinned Chromium runner, when measuring five first visits to `/` using fresh browser contexts, then the sum of the initial JavaScript and CSS response bodies, measured offline with `gzip -n -6` per decoded body, is at most 100 KiB, and median time from navigation start to the first painted frame with the page heading and first cohort row visible is at most 2.5 seconds. Run the 390 CSS px profile with 4× browser CPU throttling and network emulation of 10 Mbit/s downstream, 5 Mbit/s upstream and 100 ms latency. Record runner, browser version, the measurement method and cold/warm server state separately. These are draft thresholds, not measured results.

## File plan

| Path | Purpose |
|---|---|
| `frontend/` | Svelte/TypeScript sources, components, Vite manifest and lockfile |
| `src/ida/templates/` | Shell and responsive server-rendered table/error pages preserving 001 |
| `src/ida/app.py` | Ordered integration only if needed for local assets |
| `Dockerfile` | Multi-stage asset build and local serving integration |
| `tests/frontend/` | Public browser scenarios, controlled fixtures and browser profiles isolated from A |
| `.github/workflows/` | Browser and dependency evidence; preserve the existing offline gate |

## Breakdown (proposal)

1. Frontend toolchain, pinned dependencies, tokens and component foundation.
2. Shell, viewport metadata, navigation, themes and responsive states.
3. Cohort table presentation with preserved HTTP behavior, touch and script-failure checks.
4. Production asset integration, browser matrix and measured performance evidence.

A and B may run concurrently only when their exact changed paths are disjoint. If B needs `src/ida/app.py`, queue that edit after A's final change to the file merges or use a separately ordered integration seam with one owner. File separation does not imply simultaneous builder capacity.

## Risks and open points

- Visual approval is recorded in [the design handoff](DESIGN.md) for all 12 images in the final `spec-003-r3` set. The approval covers the image set only; it does not establish runtime acceptance or authorize freeze, implementation, or merge.
- Automated WebKit and Chromium profiles do not prove real-device operation. The owner accepts this residual gap for deployment: no physical device is needed to pass automated acceptance. The owner does a brief phone smoke check after deployment; record the outcome separately and route any regression for triage or rollback.
- Confirm the browser runner and pin its profile versions before dispatching browser slices. Confirm the performance measurement procedure before freeze; no status claim follows from the draft targets alone.

## Acceptance

Run public HTTP regressions and Playwright browser scenarios with test-controlled data. Cover Chromium, Firefox and WebKit at desktop widths, and record compatibility evidence separately for current desktop Chrome, Firefox and Safari; do not label Playwright WebKit as Safari. The two required automated phone projects are **WebKit with an iPhone profile** and **Chromium with an Android profile**, each set to a **390 CSS px** portrait viewport with touch and mobile emulation enabled. Both projects must pass in both themes; neither can substitute for the other. Report desktop browser results and the two emulated results separately, with browser versions and viewport. Browser tests use only the test-controlled local application; they require no external network at execution time. The factory host's official holdout acceptance, when requested for this revision, is a separate release gate outside this repository; neither images nor public test results replace it. The owner's physical-device smoke check happens shortly after deployment and is not a pre-deploy gate.
