// Build-output registration gate for the therapeutics enhancement entry
// (spec 005, AC9).
//
// The frozen enhanced view requires BarChart, ScatterChart, GridComponent,
// TooltipComponent and SVGRenderer. Source pins and HTTP 200s cannot prove
// that: a build can tree-shake a required installer away or pull in a chart or
// renderer nobody approved. This gate inspects the modules of the chunks Vite
// actually emitted and fails the build on either change. The module ids are the
// package paths of the ECharts installers and are stable across the pinned
// ECharts 6.1.0 release.

/** Installers the required enhanced-view registration must pull into the bundle. */
export const REQUIRED_INSTALLERS = [
  "echarts/lib/chart/bar/install.js",
  "echarts/lib/chart/scatter/install.js",
  "echarts/lib/component/grid/install.js",
  "echarts/lib/component/tooltip/install.js",
  "echarts/lib/renderer/installSVGRenderer.js",
];

/** The public registration names the installers above implement, in AC9 order. */
export const REQUIRED_REGISTRATIONS = [
  "BarChart",
  "ScatterChart",
  "GridComponent",
  "TooltipComponent",
  "SVGRenderer",
];

/** The E entry's own modules; dropping any of them is a packaging regression. */
export const REQUIRED_APP_MODULES = [
  "src/therapeutics/main.ts",
  "src/therapeutics/charts.ts",
  "src/therapeutics/enhancement.ts",
];

// The exact chart installer paths the approved build may contain. Matching a
// chart directory instead would let a second installer of the same family
// (ECharts' `installPictorialBar.js` under `chart/bar`, for example) through
// without an approved registration change.
export const APPROVED_CHART_INSTALLERS = [
  "echarts/lib/chart/bar/install.js",
  "echarts/lib/chart/scatter/install.js",
];

/** Renderer installer file names that may appear in the output. */
export const APPROVED_RENDERERS = ["installSVGRenderer.js"];

// ECharts installers of the approved components, including the transitive
// support the pinned grid/tooltip installers pull in. Any other component
// installer (a `DatasetComponent`, for example) is a registration change and
// must fail the gate.
export const APPROVED_COMPONENT_INSTALLERS = [
  "echarts/lib/component/axisPointer/install.js",
  "echarts/lib/component/grid/install.js",
  "echarts/lib/component/grid/installSimple.js",
  "echarts/lib/component/tooltip/install.js",
];

/** Every module id the approved build must contain. */
export const REQUIRED_MODULES = [...REQUIRED_APP_MODULES, ...REQUIRED_INSTALLERS];

/** Normalize an emitted module id to its package/source-relative form. */
function normalizeId(id) {
  const posix = String(id).replaceAll("\\", "/");
  const marker = "node_modules/";
  const index = posix.lastIndexOf(marker);
  if (index !== -1) return posix.slice(index + marker.length);
  const source = posix.lastIndexOf("/src/therapeutics/");
  return source === -1 ? posix : posix.slice(source + 1);
}

/** Collect the normalized module ids of every emitted chunk. */
export function collectModuleIds(bundle) {
  const ids = new Set();
  for (const output of Object.values(bundle)) {
    if (output.type !== "chunk" || !output.modules) continue;
    for (const id of Object.keys(output.modules)) {
      ids.add(normalizeId(id));
    }
  }
  return [...ids].sort();
}

/** Return the human-readable module problems; empty means approved. */
export function moduleProblems(ids) {
  const problems = [];
  const present = new Set(ids);
  for (const required of REQUIRED_MODULES) {
    if (!present.has(required)) {
      problems.push(`required module is missing from the build output: ${required}`);
    }
  }
  for (const id of ids) {
    const chart = id.match(/^echarts\/lib\/chart\/[^/]+\/install[^/]*\.js$/);
    if (chart && !APPROVED_CHART_INSTALLERS.includes(id)) {
      problems.push(`unapproved chart installer in the build output: ${id}`);
    }
    const renderer = id.match(/^echarts\/lib\/renderer\/(install[^/]*\.js)$/);
    if (renderer && !APPROVED_RENDERERS.includes(renderer[1])) {
      problems.push(`unapproved renderer installer in the build output: ${id}`);
    }
    const component = id.match(/^echarts\/lib\/component\/[^/]+\/install[^/]*\.js$/);
    if (component && !APPROVED_COMPONENT_INSTALLERS.includes(id)) {
      problems.push(`unapproved component installer in the build output: ${id}`);
    }
    if (id === "echarts/index.js" || id === "echarts/dist/echarts.js") {
      problems.push(`all-in-one ECharts bundle imported: ${id}`);
    }
  }
  return problems;
}

/** Vite/Rollup plugin that fails the build on a module violation. */
export function therapeuticsRegistrationGate() {
  return {
    name: "therapeutics-registration-gate",
    generateBundle(_options, bundle) {
      const modules = collectModuleIds(bundle);
      const problems = moduleProblems(modules);
      if (problems.length > 0) {
        throw new Error("therapeutics module gate failed:\n" + problems.join("\n"));
      }
      // Record the build-output inventory next to the manifest so the build
      // metrics and the installed image can verify the approved registration
      // without a sourcemap or a guessed chunk name.
      this.emitFile({
        type: "asset",
        fileName: "therapeutics-modules.json",
        source:
          JSON.stringify(
            {
              requiredModules: REQUIRED_MODULES,
              requiredRegistrations: REQUIRED_REGISTRATIONS,
              modules,
            },
            null,
            2,
          ) + "\n",
      });
    },
  };
}
