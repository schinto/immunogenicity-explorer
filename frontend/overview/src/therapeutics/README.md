# Therapeutics enhanced entry

Spec 005 keeps `/therapeutics/{slug}` server-rendered; this directory is the
single progressive-enhancement entry loaded by the detail shell. Slice 5 ships
packaging only. Linked focus, detail, filter/history and recovery behaviour
remain Slice 6.

## Budget decision

AC9 caps the decoded production JavaScript reachable from the E detail entry at
350 KiB (358,400 bytes), counting shared and lazy chunks once per URL. The
frozen spec asks for a measurement with the required ECharts modules before
frontend work. Measured with the pinned Vite 8 / ECharts 6.1.0 toolchain
(production build, one entry, no sourcemap):

| Registration | Decoded bytes |
|---|---|
| ScatterChart + GridComponent + CanvasRenderer | 451,567 |
| ScatterChart + GridComponent + SVGRenderer | 459,152 |
| BarChart + GridComponent + TooltipComponent + SVGRenderer | 495,342 |
| BarChart + ScatterChart + GridComponent + TooltipComponent + SVGRenderer | 508,868 |

Every ECharts registration exceeds the 350 KiB cap before any page code, and
the measured bytes cannot be reduced by dropping a mandatory module without
changing the chart. The frozen E view explicitly allows an accessible
distribution summary instead of a client-rendered chart, so the entry imports
no chart library and the server-rendered panels remain the complete view. This
is reported to the owner; Slice 6 does not raise the cap or remove a required
module.

## Build

```bash
cd frontend/overview
./node_modules/.bin/vite build --config vite.therapeutics.config.ts
node src/therapeutics/build-metrics.mjs dist-therapeutics
cp -r dist-therapeutics/. ../../src/ida/static/therapeutics/
```

The image build runs the same two commands with the pinned Node 24.22.3 and
installs the output as `ida/static/therapeutics/`. The committed copy exists so
the browser CI job, which serves checkout sources, has the same manifest-selected
entry. `therapeutics-metrics.json` records the measured files and caps.
