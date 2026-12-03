import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vite";

// The overview is a local Svelte dashboard mounted into the shared server
// shell. Vite emits the production bundle and its manifest into `dist/`; the
// image build installs that directory as `ida/static/overview/`. The manifest
// is the source of truth for the entry and every reachable chunk, including
// lazy dynamic imports. The entry keeps the stable name `main.js` so the
// checked-in shell template can reference it without a runtime lookup, while
// every other chunk stays content-addressed.
export default defineConfig({
  plugins: [svelte()],
  build: {
    manifest: "manifest.json",
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    rollupOptions: {
      input: "src/main.ts",
      output: {
        entryFileNames: "main.js",
        chunkFileNames: "chunks/[name]-[hash].js",
        assetFileNames: "assets/[name]-[hash][extname]",
      },
    },
  },
});
