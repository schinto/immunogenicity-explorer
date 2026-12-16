import { defineConfig } from "vite";

import { therapeuticsRegistrationGate } from "./src/therapeutics/registration.mjs";

// Distinct production build for the Workstream E enhancement on the
// server-rendered therapeutic detail page (spec 005, AC9). It shares the pinned
// Spec 004 toolchain and dependencies with the overview build but emits its own
// assets under `/assets/therapeutics/`.
//
// The entry and chunk names are stable rather than content-addressed because
// the shared Jinja shell references the manifest-selected entry directly and
// both the checkout (browser CI) and the installed image (image CI) must serve
// the same URL. `therapeutics-metrics.json` records the exact installed bytes.
//
// The library-style ES output keeps the entry's exports: the packaging checks
// import the emitted entry and exercise its exported `init` to prove the
// required registrations are active, not merely present in the bundle.
export default defineConfig({
  base: "/assets/therapeutics/",
  plugins: [therapeuticsRegistrationGate()],
  // The library-style ES output does not get Vite's application defaults for
  // `process.env.NODE_ENV`; without this define the emitted module throws
  // "process is not defined" in the browser.
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    manifest: "manifest.json",
    outDir: "dist-therapeutics",
    emptyOutDir: true,
    sourcemap: false,
    lib: {
      entry: "src/therapeutics/main.ts",
      formats: ["es"],
      fileName: () => "entry.js",
    },
    rolldownOptions: {
      output: {
        // Full pinned minification: the library output defaults to a weaker
        // setting that no longer fits the frozen AC9 decoded-byte budget.
        minify: true,
        chunkFileNames: "chunks/[name].js",
        assetFileNames: "assets/[name][extname]",
      },
    },
  },
});
