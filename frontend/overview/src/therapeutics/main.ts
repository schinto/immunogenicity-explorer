// Progressive-enhancement entry for the server-rendered therapeutic detail
// page (spec 005, Workstream E). Slice 5 is packaging only: this module marks
// the page as enhanced so later slices can attach linked focus, detail and
// history behaviour without duplicating any native interaction region.
//
// The build stays inside the owner-approved budget: it imports no ECharts
// module. The smallest production ECharts chart (scatter + grid + renderer)
// measures over the 350 KiB decoded cap, and the frozen E view allows an
// accessible distribution summary instead of a client-rendered chart.

import { markEnhanced } from "./enhancement";

markEnhanced(document.documentElement);
