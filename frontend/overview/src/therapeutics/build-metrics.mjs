// Build-time early installed-budget gate for the therapeutics enhancement
// entry (spec 005 revision 2, AC9). After
// `vite build --config vite.therapeutics.config.ts`, this walks the emitted
// manifest exactly like the Python installed-image inventory, measures every
// distinct reachable JavaScript and CSS file, and fails the build when a cap is
// exceeded or a required ECharts registration is missing.
//
// Caps (spec 005 revision 2, Frontend permission and Owner-approved budgets):
//   - decoded JavaScript reachable from the E detail entry, including eager,
//     shared and lazy chunks, counted once per URL: 640 KiB (655,360 bytes);
//   - the same files compressed separately with this pinned build Node's
//     `node:zlib` `gzipSync` at level 6 with default remaining options:
//     224 KiB (229,376 bytes);
//   - page CSS including the shared shell: 48 KiB (49,152 bytes). The build can
//     only measure the E CSS here; the installed-image check adds
//     `explorer.css`.
//
// `measureBundle()` is exported so the regression suite executes the real
// measurement against fixture builds; each cap fails independently.
//
// Usage: node src/therapeutics/build-metrics.mjs [dist-dir]

import { createHash } from "node:crypto";
import { existsSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";

import { REQUIRED_MODULES, REQUIRED_REGISTRATIONS } from "./registration.mjs";

export const ENTRY_KEY = "src/therapeutics/main.ts";
export const URL_PREFIX = "/assets/therapeutics";
export const METRICS_FILE = "therapeutics-metrics.json";
export const MODULES_FILE = "therapeutics-modules.json";

export const CAPS = Object.freeze({
  decodedJsBytes: 640 * 1024,
  gzipJsBytes: 224 * 1024,
  decodedCssBytes: 48 * 1024,
});

function classify(file) {
  if (file.endsWith(".js") || file.endsWith(".mjs")) return "js";
  if (file.endsWith(".css")) return "css";
  return "other";
}

function closure(manifest, start, edges) {
  const seen = new Set();
  const stack = [start];
  while (stack.length > 0) {
    const key = stack.pop();
    if (seen.has(key)) continue;
    const record = manifest[key];
    if (!record) throw new Error(`dangling manifest reference: ${key}`);
    seen.add(key);
    for (const next of edges(record)) stack.push(next);
  }
  return seen;
}

/** Resolve the distinct JS and CSS files reachable from the E entry. */
export function inventory(directory) {
  const manifest = JSON.parse(readFileSync(join(directory, "manifest.json"), "utf8"));
  const entry = manifest[ENTRY_KEY];
  if (!entry) throw new Error(`missing entry ${ENTRY_KEY} in the manifest`);

  const eager = closure(manifest, ENTRY_KEY, (record) => record.imports ?? []);
  const reachable = closure(manifest, ENTRY_KEY, (record) => [
    ...(record.imports ?? []),
    ...(record.dynamicImports ?? []),
  ]);

  const byFile = new Map();
  for (const key of [...reachable].sort()) {
    const record = manifest[key];
    const keyLazy = !eager.has(key);
    const add = (file) => {
      if (!file) return;
      const existing = byFile.get(file);
      if (existing) {
        // Eager wins when one file is reached over both edge kinds.
        if (!keyLazy) existing.lazy = false;
        return;
      }
      byFile.set(file, {
        key,
        file,
        url: `${URL_PREFIX}/${file}`,
        kind: classify(file),
        bytes: statSync(join(directory, file)).size,
        lazy: keyLazy,
      });
    };
    add(record.file);
    for (const file of record.css ?? []) add(file);
  }

  const items = [...byFile.values()].sort((a, b) => a.file.localeCompare(b.file));
  const js = items.filter((item) => item.kind === "js");
  const css = items.filter((item) => item.kind === "css");
  return {
    entryKey: ENTRY_KEY,
    entryFile: entry.file,
    entryUrl: `${URL_PREFIX}/${entry.file}`,
    js,
    css,
    jsBytes: js.reduce((sum, item) => sum + item.bytes, 0),
    cssBytes: css.reduce((sum, item) => sum + item.bytes, 0),
  };
}

/**
 * Measure every distinct reachable asset and return the report plus problems.
 * `caps` may be overridden by the regression suite; the production gate always
 * uses the frozen `CAPS`.
 */
export function measureBundle(directory, caps = CAPS) {
  const shipped = inventory(directory);
  const record = existsSync(join(directory, MODULES_FILE))
    ? JSON.parse(readFileSync(join(directory, MODULES_FILE), "utf8"))
    : { requiredModules: [...REQUIRED_MODULES], requiredRegistrations: [], modules: [] };

  const measure = (item, withGzip) => {
    const data = readFileSync(join(directory, item.file));
    const value = {
      key: item.key,
      file: item.file,
      url: item.url,
      lazy: item.lazy,
      bytes: data.length,
      sha256: createHash("sha256").update(data).digest("hex"),
    };
    if (withGzip) value.gzipBytes = gzipSync(data, { level: 6 }).length;
    return value;
  };

  const files = shipped.js.map((item) => measure(item, true));
  const css = shipped.css.map((item) => measure(item, false));
  const report = {
    gate: "spec 005 revision 2 early installed bundle budget",
    node: process.version,
    zlib: process.versions.zlib,
    entry: shipped.entryKey,
    entry_file: shipped.entryFile,
    entry_url: shipped.entryUrl,
    files,
    css,
    decodedJsBytes: files.reduce((sum, item) => sum + item.bytes, 0),
    gzipJsBytes: files.reduce((sum, item) => sum + item.gzipBytes, 0),
    decodedCssBytes: css.reduce((sum, item) => sum + item.bytes, 0),
    caps: {
      decodedJsBytes: caps.decodedJsBytes,
      gzipJsBytes: caps.gzipJsBytes,
      decodedCssBytes: caps.decodedCssBytes,
    },
    headroom: {
      decodedJsBytes: caps.decodedJsBytes - files.reduce((sum, item) => sum + item.bytes, 0),
      gzipJsBytes:
        caps.gzipJsBytes - files.reduce((sum, item) => sum + item.gzipBytes, 0),
      decodedCssBytes: caps.decodedCssBytes - css.reduce((sum, item) => sum + item.bytes, 0),
    },
    modules: record.modules ?? [],
    requiredModules: record.requiredModules ?? [],
    requiredRegistrations: record.requiredRegistrations ?? [],
  };

  const problems = [];
  if (report.decodedJsBytes > caps.decodedJsBytes) {
    problems.push(
      `decoded JavaScript is ${report.decodedJsBytes} bytes, cap is ${caps.decodedJsBytes}`,
    );
  }
  if (report.gzipJsBytes > caps.gzipJsBytes) {
    problems.push(`gzip JavaScript is ${report.gzipJsBytes} bytes, cap is ${caps.gzipJsBytes}`);
  }
  if (report.decodedCssBytes > caps.decodedCssBytes) {
    problems.push(
      `decoded CSS is ${report.decodedCssBytes} bytes, cap is ${caps.decodedCssBytes}`,
    );
  }
  const modules = new Set(report.modules);
  for (const required of report.requiredModules) {
    if (!modules.has(required)) {
      problems.push(`required module is missing from the build output: ${required}`);
    }
  }
  const registrations = new Set(report.requiredRegistrations);
  for (const required of REQUIRED_REGISTRATIONS) {
    if (!registrations.has(required)) {
      problems.push(`required registration is missing from the build output: ${required}`);
    }
  }

  return { report, problems };
}

/** Measure, persist the metrics and return the process exit code. */
export function main(argv = process.argv.slice(2), caps = CAPS) {
  const directory = argv[0] ?? "dist-therapeutics";
  const { report, problems } = measureBundle(directory, caps);
  writeFileSync(join(directory, METRICS_FILE), JSON.stringify(report, null, 2) + "\n");
  console.log(JSON.stringify(report, null, 2));
  if (problems.length > 0) {
    console.error(problems.join("\n"));
    return 1;
  }
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exitCode = main();
}
