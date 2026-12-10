// Behavioral regression tests for the therapeutics build-output gate (spec 005
// revision 2, AC9).
//
// These execute the real `measureBundle()` against fixture manifests, so the
// assertions cover the production measurement itself: the manifest walk,
// distinct-URL deduplication, eager-wins classification, exact per-file
// level-6 gzip lengths, both byte caps and the required-module/registration
// checks, each failing independently. The registration tests call the same
// `moduleProblems()` the Vite plugin uses against the inventory the pinned
// production build actually emitted, and `entry-probe.mjs` imports the real
// emitted entry to prove the five required registrations are active, with a
// negative control for each installer that is present but never registered.
//
// Run with: node --test src/therapeutics/*.test.mjs (inside the pinned Node
// build stage, after `vite build --config vite.therapeutics.config.ts`).

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";
import { gzipSync } from "node:zlib";

import { CAPS, ENTRY_KEY, MODULES_FILE, measureBundle } from "./build-metrics.mjs";
import { probeEmittedEntry } from "./entry-probe.mjs";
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

test("rejects a same-directory unapproved bar installer", () => {
  // ECharts' PictorialBarChart installer lives beside the approved bar
  // installer; matching the chart directory instead of the exact installer
  // path let it through.
  const installer = "echarts/lib/chart/bar/installPictorialBar.js";
  assert.ok(
    existsSync(join(ROOT, "node_modules", "echarts", "lib", "chart", "bar", "installPictorialBar.js")),
    "the pinned ECharts release no longer ships the installer this control exercises",
  );
  const modules = [...builtModules(), installer];

  const problems = moduleProblems(modules);

  assert.ok(
    problems.includes(`unapproved chart installer in the build output: ${installer}`),
    problems.join("\n"),
  );
});

test("the emitted entry registers all five modules on the ordinary page path", async () => {
  const entryPath = join(ROOT, "dist-therapeutics", "entry.js");
  assert.ok(existsSync(entryPath), `missing ${entryPath}; build the entry first`);

  const problems = await probeEmittedEntry(pathToFileURL(entryPath).href);
  assert.deepEqual(problems, []);

  // The probe above exercises the emitted bundle; this pins the exported
  // registration constant to the frozen AC9 list without substituting for it.
  const entry = await import(pathToFileURL(entryPath).href);
  assert.deepEqual([...entry.ECHARTS_REGISTRATIONS], REQUIRED_REGISTRATIONS);
});

// Build one scratch entry per required installer: every installer is imported
// (so it is "present" exactly as the module gate would see it) but one is left
// out of `use()`, mirroring a conditional registration the ordinary page never
// executes. The probe must reject each variant.
const MISSING_REGISTRATION_CONTROLS = [
  {
    name: "BarChart",
    registered: ["ScatterChart", "GridComponent", "TooltipComponent", "SVGRenderer"],
    expected: "BarChart is not active",
  },
  {
    name: "ScatterChart",
    registered: ["BarChart", "GridComponent", "TooltipComponent", "SVGRenderer"],
    expected: "ScatterChart is not active",
  },
  {
    // ScatterChart transitively registers the simple grid, so the grid control
    // also leaves scatter unregistered; the Cartesian axes then disappear.
    name: "GridComponent",
    registered: ["BarChart", "TooltipComponent", "SVGRenderer"],
    expected: "GridComponent is not active",
  },
  {
    name: "TooltipComponent",
    registered: ["BarChart", "ScatterChart", "GridComponent", "SVGRenderer"],
    expected: "TooltipComponent is not active",
  },
  {
    name: "SVGRenderer",
    registered: ["BarChart", "ScatterChart", "GridComponent", "TooltipComponent"],
    expected: "SVGRenderer is not active",
  },
];

test("the runtime probe rejects an installer that is present but not registered", () => {
  // The fixtures import `echarts/*` by bare specifier, so they live inside the
  // package tree; the child process isolates one ECharts registry per variant.
  const directory = mkdtempSync(join(ROOT, ".gate-behavior-"));
  temporaryDirectories.push(directory);
  const runner = join(directory, "probe-runner.mjs");
  writeFileSync(
    runner,
    [
      'import { pathToFileURL } from "node:url";',
      `import { registrationProblems } from ${JSON.stringify(
        pathToFileURL(join(dirname(fileURLToPath(import.meta.url)), "entry-probe.mjs")).href,
      )};`,
      "const { init } = await import(pathToFileURL(process.argv[2]).href);",
      "const problems = registrationProblems({ init });",
      "if (problems.length === 0) {",
      '  console.error("the runtime probe accepted an unregistered installer");',
      "  process.exit(3);",
      "}",
      "process.stdout.write(JSON.stringify(problems));",
      "",
    ].join("\n"),
  );

  for (const control of MISSING_REGISTRATION_CONTROLS) {
    const fixture = join(directory, `missing-${control.name}.mjs`);
    writeFileSync(
      fixture,
      [
        'import { init, use } from "echarts/core";',
        'import { BarChart, ScatterChart } from "echarts/charts";',
        'import { GridComponent, TooltipComponent } from "echarts/components";',
        'import { SVGRenderer } from "echarts/renderers";',
        // Every installer is imported; only some are registered.
        `use([${control.registered.join(", ")}]);`,
        "export { init };",
        "",
      ].join("\n"),
    );

    const output = execFileSync(process.execPath, [runner, fixture], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    const problems = JSON.parse(output);
    assert.ok(
      problems.some((problem) => problem.startsWith(control.expected)),
      `${control.name}: probe reported ${problems.join("; ")}`,
    );
  }
});
