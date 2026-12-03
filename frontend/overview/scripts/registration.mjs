// Build-output registration gate for the overview bundle (spec 004 AC15).
//
// The frozen toolchain registers exactly BarChart, ScatterChart,
// GridComponent, TooltipComponent and SVGRenderer. Source pins and HTTP 200s
// cannot prove that: a build can tree-shake a required installer away or pull
// in a chart/renderer nobody approved. This gate inspects the modules of the
// chunks Vite actually emitted and fails the build on either change.
//
// The module ids here are the package paths of the ECharts installers. The
// markup of the ids is stable across the pinned ECharts 6.1.0 release.

/** Installers the approved dashboard registration must pull into the bundle. */
export const REQUIRED_INSTALLERS = [
  "echarts/lib/chart/bar/install.js",
  "echarts/lib/chart/scatter/install.js",
  "echarts/lib/component/grid/install.js",
  "echarts/lib/component/tooltip/install.js",
  "echarts/lib/renderer/installSVGRenderer.js",
];

/** Chart directories whose installer modules may appear in the output. */
export const APPROVED_CHART_DIRECTORIES = ["bar", "scatter"];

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

function normalizeId(id) {
  const posix = String(id).replaceAll("\\", "/");
  const marker = "node_modules/";
  const index = posix.lastIndexOf(marker);
  return index === -1 ? posix : posix.slice(index + marker.length);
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

/** Return the human-readable registration problems; empty means approved. */
export function registrationProblems(ids) {
  const problems = [];
  const present = new Set(ids);
  for (const required of REQUIRED_INSTALLERS) {
    if (!present.has(required)) {
      problems.push(`required module is missing from the build output: ${required}`);
    }
  }
  for (const id of ids) {
    const chart = id.match(/^echarts\/lib\/chart\/([^/]+)\/install[^/]*\.js$/);
    if (chart && !APPROVED_CHART_DIRECTORIES.includes(chart[1])) {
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
    if (id.startsWith("echarts/dist/echarts") || id === "echarts/index.js") {
      problems.push(`all-in-one ECharts bundle imported: ${id}`);
    }
  }
  return problems;
}

/** Vite/Rollup plugin that fails the build on a registration violation. */
export function registrationGate() {
  return {
    name: "overview-registration-gate",
    generateBundle(_options, bundle) {
      const modules = collectModuleIds(bundle);
      const problems = registrationProblems(modules);
      if (problems.length > 0) {
        throw new Error("overview registration gate failed:\n" + problems.join("\n"));
      }
      // Record the build-output inventory next to the manifest so the build
      // metrics and the installed image can verify the approved registration
      // without a sourcemap or a guessed chunk name.
      this.emitFile({
        type: "asset",
        fileName: "overview-modules.json",
        source:
          JSON.stringify({ requiredModules: REQUIRED_INSTALLERS, modules }, null, 2) + "\n",
      });
    },
  };
}
