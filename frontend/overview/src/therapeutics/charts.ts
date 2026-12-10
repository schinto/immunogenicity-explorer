// The one ECharts registration point for the therapeutics enhancement entry
// (spec 005, AC9). The frozen enhanced view requires bar and scatter series,
// the Cartesian grid, tooltips and the SVG renderer, so exactly those five
// installers are registered: BarChart, ScatterChart, GridComponent,
// TooltipComponent and SVGRenderer. Named imports from `echarts/core` keep the
// all-in-one bundle and unused chart families out.
//
// The Vite build runs `registration.mjs` as an output gate: it rejects a build
// whose emitted chunks drop one of these installers or pull in an unapproved
// chart, component or renderer. Keep this list and that gate in step.

import { BarChart, ScatterChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { init, use } from "echarts/core";
import { SVGRenderer } from "echarts/renderers";

/** The required ECharts registrations, in the frozen AC9 order. */
export const ECHARTS_REGISTRATIONS = [
  "BarChart",
  "ScatterChart",
  "GridComponent",
  "TooltipComponent",
  "SVGRenderer",
] as const;

use([BarChart, ScatterChart, GridComponent, TooltipComponent, SVGRenderer]);

export { init };
