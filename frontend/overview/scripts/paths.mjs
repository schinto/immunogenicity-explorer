// Same-origin overview mount shared by the Vite build and the Python server.
//
// Spec 004 serves the built dashboard from `ida/static/overview/` behind the
// existing `/assets` mount, so every emitted asset URL is rooted there. The
// Vite `base` must use the trailing slash form; the manifest inventory uses the
// prefix without it because it concatenates `/<file>` itself.

/** Mount prefix of the overview assets, without a trailing slash. */
export const OVERVIEW_ASSET_MOUNT = "/assets/overview";

/** Vite `base` for the overview build; a trailing slash is required. */
export const OVERVIEW_BASE = `${OVERVIEW_ASSET_MOUNT}/`;
