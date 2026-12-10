// Generate the six public browser registration fixtures for spec 005
// revision 2, AC9.
//
// Run with the pinned Node build toolchain inside `frontend/overview`:
//
//   node src/therapeutics/build-registration-controls.mjs
//
// Five negative controls, one per required installer, are real pinned Vite
// production builds in which the installer stays in the emitted inventory but
// its registration call runs only when `typeof document === "undefined"` or a
// dataset flag the ordinary page never sets is true. This is the review's
// exact false pass: the installer runs in Node, where there is no document, so
// only the ordinary-page browser evidence can reject it. The positive control
// is a build of the unmodified entry.
//
// The emitted entry bytes are stored gzip-compressed under `tests/fixtures/`;
// that compression is fixture transport only. `control.json` records the
// pinned Node, Vite and zlib versions, the decoded byte length and SHA-256 so
// the browser suite can prove the served bytes. Fault variants never enter
// `src/ida/static/`.

import { createHash } from "node:crypto";
import {
  mkdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";

import {
  MISSING_REGISTRATION_CONTROLS,
  buildMissingRegistrationControl,
} from "./registration-controls.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "..", "..");
const FIXTURES = resolve(ROOT, "..", "..", "tests", "fixtures", "therapeutics-registration");

function pinnedViteVersion() {
  return JSON.parse(readFileSync(join(ROOT, "node_modules", "vite", "package.json"), "utf8"))
    .version;
}

function recordFixture(name, { entry, modules, control }) {
  const directory = join(FIXTURES, name);
  mkdirSync(directory, { recursive: true });
  writeFileSync(join(directory, "entry.js.gz"), gzipSync(entry, { level: 9 }));
  writeFileSync(join(directory, "modules.json"), JSON.stringify(modules, null, 2) + "\n");
  writeFileSync(
    join(directory, "control.json"),
    JSON.stringify(
      {
        ...control,
        entry: "entry.js",
        entryBytes: entry.byteLength,
        entrySha256: createHash("sha256").update(entry).digest("hex"),
        fixture: "entry.js.gz",
        node: process.version,
        vite: pinnedViteVersion(),
        zlib: process.versions.zlib,
      },
      null,
      2,
    ) + "\n",
  );
  return directory;
}

rmSync(FIXTURES, { recursive: true, force: true });
mkdirSync(FIXTURES, { recursive: true });

// Positive evidence uses the served checkout entry itself, so only the five
// negative controls are fixtures.

for (const control of MISSING_REGISTRATION_CONTROLS) {
  const workDir = join(ROOT, `.registration-control-${control.name}`);
  try {
    const dist = await buildMissingRegistrationControl({
      workDir,
      sourceDir: join(ROOT, "src", "therapeutics"),
      registration: control.registration,
      condition: "document-undefined",
    });
    const entry = readFileSync(join(dist, "entry.js"));
    const modules = JSON.parse(
      readFileSync(join(dist, "therapeutics-modules.json"), "utf8"),
    );
    for (const installer of modules.requiredModules) {
      if (!modules.modules.includes(installer)) {
        throw new Error(`${control.name}: emitted inventory dropped ${installer}`);
      }
    }

    // In Node the installer runs (document is absent), so the Node-level probe
    // cannot reject this class. Recorded here as the reproduced false pass.
    const entryModule = await import(pathToFileURL(join(dist, "entry.js")).href);
    const evidence = entryModule.echartsRegistrationEvidence();
    if (!Object.values(evidence.installers).every(Boolean)) {
      throw new Error(
        `${control.name}: the review's condition form no longer reproduces the Node false pass`,
      );
    }

    recordFixture(control.name, {
      entry,
      modules,
      control: {
        registration: control.registration,
        condition: "document-undefined",
        nodeFalsePass: true,
      },
    });
  } finally {
    rmSync(workDir, { recursive: true, force: true });
  }
}

process.stdout.write(`fixtures written to ${FIXTURES}\n`);
