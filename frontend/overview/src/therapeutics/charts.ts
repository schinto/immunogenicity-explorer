// The one ECharts registration point for the therapeutics enhancement entry
// (spec 005, AC9). The frozen enhanced view requires bar and scatter series,
// the Cartesian grid, tooltips and the SVG renderer, so exactly those five
// installers are registered: BarChart, ScatterChart, GridComponent,
// TooltipComponent and SVGRenderer. Named imports from `echarts/core` keep the
// all-in-one bundle and unused chart families out.
//
// Registration is observed, not declared. Each pinned installer is passed to
// ECharts' own `use()` through a watcher that runs the installer and only then
// records that its install function executed. `echartsRegistrationEvidence()`
// reports that record plus the resulting ECharts registry state, so a
// conditional `use()` that the ordinary page skips cannot claim the module is
// registered.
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

export type EChartsRegistrationName = (typeof ECHARTS_REGISTRATIONS)[number];

/** The installer function of every required registration, in AC9 order. */
const INSTALLERS: readonly (readonly [EChartsRegistrationName, unknown])[] = [
  ["BarChart", BarChart],
  ["ScatterChart", ScatterChart],
  ["GridComponent", GridComponent],
  ["TooltipComponent", TooltipComponent],
  ["SVGRenderer", SVGRenderer],
];

// Marks an installer only after ECharts itself has run it. A registration call
// the ordinary page skips never reaches the installer, so it is never marked.
const executedInstallers = new Set<EChartsRegistrationName>();

function watchedInstaller(
  name: EChartsRegistrationName,
  installer: unknown,
): (registers: never) => void {
  return (registers: never) => {
    (installer as (registers: never) => void)(registers);
    executedInstallers.add(name);
  };
}

// registration-controls: begin
// The build-registration controls in `registration-controls.mjs` replace this
// block in a scratch copy to produce one inactive required installer per
// production build. Keep the markers for those public controls.
use(
  INSTALLERS.map(([name, installer]) => watchedInstaller(name, installer)) as never,
);
// registration-controls: end

/** Registry and model state observed after the ordinary module evaluation. */
export interface EChartsRegistrationEvidence {
  /** Which required installer install functions actually ran on this page. */
  installers: Record<EChartsRegistrationName, boolean>;
  /** Registered series model subtypes the ECharts registry resolves. */
  series: string[];
  /** Whether the Cartesian grid model is resolvable (scatter provides one too). */
  grid: boolean;
  /** Whether the tooltip component model is resolvable. */
  tooltip: boolean;
  /** Painter type the SVG renderer registration makes available, else null. */
  painter: string | null;
  /** Present only when even the evidence rendering could not run. */
  error?: string;
}

/**
 * Report the live registration state of this entry.
 *
 * The function is read by the browser evidence after the ordinary detail page
 * has executed the entry. It never registers anything itself: it only inspects
 * the record of the install calls the entry already made and the ECharts model
 * they produced.
 */
export function echartsRegistrationEvidence(): EChartsRegistrationEvidence {
  const installers = Object.fromEntries(
    INSTALLERS.map(([name]) => [name, executedInstallers.has(name)]),
  ) as Record<EChartsRegistrationName, boolean>;

  let series: string[] = [];
  let grid = false;
  let tooltip = false;
  let painter: string | null = null;
  let error: string | undefined;

  try {
    const chart = init(null, null, {
      renderer: "svg",
      ssr: true,
      width: 1,
      height: 1,
    });
    try {
      painter =
        (
          chart as unknown as {
            getZr(): { painter?: { type?: string } };
          }
        ).getZr().painter?.type ?? null;
      chart.setOption({
        xAxis: { type: "category", data: ["alpha", "beta"] },
        yAxis: { type: "value" },
        tooltip: { show: true },
        series: [
          { type: "bar", data: [1, 3] },
          { type: "scatter", data: [[0, 1], [1, 2]] },
        ],
      });
      const model = (
        chart as unknown as {
          getModel(): {
            getSeries(): { subType: string }[];
            getComponent(mainType: string): unknown;
          };
        }
      ).getModel();
      series = model.getSeries().map((item) => item.subType).sort();
      grid = Boolean(model.getComponent("grid"));
      tooltip = Boolean(model.getComponent("tooltip"));
    } finally {
      chart.dispose();
    }
  } catch (raised) {
    error = raised instanceof Error ? raised.message : String(raised);
  }

  const evidence: EChartsRegistrationEvidence = {
    installers,
    series,
    grid,
    tooltip,
    painter,
  };
  if (error !== undefined) evidence.error = error;
  return evidence;
}

export { init };
