// The single progressive-enhancement switch for the detail page. Later slices
// extend this module with linked focus, disclosure and history behaviour; the
// server-rendered page and its native forms remain the full fallback.

export const ENHANCED_ATTRIBUTE = "data-therapeutics-enhanced";

export function markEnhanced(root: HTMLElement): void {
  root.setAttribute(ENHANCED_ATTRIBUTE, "true");
}
