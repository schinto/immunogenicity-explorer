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
// The emitted entry is an ES module: the packaging checks import it and
// exercise the same `echarts` instance to prove the five registrations are
// active on the ordinary page path, not merely present in the bundle.

import { ECHARTS_REGISTRATIONS, init } from "./charts";
import { markEnhanced } from "./enhancement";

// Guarded so the emitted module can also be imported by the packaging checks
// outside a browser; in the served page the guard is always true.
if (typeof document !== "undefined") markEnhanced(document.documentElement);

// Exposed for the packaging checks and Slice 6: the constant pins the
// registration list the build-output gate verifies, and `init` is the exact
// ECharts instance the emitted entry registered its modules on.
export { ECHARTS_REGISTRATIONS, init };
