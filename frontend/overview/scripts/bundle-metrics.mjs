// Build-time early bundle gate for the overview (spec 004 revision 4, AC15).
//
// After `vite build`, this script walks the emitted manifest exactly like the
// Python inventory, then measures every distinct reachable JavaScript URL:
//
//  - decoded bytes are the exact installed file lengths;
//  - gzip bytes compress each file separately with the pinned build Node's
//    `node:zlib` `gzipSync` at explicit level 6 and default remaining options,
//    summing the gzip member lengths including framing;
//  - each file's SHA-256 is recorded so the installed image can prove the
//    metrics describe exactly the bytes it ships.
//
// Node and zlib versions and the build-output module inventory are recorded in
// `bundle-metrics.json` next to the manifest. The script exits non-zero when
// either the 560 KiB decoded cap or the 200 KiB build-gzip cap is exceeded, or
// when a required module registration is missing. It never raises a cap.
//
// `measureBundle()` is exported so the regression suite can execute the real
// measurement against fixture builds instead of inspecting source text.
//
// Usage: node scripts/bundle-metrics.mjs [dist-dir]

import { createHash } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";

import { inventory } from "./inventory.mjs";
import { REQUIRED_INSTALLERS } from "./registration.mjs";

export const DEFAULT_CAPS = Object.freeze({
  decodedJsBytes: 560 * 1024,
  gzipJsBytes: 200 * 1024,
  decodedCssBytes: 48 * 1024,
});

const MODULES_FILE = "overview-modules.json";
export const METRICS_FILE = "bundle-metrics.json";

/**
 * Measure every distinct reachable JavaScript URL in an emitted Vite build.
 *
 * @param {string} directory build output directory
 * @param {{decodedJsBytes: number, gzipJsBytes: number, decodedCssBytes: number}} caps
 * @returns {{report: object, problems: string[]}}
 */
export function measureBundle(directory, caps = DEFAULT_CAPS) {
  const shipped = inventory(directory);

  let modules = [];
  let requiredModules = [...REQUIRED_INSTALLERS];
  const modulesPath = join(directory, MODULES_FILE);
  if (existsSync(modulesPath)) {
    const record = JSON.parse(readFileSync(modulesPath, "utf8"));
    modules = record.modules ?? [];
    requiredModules = record.requiredModules ?? requiredModules;
  }

  const files = shipped.items.map((item) => {
    const data = readFileSync(join(directory, item.file));
    return {
      key: item.key,
      file: item.file,
      url: item.url,
      lazy: item.lazy,
      bytes: data.length,
      gzipBytes: gzipSync(data, { level: 6 }).length,
      sha256: createHash("sha256").update(data).digest("hex"),
    };
  });

  const css = shipped.css.map((item) => {
    const data = readFileSync(join(directory, item.file));
    return {
      key: item.key,
      file: item.file,
      url: item.url,
      lazy: item.lazy,
      bytes: data.length,
      sha256: createHash("sha256").update(data).digest("hex"),
    };
  });

  const report = {
    gate: "spec 004 revision 4 early production bundle gate",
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
    modules,
    requiredModules,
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
  for (const installer of requiredModules) {
    if (!modules.includes(installer)) {
      problems.push(`required module is missing from the build output: ${installer}`);
    }
  }

  return { report, problems };
}

/** Measure, persist `bundle-metrics.json` and return the process exit code. */
export function main(argv = process.argv.slice(2), caps = DEFAULT_CAPS) {
  const directory = argv[0] ?? "dist";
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
