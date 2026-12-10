// Runtime registration probe for the therapeutics enhancement entry
// (spec 005, AC9).
//
// The build-output gate in `registration.mjs` proves which ECharts installer
// modules are *present* in the emitted chunks. Presence is not registration: a
// later change could import `ScatterChart` and only call `use([ScatterChart])`
// behind a condition the ordinary page never satisfies, and every module-level
// check would still pass. This probe closes that gap by importing the real
// emitted entry, using the exact `echarts` instance it registered its modules
// on, and rendering each frozen requirement:
//
//   BarChart         -> bar series renders
//   ScatterChart     -> scatter series renders
//   GridComponent    -> the Cartesian axes of those charts render
//   TooltipComponent -> a configured tooltip is recognised
//   SVGRenderer      -> the chart paints to SVG
//
// ECharts reports a missing chart or component by logging
// "<...> is used but not imported" instead of throwing, so the probe treats
// those messages as failures; a missing renderer throws from `init`.
//
// The probe is run by `gate.test.mjs` against `dist-therapeutics/entry.js`
// after the production build, and by the `image` job's build stage, so a
// conditional registration fails the build instead of shipping a broken
// enhancement.

/** Collect the ECharts "is used but not imported" complaints of one call. */
function captureMessages(callback) {
  const messages = [];
  const originalError = console.error;
  const originalWarn = console.warn;
  console.error = (...args) => messages.push(args.join(" "));
  console.warn = (...args) => messages.push(args.join(" "));
  try {
    return { value: callback(), messages };
  } finally {
    console.error = originalError;
    console.warn = originalWarn;
  }
}

const AXES = {
  xAxis: { type: "category", data: ["alpha", "beta"] },
  yAxis: { type: "value" },
};

const OPTIONS = {
  bar: { ...AXES, series: [{ type: "bar", data: [1, 3] }] },
  scatter: { ...AXES, series: [{ type: "scatter", data: [[0, 1], [1, 2]] }] },
  tooltip: {
    ...AXES,
    tooltip: { show: true, trigger: "axis" },
    series: [{ type: "bar", data: [1, 3] }],
  },
};

function render(init, option) {
  const chart = init(null, null, {
    renderer: "svg",
    ssr: true,
    width: 480,
    height: 320,
  });
  try {
    chart.setOption(option);
    return chart.renderToSVGString();
  } finally {
    chart.dispose();
  }
}

/** Render one option, treating a throw as an empty, failed rendering. */
function attempt(init, option) {
  try {
    return { ...captureMessages(() => render(init, option)), error: null };
  } catch (error) {
    return { value: "", messages: [], error };
  }
}

/** True when ECharts reported a chart/component that was never registered. */
function importComplaint(messages, seriesOrComponent) {
  const needle = `${seriesOrComponent} is used but not imported`;
  return messages.some((message) => message.includes(needle));
}

/**
 * Probe the emitted entry's live registration state.
 *
 * @param {{ init?: unknown }} entry The imported emitted entry module.
 * @returns {string[]} One problem per inactive required registration; empty
 *   means all five are active on the ordinary execution path.
 */
export function registrationProblems(entry) {
  const problems = [];
  if (typeof entry.init !== "function") {
    return [
      "the emitted entry does not export the ECharts init its modules were registered on",
    ];
  }
  const init = entry.init;

  // One bar render serves three checks. ECharts reports a missing series type
  // only once per process, so the same rendering must not be repeated.
  const bar = attempt(init, OPTIONS.bar);
  const barMarkup = String(bar.value);

  // SVGRenderer: without the registered painter, init/render throws.
  if (!barMarkup.startsWith("<svg")) {
    const reason = bar.error ? `: ${String(bar.error.message).split("\n")[0]}` : "";
    problems.push(
      `SVGRenderer is not active: the emitted entry did not paint SVG${reason}`,
    );
  }

  // GridComponent: the Cartesian grid's axes must be laid out and painted.
  if (!barMarkup.includes("alpha") || !barMarkup.includes("beta")) {
    problems.push(
      "GridComponent is not active: the emitted entry did not paint the Cartesian axes",
    );
  }

  // BarChart: a bar series must render, and ECharts must not report the
  // unregistered series type it would otherwise drop silently.
  if (importComplaint(bar.messages, "bar") || !barMarkup.includes("<path")) {
    problems.push("BarChart is not active: the emitted entry did not render a bar series");
  }

  // ScatterChart: same discipline for the scatter series.
  const scatter = attempt(init, OPTIONS.scatter);
  if (
    importComplaint(scatter.messages, "scatter") ||
    !String(scatter.value).includes("<path")
  ) {
    problems.push(
      "ScatterChart is not active: the emitted entry did not render a scatter series",
    );
  }

  // TooltipComponent: ECharts logs when the configured component is unknown.
  const tooltip = attempt(init, OPTIONS.tooltip);
  if (importComplaint(tooltip.messages, "tooltip")) {
    problems.push(
      "TooltipComponent is not active: the emitted entry did not register the tooltip component",
    );
  }

  return problems;
}

/**
 * Import one emitted entry and probe its registrations.
 *
 * @param {string} entryUrl Absolute file URL of the emitted entry.
 * @returns {Promise<string[]>} Problems, empty when the entry is sound.
 */
export async function probeEmittedEntry(entryUrl) {
  const entry = await import(entryUrl);
  return registrationProblems(entry);
}
