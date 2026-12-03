// Behavioral tests for the build-output registration gate (spec 004 AC15).
//
// The gate runs on the modules Vite actually emitted. These tests call the same
// `registrationProblems()` the plugin uses: the pinned build output must be
// accepted, and an extra component, chart, renderer or all-in-one import and a
// missing required installer must each be rejected.
//
// Run after `npm run build`, so `dist/overview-modules.json` exists.

import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

import {
  APPROVED_COMPONENT_INSTALLERS,
  REQUIRED_INSTALLERS,
  registrationProblems,
} from "./registration.mjs";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const MODULES_FILE = join(ROOT, "dist", "overview-modules.json");

function builtModules() {
  assert.ok(
    existsSync(MODULES_FILE),
    `missing ${MODULES_FILE}; the registration tests require a prior npm run build`,
  );
  return JSON.parse(readFileSync(MODULES_FILE, "utf8")).modules;
}

test("accepts the inventory the pinned production build actually emits", () => {
  const modules = builtModules();

  assert.deepEqual(registrationProblems(modules), []);
  for (const installer of REQUIRED_INSTALLERS) {
    assert.ok(modules.includes(installer), `${installer} is missing from the built inventory`);
  }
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

test("rejects an unapproved component installer", () => {
  const modules = [...builtModules(), "echarts/lib/component/dataset/install.js"];

  assert.deepEqual(registrationProblems(modules), [
    "unapproved component installer in the build output: echarts/lib/component/dataset/install.js",
  ]);
});

test("rejects a missing required installer", () => {
  const modules = builtModules().filter((id) => !id.includes("chart/scatter/install.js"));

  const problems = registrationProblems(modules);
  assert.ok(
    problems.some(
      (problem) =>
        problem ===
        "required module is missing from the build output: echarts/lib/chart/scatter/install.js",
    ),
    problems.join("\n"),
  );
});

test("rejects an unapproved chart installer", () => {
  const modules = [...builtModules(), "echarts/lib/chart/line/install.js"];

  assert.ok(
    registrationProblems(modules).includes(
      "unapproved chart installer in the build output: echarts/lib/chart/line/install.js",
    ),
  );
});

test("rejects an unapproved renderer installer", () => {
  const modules = [...builtModules(), "echarts/lib/renderer/installCanvasRenderer.js"];

  assert.ok(
    registrationProblems(modules).includes(
      "unapproved renderer installer in the build output: echarts/lib/renderer/installCanvasRenderer.js",
    ),
  );
});

test("rejects the all-in-one ECharts bundle", () => {
  const modules = [...builtModules(), "echarts/index.js"];

  assert.ok(
    registrationProblems(modules).includes("all-in-one ECharts bundle imported: echarts/index.js"),
  );
});
