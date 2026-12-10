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
export default defineConfig({
  base: "/assets/therapeutics/",
  plugins: [therapeuticsRegistrationGate()],
  build: {
    manifest: "manifest.json",
    outDir: "dist-therapeutics",
    emptyOutDir: true,
    sourcemap: false,
    rollupOptions: {
      input: "src/therapeutics/main.ts",
      output: {
        entryFileNames: "entry.js",
        chunkFileNames: "chunks/[name].js",
        assetFileNames: "assets/[name][extname]",
      },
    },
  },
});
