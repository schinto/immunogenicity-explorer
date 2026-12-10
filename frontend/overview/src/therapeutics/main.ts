// Progressive-enhancement entry for the server-rendered therapeutic detail
// page (spec 005, Workstream E). Slice 5 packages the real pinned production
// build: the entry registers the frozen ECharts modules (see `charts.ts`) and
// marks the page as enhanced so later slices can attach linked focus, detail
// and history behaviour without duplicating any native interaction region.
//
// The registration is a module side effect, so the pinned installers stay in
// the emitted bundle and the build-output gate can verify them. The
// server-rendered page and its native forms remain the complete fallback.

import { ECHARTS_REGISTRATIONS } from "./charts";
import { markEnhanced } from "./enhancement";

markEnhanced(document.documentElement);

// Exposed for the packaging checks and Slice 6; the constant pins the
// registration list the build-output gate verifies.
export { ECHARTS_REGISTRATIONS };
