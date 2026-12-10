// Build-time early budget gate for the therapeutics enhancement entry
// (spec 005 AC9). After `vite build --config vite.therapeutics.config.ts`,
// this walks the emitted manifest exactly like the Python installed-image
// inventory, measures every distinct reachable JavaScript and CSS file, and
// fails the build when the owner-approved caps are exceeded or a required
// module is missing.
//
// Caps (spec 005, Frontend permission and Owner-approved budgets):
//   - decoded JavaScript reachable from the E detail entry, including shared
//     and lazy chunks, counted once per URL: 350 KiB;
//   - page CSS including the shared shell: 48 KiB. The build can only measure
//     the E CSS here; the installed-image check adds `explorer.css`.
//
// Usage: node src/therapeutics/build-metrics.mjs [dist-dir]

import { createHash } from "node:crypto";
import { existsSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";

export const ENTRY_KEY = "src/therapeutics/main.ts";
export const URL_PREFIX = "/assets/therapeutics";
export const METRICS_FILE = "therapeutics-metrics.json";
export const MODULES_FILE = "therapeutics-modules.json";

export const CAPS = Object.freeze({
  decodedJsBytes: 350 * 1024,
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

/** Measure, persist the metrics and return the process exit code. */
export function main(argv = process.argv.slice(2), caps = CAPS) {
  const directory = argv[0] ?? "dist-therapeutics";
  const shipped = inventory(directory);
  const record = existsSync(join(directory, MODULES_FILE))
    ? JSON.parse(readFileSync(join(directory, MODULES_FILE), "utf8"))
    : { requiredModules: [], modules: [] };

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
    gate: "spec 005 AC9 early installed bundle budget",
    node: process.version,
    zlib: process.versions.zlib,
    entry: shipped.entryKey,
    entry_file: shipped.entryFile,
    entry_url: shipped.entryUrl,
    files,
    css,
    decodedJsBytes: files.reduce((sum, item) => sum + item.bytes, 0),
    decodedCssBytes: css.reduce((sum, item) => sum + item.bytes, 0),
    caps: {
      decodedJsBytes: caps.decodedJsBytes,
      decodedCssBytes: caps.decodedCssBytes,
    },
    modules: record.modules ?? [],
    requiredModules: record.requiredModules ?? [],
  };

  writeFileSync(join(directory, METRICS_FILE), JSON.stringify(report, null, 2) + "\n");

  const problems = [];
  if (report.decodedJsBytes > caps.decodedJsBytes) {
    problems.push(`decoded JavaScript is ${report.decodedJsBytes} bytes, cap is ${caps.decodedJsBytes}`);
  }
  if (report.decodedCssBytes > caps.decodedCssBytes) {
    problems.push(`decoded CSS is ${report.decodedCssBytes} bytes, cap is ${caps.decodedCssBytes}`);
  }
  for (const required of report.requiredModules) {
    const present = report.modules.some(
      (id) => id === required || String(id).endsWith(`/${required}`),
    );
    if (!present) {
      problems.push(`required module is missing from the build output: ${required}`);
    }
  }
  if (problems.length > 0) {
    console.error(problems.join("\n"));
    return 1;
  }
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exitCode = main();
}
