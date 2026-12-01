# Spec 003 — Approved visual reference and design tokens

## Owner approval

The owner approved all three views of `spec-003-r3` in the Hermes desktop conversation on 2026-11-30, explicitly identifying the final 17:01 CET render. The matching Factory host request is `20261130T160001-render-immunogenicity-explorer-spec-003-r3`, completed at **17:01:37 CET (16:01:37 UTC)** with 12 PNGs and no render errors. The files below are unchanged copies of that output; [SHA-256 manifest](renders/spec-003-r3/SHA256SUMS).

| View | Desktop light | Desktop dark | Phone light | Phone dark |
|---|---|---|---|---|
| Shell | [PNG](renders/spec-003-r3/shell__desktop-light.png) | [PNG](renders/spec-003-r3/shell__desktop-dark.png) | [PNG](renders/spec-003-r3/shell__phone-light.png) | [PNG](renders/spec-003-r3/shell__phone-dark.png) |
| Dashboard preview | [PNG](renders/spec-003-r3/dashboard__desktop-light.png) | [PNG](renders/spec-003-r3/dashboard__desktop-dark.png) | [PNG](renders/spec-003-r3/dashboard__phone-light.png) | [PNG](renders/spec-003-r3/dashboard__phone-dark.png) |
| Cohort table | [PNG](renders/spec-003-r3/table__desktop-light.png) | [PNG](renders/spec-003-r3/table__desktop-dark.png) | [PNG](renders/spec-003-r3/table__phone-light.png) | [PNG](renders/spec-003-r3/table__phone-dark.png) |

Desktop captures use Chromium at 1440 × 900 CSS px; phone captures use WebKit at 390 × 844 CSS px. Full-page PNGs can be taller or device-scaled. This is visual approval, not runtime acceptance or permission to freeze or merge. The shell and cohort table are visual references for B, with one intentional exception: **omit the depicted manual theme button in B**. The approved PNGs are not edited. In B, CSS follows the system theme with no JavaScript. The manual theme switch and dashboard image are references for future workstream C only: neither the dashboard route nor its KPI, card or chart components are delivered by B. The table screenshots are seven-row excerpts, not a change to the 50-row page contract. **`Mockup check` is a render diagnostic only: do not ship the footer line (`#mockup-check`) or its `auditMockup` script.** Keep the required source attribution and research notice in production.

## Color tokens

| Role | Light | Dark |
|---|---|---|
| Canvas | `#edf2f6` | `#101d29` |
| Surface | `#ffffff` | `#172839` |
| Secondary surface / table stripe | `#f1f6fa` | `#1d3143` |
| Text | `#17283a` | `#edf5fc` |
| Secondary text | `#455e71` | `#b4c8d8` |
| Placeholder text | `#556e82` | `#a4bacd` |
| Divider | `#cbd7e1` | `#394e60` |
| Control outline | `#6f889e` | `#728ba2` |
| Shell bar | `#18334b` | `#0c1721` |
| Shell text | `#f1f7fc` | `#f1f7fc` |
| Shell divider | `#6c859a` | `#617a91` |
| Shell active surface | `#284a66` | `#203850` |
| Shell active indicator / focus | `#c2e2ff` | `#a8d7ff` |
| Action, link and main focus blue | `#155b92` | `#99ccf8` |
| Text on primary action | `#ffffff` | `#122638` |
| **Petrol: ADA rate text** | `#08675f` | `#8be0ce` |
| **Petrol: ADA distribution marks** | `#168075` | `#69c6b4` |
| **Blue: quantities and categories** | `#246b9c` | `#80b8e0` |
| Muted reporting status | `#6f869d` | `#94a5b5` |
| Plot track / loading fill | `#e1ebf2` | `#2d4357` |
| Error text | `#793922` | `#ffc0a3` |
| Error surface | `#fbefe9` | `#362924` |

Petrol identifies the ADA rate measure and its distribution. Blue identifies quantities and categories, such as cohort counts grouped by route. Neither color implies a severity level or study ranking. Retain chart labels, scales, and accessible data equivalents. Keep unreported rates distinct from observed zero.

## Type and layout tokens

- **Source Sans 3-derived LedgerSans** (upright and italic, local Latin WOFF2; mockup source release `3.052R`) for the interface. Use 15 px body text, 26 px desktop / 23 px phone page titles, 17 px panel titles, 14 px table values, and 11–13 px contextual labels. Empty filter fields use a neutral italic placeholder (`All substances`, `All categories`, `All routes`), not example values.
- **JetBrains Mono Regular** (local Latin WOFF2) for ADA rates and selected quantitative labels, not field names or running text. Use tabular figures; align the three numeric table columns on the right on desktop and keep the denominator and count alongside the rate. Use the [font manifest and notices specified by B](spec.md#asset-manifest-and-budgets), not a CDN.
- Use a 1280 px maximum frame, 32 px desktop / 16 px phone inline gutters, 4 px control corners, and a visible 2 px outline with a 3 px offset for keyboard focus. At 390 CSS px, enabled tap areas are at least 44 × 44 CSS px.
- On the phone, keep all seven labeled fields in the same table. Give indication category and route separate full-width lines with wrapping values, then group the three measures below them. Do not truncate values, introduce sideways scrolling, or alter reading order to match the screenshots.
