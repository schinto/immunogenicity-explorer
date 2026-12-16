# Therapeutics enhanced entry

Spec 005 keeps `/therapeutics/{slug}` server-rendered; this directory is the
single progressive-enhancement entry loaded by the detail shell. Slice 5 ships
packaging only. Linked focus, detail, filter/history and recovery behaviour
remain Slice 6.

## Module registration and early budget

Spec 005 revision 2 sets the early installed budget at 640 KiB (655,360 bytes)
decoded JavaScript and 224 KiB (229,376 bytes) build-gzip over every distinct
manifest-reachable URL, counted once and including eager, shared and lazy
chunks. Page CSS including the shared shell stays at 48 KiB (49,152 bytes). The
gzip total compresses each of the same files separately with the pinned build
Node's `node:zlib` `gzipSync` at explicit level 6 and default remaining options.

The frozen enhanced view requires five ECharts registrations: `BarChart`,
`ScatterChart`, `GridComponent`, `TooltipComponent` and `SVGRenderer`.
`charts.ts` is their single registration point and `registration.mjs` is the
build-output gate: it inspects the emitted chunk modules, fails when a required
installer is tree-shaken away, and fails on an unapproved chart, component or
renderer installer. `therapeutics-modules.json` records the emitted inventory
and the required registrations next to the manifest.

Registration is proven from the emitted entry itself, not from its import
list. Each installer reaches ECharts' own `use()` through a watcher that only
records it after the install function ran, and the entry exports
`echartsRegistrationEvidence()` with that record plus the registry/model state.
The pinned Chromium suite reads it from the ordinary detail page and the Node
build probe reads it from `dist-therapeutics/entry.js`. Five public production
controls under `tests/fixtures/therapeutics-registration/` keep one installer
in the emitted inventory but register it only when `typeof document` is
undefined (the review's exact false pass), so the browser evidence rejects each
variant for that particular registration while the Node probe alone cannot.
`build-registration-controls.mjs` regenerates them with the pinned toolchain.

Measured with the pinned Vite 8.3.8 / ECharts 6.1.0 toolchain (production
build, one entry, no sourcemap), registered modules and installed decoded bytes:

| Registered ECharts modules | Decoded bytes |
|---|---|
| Bar, Scatter, Grid, Tooltip, SVGRenderer (this entry) | 508,175 |

`therapeutics-metrics.json` records the exact Node and zlib versions, every
reachable URL with its decoded bytes, SHA-256 and level-6 gzip length, both
totals and their signed headroom. The build gate fails independently on a
decoded-only or gzip-only overage and never raises a cap or drops a required
module.

## Build

```bash
cd frontend/overview
./node_modules/.bin/vite build --config vite.therapeutics.config.ts
node src/therapeutics/build-metrics.mjs dist-therapeutics
node --test src/therapeutics/gate.test.mjs
cp -r dist-therapeutics/. ../../src/ida/static/therapeutics/
```

The image build runs the same build and metrics commands with the pinned Node
24.22.3 and installs the output as `ida/static/therapeutics/`, then runs the
gate regression suite against the fresh output. The committed copy exists so
the browser CI job, which serves checkout sources, has the same
manifest-selected entry. Browser CI and image CI must serve equal
relative-path -> decoded-byte SHA-256 maps; the installed-image suite checks
that equality and rejects a changed executable body under an unchanged manifest
and path.
