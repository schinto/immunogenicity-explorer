import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vite";

import { OVERVIEW_BASE } from "./scripts/paths.mjs";
import { registrationGate } from "./scripts/registration.mjs";

// The overview is a local Svelte dashboard mounted into the shared server
// shell. Vite emits the production bundle and its manifest into `dist/`; the
// image build installs that directory as `ida/static/overview/`. The manifest
// is the source of truth for the entry and every reachable chunk, including
// lazy dynamic imports. The entry is content-addressed like every other
// chunk; the image build reads the manifest and writes the emitted entry
// filename into the served shell, so the page never hardcodes a chunk name.
export default defineConfig({
  // Assets are served from the overview mount, not the site root. Without this
  // base, the preload helper of a dynamic import prefixes emitted CSS with `/`,
  // producing `/assets/<file>.css` instead of `/assets/overview/assets/<file>.css`.
  base: OVERVIEW_BASE,
  plugins: [svelte(), registrationGate()],
  build: {
    manifest: "manifest.json",
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    rollupOptions: {
      input: "src/main.ts",
      output: {
        entryFileNames: "entry-[hash].js",
        chunkFileNames: "chunks/[name]-[hash].js",
        assetFileNames: "assets/[name]-[hash][extname]",
      },
    },
  },
});
