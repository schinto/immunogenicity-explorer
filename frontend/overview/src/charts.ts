// The one ECharts registration point for the overview. Only the modules the
// dashboard uses are registered: bar and scatter series, the Cartesian grid,
// tooltips and the SVG renderer. Named imports from `echarts/core` keep the
// all-in-one bundle and unused modules out, and every addition must be
// reviewed against the owner-approved early 560 KiB decoded JavaScript gate
// (final 640 KiB) including reachable lazy chunks.
//
// The Vite build runs `scripts/registration.mjs` as an output gate: it rejects
// a build whose emitted modules drop one of these installers or pull in an
// unapproved chart or renderer. Keep this list and that gate in step.
import { BarChart, ScatterChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { init, use } from "echarts/core";
import { SVGRenderer } from "echarts/renderers";

use([BarChart, ScatterChart, GridComponent, TooltipComponent, SVGRenderer]);

export { init };
