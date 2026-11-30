# Spec 003: Frontend foundation and design system

| Field | Value |
|---|---|
| Status | Draft |
| Risk | medium |
| Frozen on | — |

## Goal

Users can explore the existing cohort table in a responsive, accessible shell in a desktop browser or on a phone, with the same actions, content, and results. Later UI specs can reuse the shell and its design-system components.

## Non-goals

No live overview dashboard, additional cohort filters, new scientific comparisons, profile or trial pages, or API v2 dependency. The dashboard mockup previews the design system; spec C owns dashboard behavior. Do not load ECharts in B; C will introduce it with the first live charts.

## Context

Spec 001 revision 4 defines `GET /`, the `inn`, `indication`, `route`, and `page` parameters, server-rendered table markup, formatting, empty and error responses, and `/api/cohorts`. `src/ida/app.py` currently registers the root HTML, JSON, and health routes; `src/ida/templates/` holds the Jinja templates. The current Dockerfile serves the FastAPI app and includes the pinned dataset. Public operation requires a read-only runtime and no browser requests to third parties. The existing route and data semantics are preserved, including source order and repeated source row IDs.

## Design and interfaces

- Keep the table at `/`. Keep FastAPI/Jinja server rendering where needed for the existing HTTP and markup contract. Use Svelte, TypeScript, and Vite for progressive enhancement and reusable frontend components. A separate shell URL was rejected because it would split the entry point and existing links.
- Share URL state through the existing query parameters. Use explicit route ownership for future views; no catch-all that intercepts API, asset, health, or disabled documentation routes. B shows only implemented destinations.
- Use a multi-stage image build for the frontend. Ship local assets only: no CDN, analytics, remote fonts, or runtime install. The table can use the existing v1 contract; it does not consume v2. On failed data load, preserve the HTTP 503 and show the notice and attribution in the shell.
- Use the approved scientific-journal direction for color, typography, spacing, and density. Provide light/dark tokens plus navigation, card, KPI tile, chart frame with equivalent table or summary, data table, filter chip, and empty/error components. Static component examples may be verified in a public test fixture rather than released as a new production page.
- Phone layouts may change the presentation, not the available information. At 390 CSS px, fit all seven cohort fields without sideways scrolling by arranging labeled values vertically if needed. Retain accessible field labels and each row's association with its values. Do not shrink touch controls to fit.
- Rollback: redeploy the previous image; no data migration or state rewrite is needed. Existing deep links remain valid across the rollback.

## Acceptance criteria

For AC2–AC5, run at **390 CSS px** in portrait, with touch enabled and no hover, and repeat in light and dark themes. Use a fixture with at least two pages and filters that produce both matching and empty results. Exercise error states using test-controlled unavailable data.

- **AC1 — Existing behavior.** Given the 001 baseline and test-controlled data, when the direct root and v1 URLs are requested, then spec 001's status codes, content types, query handling, table markup and field order, values, result totals, source order, and pagination are unchanged; `/health`, `/openapi.json`, and the 404 policy for disabled interactive docs still work. The context notice and attribution remain readable on all HTML pages owned by B, including the 503 page.
- **AC2 — No horizontal scrolling.** Given the default table, filtered and paginated results, every available expanded navigation state, and empty and unavailable-data states at 390 CSS px, when the page is inspected and operated, then the document's scrollable width does not exceed the viewport width. No nested scroller is needed to reveal a control or any of the seven cohort values. Verify the full labels and values remain available with long representative fixtures; no clipping or CSS masking as a substitute for reflow.
- **AC3 — Navigation.** Given the same implemented destinations on desktop and phone, when a user taps the phone navigation controls, then each desktop destination is reachable and the current destination is indicated. If navigation collapses, tapping its control opens it and tapping a destination or the close control dismisses it. A direct filtered URL, Reload, and browser Back/Forward restore the URL-backed filters and page with the corresponding results.
- **AC4 — Touch parity.** Given the same fixture on desktop and phone, when a user enters and applies each of the three filters, navigates forward and back via the result links, and switches theme, then each operation succeeds on both, with identical rows, counts, and page state for equivalent inputs. The empty state and recovery on a subsequent successful request are reachable without a mouse. No action or essential information requires hover or a drag-only gesture. Desktop keyboard operation and visible focus remain available.
- **AC5 — Target dimensions.** Given every applicable default and expanded state at 390 CSS px, when the enabled controls in the shell and content are measured, then the actual tap area of each is at least **44 CSS px wide and 44 CSS px high**, without overlapping another control. Include navigation links and any menu toggle/close button, theme switch, filter fields and submit button, pagination links, footer links, and any displayed state actions. Test the operable element or hit area, not the glyph or a noninteractive wrapper, and verify that touch near its edge activates the intended control.
- **AC6 — Responsive accessibility.** Given both themes, when the shell and table are used at desktop size and down to 360 CSS px, then content reflows and navigation, forms, states, and attribution remain usable with readable contrast and visible focus. Check WCAG 2.1 AA, including 320 CSS px reflow of the shell and controls. In the component fixture, each chart frame offers a labeled accessible table or equivalent text summary.
- **AC7 — Local assets and unaffected routing.** Given the production image and a network trace started before page load, when the table and its controls are exercised, then all automatic browser requests stay same-origin, the frontend build is served by FastAPI, and no chart library is transferred. Intentional navigation via the attribution link is not an automatic request. Unknown URLs are not mistaken for implemented frontend routes.

## File plan

| File or path | Purpose |
|---|---|
| `frontend/` | Svelte/TypeScript sources, design-system components, Vite build manifest and lockfile |
| `src/ida/templates/` | Shell and server-rendered cohort/error pages retaining the 001 contract |
| `src/ida/app.py` | Ordered integration only if needed to serve built assets and maintain route contracts |
| `Dockerfile` | Multi-stage Vite build and copy of local assets into the FastAPI image |
| `tests/frontend/` | Public fixtures and browser/HTTP checks for B, isolated from A's fixtures |

## Breakdown (proposal)

1. Frontend toolchain, tokens and component foundation.
2. Shell, navigation, themes and responsive states.
3. Cohort table migration with touch, keyboard and route parity tests.
4. Image asset integration, HTTP regression coverage and desktop/phone verification.

A and B may run concurrently only when their exact changed paths are disjoint. If B needs `src/ida/app.py`, queue that edit after A's final change to the file merges, or use a separately ordered integration seam with one owner. Do not claim parallel builder capacity from file separation alone.

## Risks and open points

- Browser automation and device emulation are not evidence of real-device operation. The exact test runners and access to real iOS/Android devices must be confirmed before promising a release date; missing real-device evidence is not a pass.
- Budget first meaningful paint and initial JS/CSS payload against a named CPU/network/device profile before freeze. Measure on the 512 MB / 0.5 CPU deployment envelope; this draft does not claim measured results or set arbitrary thresholds.
- Before freeze, obtain owner approval of the shell, dashboard concept and table as images in light and dark, including a 390 CSS px phone view. Images do not pass runtime criteria. Spec C must separately verify touch interaction, comparable visible information, and chart alternatives in its live dashboard.

## Acceptance

Run the public HTTP and browser scenarios with test-controlled data. Record desktop results for current Chrome, Firefox, and Safari, automated touch coverage at 390 CSS px, and separate real-device smoke evidence for Safari on iOS and Chrome on Android. Verify core navigation, filtering, paging, and theme changes on those phones. Record browser/device versions, viewport, theme, and verdict; distinguish emulated Chromium/Firefox/WebKit runs from branded browsers and real devices. Project holdout acceptance remains outside the repository on the factory host and is separate from image approval or local checks.
