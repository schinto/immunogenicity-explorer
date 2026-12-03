// Behavioral test for the overview asset base (spec 004 AC15).
//
// A dynamic import that references CSS makes Vite emit a preload helper that
// prefixes each dependency with `base`. If base is `/`, a browser requests
// `/assets/<file>.css`, which is outside the `/assets/overview/` mount and
// rejects the import. This test loads the real `vite.config.ts`, builds a
// fixture with a lazy CSS import, and asserts the emitted helper resolves the
// dependency under the overview mount. A negative-control build with base `/`
// must not.
//
// Run with: node --test scripts/*.test.mjs

import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

import { build, loadConfigFromFile } from "vite";

import { OVERVIEW_BASE } from "./paths.mjs";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const FIXTURE = join(ROOT, "scripts", "fixtures", "lazy-css");
const buildDirectories = [];

test.after(() => {
  for (const directory of buildDirectories) {
    rmSync(directory, { recursive: true, force: true });
  }
});

async function buildFixture(base) {
  const outDir = mkdtempSync(join(tmpdir(), "overview-lazy-css-"));
  buildDirectories.push(outDir);
  await build({
    root: FIXTURE,
    configFile: false,
    logLevel: "silent",
    base,
    build: {
      outDir,
      emptyOutDir: true,
      manifest: "manifest.json",
      rollupOptions: { input: "src/entry.js" },
    },
  });
  const manifest = JSON.parse(readFileSync(join(outDir, "manifest.json"), "utf8"));
  const entry = manifest["src/entry.js"];
  const panel = manifest["src/panel.js"];
  const chunk = readFileSync(join(outDir, entry.file), "utf8");
  return { outDir, entry, panel, chunk };
}

test("the real vite config serves the overview from the assets mount", async () => {
  const loaded = await loadConfigFromFile(
    { command: "build", mode: "production" },
    join(ROOT, "vite.config.ts"),
  );

  assert.ok(loaded, "vite.config.ts could not be loaded");
  assert.equal(loaded.config.base, OVERVIEW_BASE);
  assert.equal(OVERVIEW_BASE, "/assets/overview/");
});

test("a lazy CSS dependency is requested under the overview mount", async () => {
  const { entry, panel, chunk } = await buildFixture(OVERVIEW_BASE);

  assert.equal(panel.isDynamicEntry, true);
  assert.equal(panel.css.length, 1);
  const cssFile = panel.css[0];
  assert.ok(chunk.includes(cssFile), "the emitted helper does not reference the lazy CSS file");

  // The generated preload helper prefixes dependencies with the mount base.
  const prefixer = new RegExp("`" + OVERVIEW_BASE.replaceAll("/", "\\/") + "`\\s*\\+");
  assert.match(chunk, prefixer, "the preload helper does not prefix with the overview base");

  const resolved = new URL(OVERVIEW_BASE + cssFile, "https://example.test").pathname;
  assert.equal(resolved, `/assets/overview/${cssFile}`);
  assert.ok(resolved.startsWith("/assets/overview/"));
  assert.equal(entry.file.split("/")[0], "assets");
});

test("the negative control with base / does not resolve inside the mount", async () => {
  const { chunk } = await buildFixture("/");

  assert.ok(!chunk.includes("/assets/overview/"));
  assert.match(chunk, /`\/`\s*\+/);
});
