// Behavioral regression tests for the real early bundle gate (spec 004 AC15).
//
// These execute `scripts/bundle-metrics.mjs` as a child process against fixture
// manifests, so the assertions cover the production measurement itself: the
// manifest walk, distinct-URL deduplication, eager-wins classification, exact
// per-file level-6 gzip lengths and each cap failing independently.
//
// Run with: node --test scripts/*.test.mjs (inside the pinned Node build stage).

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { gzipSync } from "node:zlib";

import { REQUIRED_INSTALLERS } from "./registration.mjs";

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "bundle-metrics.mjs");
const ENTRY_KEY = "src/main.ts";
const temporaryDirectories = [];

test.after(() => {
  for (const directory of temporaryDirectories) {
    rmSync(directory, { recursive: true, force: true });
  }
});

function temporaryDirectory() {
  const directory = mkdtempSync(join(tmpdir(), "overview-gate-"));
  temporaryDirectories.push(directory);
  return directory;
}

function writeFixture(directory, manifest, files, modules = [...REQUIRED_INSTALLERS]) {
  for (const [name, data] of Object.entries(files)) {
    const path = join(directory, name);
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, data);
  }
  writeFileSync(join(directory, "manifest.json"), JSON.stringify(manifest, null, 2) + "\n");
  writeFileSync(
    join(directory, "overview-modules.json"),
    JSON.stringify({ requiredModules: [...REQUIRED_INSTALLERS], modules }, null, 2) + "\n",
  );
}

function runGate(directory) {
  return spawnSync(process.execPath, [SCRIPT, directory], { encoding: "utf8" });
}

test("measures eager, shared and lazy chunks once with exact level-6 gzip bytes", () => {
  const directory = temporaryDirectory();
  // Two manifest keys point at the same emitted file: `shared-eager` is reached
  // over a static edge and `shared-lazy` over a dynamic one. The file must be
  // inventoried once and classified eager.
  const manifest = {
    [ENTRY_KEY]: { file: "entry.js", imports: ["a"], dynamicImports: ["b"] },
    a: { file: "chunks/a.js", imports: ["shared-eager"], dynamicImports: [] },
    b: { file: "chunks/b.js", imports: ["shared-lazy"], dynamicImports: [] },
    "shared-eager": { file: "chunks/shared.js", imports: [], dynamicImports: [] },
    "shared-lazy": { file: "chunks/shared.js", imports: [], dynamicImports: [] },
  };
  const files = {
    "entry.js": Buffer.from("console.log('entry');\n"),
    "chunks/a.js": Buffer.from("export const a = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';\n"),
    "chunks/b.js": Buffer.from("export const b = 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';\n"),
    // Large and compressible: level 6 and level 9 produce different gzip
    // lengths here, so a wrong compression level cannot pass this assertion.
    "chunks/shared.js": Buffer.from(
      Array.from(
        { length: 4000 },
        (_, index) => `const value${index} = "${"x".repeat(index % 37)}";`,
      ).join("\n"),
    ),
  };
  assert.notEqual(
    gzipSync(files["chunks/shared.js"], { level: 6 }).length,
    gzipSync(files["chunks/shared.js"], { level: 9 }).length,
  );
  writeFixture(directory, manifest, files);

  const result = runGate(directory);
  assert.equal(result.status, 0, result.stderr);

  const report = JSON.parse(readFileSync(join(directory, "bundle-metrics.json"), "utf8"));
  const measured = Object.fromEntries(report.files.map((entry) => [entry.file, entry]));

  assert.deepEqual(Object.keys(measured).sort(), Object.keys(files).sort());
  assert.equal(report.files.length, Object.keys(files).length);
  assert.equal(new Set(report.files.map((entry) => entry.url)).size, report.files.length);

  for (const [name, data] of Object.entries(files)) {
    assert.equal(measured[name].bytes, data.length, name);
    assert.equal(measured[name].gzipBytes, gzipSync(data, { level: 6 }).length, name);
    assert.equal(measured[name].url, `/assets/overview/${name}`);
    assert.match(measured[name].sha256, /^[0-9a-f]{64}$/);
  }

  assert.equal(measured["chunks/shared.js"].lazy, false, "eager wins over the lazy edge");
  assert.equal(measured["chunks/b.js"].lazy, true);
  assert.equal(measured["entry.js"].lazy, false);
  assert.equal(
    report.decodedJsBytes,
    Object.values(files).reduce((sum, data) => sum + data.length, 0),
  );
  assert.equal(
    report.gzipJsBytes,
    Object.values(files).reduce((sum, data) => sum + gzipSync(data, { level: 6 }).length, 0),
  );
});

test("fails when only the decoded JavaScript cap is exceeded", () => {
  const directory = temporaryDirectory();
  // Highly repetitive data: 700 KiB decoded, but only a few hundred gzip bytes.
  const data = Buffer.from("overview-gate-fixture\n".repeat(700 * 1024 / 21));
  assert.ok(data.length > 640 * 1024);
  assert.ok(gzipSync(data, { level: 6 }).length < 224 * 1024);
  writeFixture(
    directory,
    { [ENTRY_KEY]: { file: "entry.js", imports: [], dynamicImports: [] } },
    { "entry.js": data },
  );

  const result = runGate(directory);

  assert.equal(result.status, 1);
  assert.match(result.stderr, /decoded JavaScript is \d+ bytes, cap is 655360/);
  assert.doesNotMatch(result.stderr, /gzip JavaScript is/);
});

test("fails when only the build-gzip JavaScript cap is exceeded", () => {
  const directory = temporaryDirectory();
  // Incompressible data under the decoded cap but over the 224 KiB gzip cap.
  const data = randomBytes(300 * 1024);
  assert.ok(data.length < 640 * 1024);
  assert.ok(gzipSync(data, { level: 6 }).length > 224 * 1024);
  writeFixture(
    directory,
    { [ENTRY_KEY]: { file: "entry.js", imports: [], dynamicImports: [] } },
    { "entry.js": data },
  );

  const result = runGate(directory);

  assert.equal(result.status, 1);
  assert.match(result.stderr, /gzip JavaScript is \d+ bytes, cap is 229376/);
  assert.doesNotMatch(result.stderr, /decoded JavaScript is/);
});

test("fails when a required installer is missing from the build output", () => {
  const directory = temporaryDirectory();
  writeFixture(
    directory,
    { [ENTRY_KEY]: { file: "entry.js", imports: [], dynamicImports: [] } },
    { "entry.js": Buffer.from("export {};\n") },
    REQUIRED_INSTALLERS.filter((installer) => !installer.includes("scatter")),
  );

  const result = runGate(directory);

  assert.equal(result.status, 1);
  assert.match(result.stderr, /required module is missing from the build output: .*scatter/);
});
