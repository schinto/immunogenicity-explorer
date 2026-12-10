// Behavioral regression tests for the therapeutics build-output gate (spec 005
// revision 2, AC9).
//
// These execute the real `measureBundle()` against fixture manifests, so the
// assertions cover the production measurement itself: the manifest walk,
// distinct-URL deduplication, eager-wins classification, exact per-file
// level-6 gzip lengths, both byte caps and the required-module/registration
// checks, each failing independently. The registration tests call the same
// `moduleProblems()` the Vite plugin uses against the inventory the pinned
// production build actually emitted.
//
// Run with: node --test src/therapeutics/*.test.mjs (inside the pinned Node
// build stage, after `vite build --config vite.therapeutics.config.ts`).

import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { gzipSync } from "node:zlib";

import { CAPS, ENTRY_KEY, MODULES_FILE, measureBundle } from "./build-metrics.mjs";
import {
  APPROVED_COMPONENT_INSTALLERS,
  REQUIRED_INSTALLERS,
  REQUIRED_REGISTRATIONS,
  moduleProblems,
} from "./registration.mjs";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const BUILT_MODULES = join(ROOT, "dist-therapeutics", MODULES_FILE);
const temporaryDirectories = [];

test.after(() => {
  for (const directory of temporaryDirectories) {
    rmSync(directory, { recursive: true, force: true });
  }
});

function temporaryDirectory() {
  const directory = mkdtempSync(join(tmpdir(), "therapeutics-gate-"));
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
    join(directory, MODULES_FILE),
    JSON.stringify(
      {
        requiredModules: [...modules],
        requiredRegistrations: [...REQUIRED_REGISTRATIONS],
        modules: [...modules],
      },
      null,
      2,
    ) + "\n",
  );
}

function builtModules() {
  assert.ok(
    existsSync(BUILT_MODULES),
    `missing ${BUILT_MODULES}; the registration tests require a prior therapeutics build`,
  );
  return JSON.parse(readFileSync(BUILT_MODULES, "utf8")).modules;
}

test("accepts the inventory the pinned production build actually emits", () => {
  const modules = builtModules();

  assert.deepEqual(moduleProblems(modules), []);
  for (const installer of REQUIRED_INSTALLERS) {
    assert.ok(modules.includes(installer), `${installer} is missing from the built inventory`);
  }
  const registrations = JSON.parse(readFileSync(BUILT_MODULES, "utf8")).requiredRegistrations;
  assert.deepEqual(registrations, REQUIRED_REGISTRATIONS);
});

test("allows the approved transitive grid and axis-pointer support", () => {
  const modules = builtModules();

  for (const installer of [
    "echarts/lib/component/axisPointer/install.js",
    "echarts/lib/component/grid/installSimple.js",
  ]) {
    assert.ok(APPROVED_COMPONENT_INSTALLERS.includes(installer), installer);
    assert.ok(modules.includes(installer), `${installer} is missing from the built inventory`);
  }
});

test("rejects a missing required ECharts installer", () => {
  const modules = builtModules().filter((id) => !id.includes("chart/scatter/install.js"));

  const problems = moduleProblems(modules);
  assert.ok(
    problems.includes(
      "required module is missing from the build output: echarts/lib/chart/scatter/install.js",
    ),
    problems.join("\n"),
  );
});

test("rejects an unapproved chart installer", () => {
  const modules = [...builtModules(), "echarts/lib/chart/line/install.js"];

  assert.ok(
    moduleProblems(modules).includes(
      "unapproved chart installer in the build output: echarts/lib/chart/line/install.js",
    ),
  );
});

test("rejects an unapproved component installer", () => {
  const modules = [...builtModules(), "echarts/lib/component/dataset/install.js"];

  assert.ok(
    moduleProblems(modules).includes(
      "unapproved component installer in the build output: echarts/lib/component/dataset/install.js",
    ),
  );
});

test("rejects an unapproved renderer installer", () => {
  const modules = [...builtModules(), "echarts/lib/renderer/installCanvasRenderer.js"];

  assert.ok(
    moduleProblems(modules).includes(
      "unapproved renderer installer in the build output: echarts/lib/renderer/installCanvasRenderer.js",
    ),
  );
});

