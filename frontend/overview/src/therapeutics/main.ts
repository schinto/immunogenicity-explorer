// Progressive-enhancement entry for the server-rendered therapeutic detail
// page (spec 005, Workstream E). Slice 5 packages the real pinned production
// build: the entry registers the frozen ECharts modules (see `charts.ts`) and
// marks the page as enhanced so later slices can attach linked focus, detail
// and history behaviour without duplicating any native interaction region.
//
// The registration is a module side effect, so the pinned installers stay in
// the emitted bundle and the build-output gate can verify them. The
// server-rendered page and its native forms remain the complete fallback.
//
// The emitted entry is an ES module. It records which of the five installers
// ECharts' own `use()` actually ran and exports that record together with the
// resulting registry/model state, so the pinned browser evidence can read it
// from the ordinary detail page instead of inferring registration from an
// import list or a rendered path.

import { ECHARTS_REGISTRATIONS, echartsRegistrationEvidence, init } from "./charts";
import { load, markEnhanced } from "./enhancement";

// Guarded so the emitted module can also be imported by the packaging checks
// outside a browser; in the served page the guard is always true.
if (typeof document !== "undefined") markEnhanced(document.documentElement);

// Exposed for the packaging checks and Slice 6: the constant pins the
// registration list the build-output gate verifies, `echartsRegistrationEvidence`
// reports which installers actually ran on this page, `init` is the exact
// ECharts instance the emitted entry registered its modules on, and `load` is
// the same guarded loader the page uses, for supersession evidence.
export { ECHARTS_REGISTRATIONS, echartsRegistrationEvidence, init, load };
