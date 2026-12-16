// Runtime registration probe for the therapeutics enhancement entry
// (spec 005 revision 2, AC9).
//
// The build-output gate in `registration.mjs` proves which ECharts installer
// modules are *present* in the emitted chunks. Presence is not registration: a
// change could import every installer and only call `use()` behind a condition
// the ordinary page never satisfies, and a module-level check would still pass.
//
// `charts.ts` therefore records, inside the real emitted entry, which of the
// five installers ECharts' own `use()` actually executed, and exposes that
// record plus the resulting ECharts registry/model state through
// `echartsRegistrationEvidence()`. This probe imports the real emitted entry
// and reads that record. It accepts nothing else: no rendered SVG path, no
// console diagnostic, and no import list substitutes for the install call.
//
// The browser suite (`tests/frontend/test_therapeutics_browser.py`) reads the
// same exported evidence from the ordinary detail page. The probe here runs in
// the pinned Node build stage, where `document` is absent; a variant that
// registers only when `document` is undefined is rejected by the browser
// evidence, not here. The probe still rejects every variant whose registration
// is conditional on the page document.

import { REQUIRED_REGISTRATIONS } from "./registration.mjs";

/**
 * Corroborating evidence per required registration, read from the ECharts
 * registry/model the installers produced. GridComponent has no distinct
 * registry signature because ScatterChart transitively installs the simple
 * grid, so its explicit evidence is the recorded install call itself.
 */
const CORROBORATION = {
  BarChart: (evidence) => evidence.series.includes("bar"),
  ScatterChart: (evidence) => evidence.series.includes("scatter"),
  GridComponent: (evidence) => evidence.grid,
  TooltipComponent: (evidence) => evidence.tooltip,
  SVGRenderer: (evidence) => evidence.painter === "svg",
};

function inactive(name, reason) {
  return `${name} is not active: ${reason}`;
}

/**
 * Probe the emitted entry's live registration state.
 *
 * @param {{ echartsRegistrationEvidence?: unknown }} entry The imported entry.
 * @returns {string[]} One problem per inactive required registration; empty
 *   means all five are active on the ordinary execution path.
 */
export function registrationProblems(entry) {
  if (typeof entry.echartsRegistrationEvidence !== "function") {
    return [
      "the emitted entry does not export the registration evidence its install calls are recorded in",
    ];
  }

  const evidence = entry.echartsRegistrationEvidence();
  const problems = [];
  // Registry/model corroboration is only meaningful when the whole option was
  // processed; one missing registration makes ECharts drop later components,
  // so the recorded install call is the authoritative per-installer evidence.
  const allInstallersActive = REQUIRED_REGISTRATIONS.every(
    (name) => evidence.installers[name],
  );
  for (const name of REQUIRED_REGISTRATIONS) {
    if (!evidence.installers[name]) {
      problems.push(
        inactive(name, "the emitted entry did not run its installer on the ordinary page path"),
      );
      continue;
    }
    const corroborated = CORROBORATION[name]?.(evidence) ?? true;
    if (allInstallersActive && !corroborated) {
      problems.push(
        inactive(name, "the ECharts registry does not expose what the installer registers"),
      );
    }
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