test("measures eager, shared and lazy chunks once with exact level-6 gzip bytes", () => {
  const directory = temporaryDirectory();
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

  const { report, problems } = measureBundle(directory);
  assert.deepEqual(problems, []);

  const measured = Object.fromEntries(report.files.map((entry) => [entry.file, entry]));
  assert.equal(report.files.length, Object.keys(files).length);
  assert.equal(new Set(report.files.map((entry) => entry.url)).size, report.files.length);
  for (const [name, data] of Object.entries(files)) {
    assert.equal(measured[name].bytes, data.length, name);
    assert.equal(measured[name].gzipBytes, gzipSync(data, { level: 6 }).length, name);
    assert.equal(measured[name].url, `/assets/therapeutics/${name}`);
    assert.match(measured[name].sha256, /^[0-9a-f]{64}$/);
  }
  assert.equal(measured["chunks/shared.js"].lazy, false, "eager wins over the lazy edge");
  assert.equal(measured["chunks/b.js"].lazy, true);
  assert.equal(
    report.decodedJsBytes,
    Object.values(files).reduce((sum, data) => sum + data.length, 0),
  );
  assert.equal(
    report.gzipJsBytes,
    Object.values(files).reduce((sum, data) => sum + gzipSync(data, { level: 6 }).length, 0),
  );
  assert.equal(report.headroom.decodedJsBytes, CAPS.decodedJsBytes - report.decodedJsBytes);
  assert.equal(report.headroom.gzipJsBytes, CAPS.gzipJsBytes - report.gzipJsBytes);
});

test("fails when only the decoded JavaScript cap is exceeded", () => {
  const directory = temporaryDirectory();
  // Highly repetitive data: over 640 KiB decoded, far under the gzip cap.
  const data = Buffer.from("therapeutics-gate-fixture\n".repeat((700 * 1024) / 27));
  assert.ok(data.length > 640 * 1024);
  assert.ok(gzipSync(data, { level: 6 }).length < 224 * 1024);
  writeFixture(
    directory,
    { [ENTRY_KEY]: { file: "entry.js", imports: [], dynamicImports: [] } },
    { "entry.js": data },
    [],
  );

  const { problems } = measureBundle(directory);

  assert.ok(
    problems.some((problem) => problem.startsWith("decoded JavaScript is ")),
    problems.join("\n"),
  );
  assert.ok(!problems.some((problem) => problem.includes("gzip JavaScript")), problems.join("\n"));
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
    [],
  );

  const { problems } = measureBundle(directory);

  assert.ok(
    problems.some((problem) => problem.startsWith("gzip JavaScript is ")),
    problems.join("\n"),
  );
  assert.ok(!problems.some((problem) => problem.startsWith("decoded JavaScript is ")));
});

test("fails when the CSS cap is exceeded", () => {
  const directory = temporaryDirectory();
  writeFixture(
    directory,
    {
      [ENTRY_KEY]: { file: "entry.js", imports: [], dynamicImports: [], css: ["assets/a.css"] },
    },
    {
      "entry.js": Buffer.from("export {};\n"),
      "assets/a.css": Buffer.from("a{color:red}".repeat(6000)),
    },
    [],
  );

  const { problems } = measureBundle(directory);

  assert.ok(
    problems.some((problem) => problem.startsWith("decoded CSS is ")),
    problems.join("\n"),
  );
});

test("fails when a required registration is missing", () => {
  const directory = temporaryDirectory();
  writeFixture(
    directory,
    { [ENTRY_KEY]: { file: "entry.js", imports: [], dynamicImports: [] } },
    { "entry.js": Buffer.from("export {};\n") },
    [],
  );
  const modules = JSON.parse(readFileSync(join(directory, MODULES_FILE), "utf8"));
  modules.requiredRegistrations = modules.requiredRegistrations.filter(
    (name) => name !== "SVGRenderer",
  );
  writeFileSync(join(directory, MODULES_FILE), JSON.stringify(modules, null, 2) + "\n");

  const { problems } = measureBundle(directory);

  assert.ok(
    problems.includes("required registration is missing from the build output: SVGRenderer"),
    problems.join("\n"),
  );
});
