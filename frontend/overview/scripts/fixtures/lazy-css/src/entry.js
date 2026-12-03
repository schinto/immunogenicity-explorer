// Production-build fixture: the entry lazily imports a module that references
// CSS, so the emitted preload helper has to resolve that CSS under the overview
// mount. It is never part of the shipped dashboard bundle.
export function loadPanel() {
  return import("./panel.js");
}

loadPanel().then((module) => module.panel);
