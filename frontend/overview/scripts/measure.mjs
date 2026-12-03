// Measure the production overview bundle (spec 004 revision 3, AC15).
//
// 1. Resolve the entry and every reachable chunk from the Vite manifest with
//    eager-wins classification: a chunk reachable over any static import edge
//    from the entry is eager even when another path reaches it lazily. Every
//    emitted URL is counted once, including lazy dynamic chunks.
// 2. Attribute decoded JavaScript bytes to the module/package that generated
//    them using a sourcemap build. The attribution method is the generated
//    byte range of each sourcemap segment; bytes with no mapping (for example
//    line breaks between segments) are reported separately as unattributed,
//    so attributed plus unattributed reconstructs the emitted total.
// 3. Verify the build-output module inventory against the approved ECharts
//    registration.
// 4. Compare the actual emitted bytes with the unchanged 350 KiB JavaScript
//    cap and the 48 KiB CSS cap. This script exits non-zero when a cap is
//    exceeded or the registration is wrong. It never raises a cap.
//
// Usage: npm run measure   (builds `dist` and a sourcemap `dist-measure`).

import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { registrationProblems } from "./registration.mjs";

const LIMIT_BYTES = 350 * 1024;
const CSS_LIMIT_BYTES = 48 * 1024;
const ENTRY_KEY = "src/main.ts";
const URL_PREFIX = "/assets/overview";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const viteBin = join(root, "node_modules", "vite", "bin", "vite.js");

function build(outDir, sourcemap) {
  const args = [viteBin, "build", "--outDir", outDir];
  if (sourcemap) args.push("--sourcemap");
  execFileSync(process.execPath, args, { cwd: root, stdio: "inherit" });
}

function readManifest(directory) {
  return JSON.parse(readFileSync(join(directory, "manifest.json"), "utf8"));
}

function closure(manifest, edges) {
  const seen = new Set();
  const stack = [ENTRY_KEY];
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

function classify(file) {
  if (file.endsWith(".js") || file.endsWith(".mjs")) return "js";
  if (file.endsWith(".css")) return "css";
  return "other";
}

function inventory(directory) {
  const manifest = readManifest(directory);
  const entry = manifest[ENTRY_KEY];
  if (!entry) throw new Error(`missing entry ${ENTRY_KEY} in the manifest`);

  // Eager closure: static imports only. Full closure: static and dynamic.
  const eager = closure(manifest, (record) => record.imports ?? []);
  const reachable = closure(manifest, (record) => [
    ...(record.imports ?? []),
    ...(record.dynamicImports ?? []),
  ]);

  const byFile = new Map();
  for (const key of [...reachable].sort()) {
    const record = manifest[key];
    const keyLazy = !eager.has(key);
    const add = (file) => {
      if (!file) return;
      const kind = classify(file);
      const existing = byFile.get(file);
      if (existing) {
        // Eager wins when a file is reached over both edge kinds.
        if (!keyLazy) existing.lazy = false;
        return;
      }
      byFile.set(file, {
        key,
        file,
        url: `${URL_PREFIX}/${file}`,
        kind,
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
    items: js,
    css,
    jsBytes: js.reduce((sum, item) => sum + item.bytes, 0),
    cssBytes: css.reduce((sum, item) => sum + item.bytes, 0),
  };
}

const BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
const DIGITS = new Map([...BASE64].map((char, index) => [char, index]));

function decodeVlq(segment) {
  const values = [];
  let result = 0;
  let shift = 0;
  for (const char of segment) {
    const digit = DIGITS.get(char);
    if (digit === undefined) throw new Error(`invalid VLQ character: ${char}`);
    result += (digit & 31) << shift;
    if (digit & 32) {
      shift += 5;
    } else {
      const negative = result & 1;
      result >>= 1;
      values.push(negative ? -result : result);
      result = 0;
      shift = 0;
    }
  }
  return values;
}

function packageOf(source) {
  const nodeModules = source.lastIndexOf("node_modules/");
  if (nodeModules !== -1) {
    const rest = source.slice(nodeModules + "node_modules/".length).split("/");
    if (rest[0].startsWith("@")) return `node_modules/${rest[0]}/${rest[1]}`;
    return `node_modules/${rest[0]}`;
  }
  if (source.startsWith("src/") || source.includes("\u0000")) return "app-src";
  return `other:${source}`;
}

function attribute(directory, item) {
  const mapPath = join(directory, `${item.file}.map`);
  if (!existsSync(mapPath)) {
    throw new Error(`missing sourcemap for attribution: ${mapPath}`);
  }
  const map = JSON.parse(readFileSync(mapPath, "utf8"));
  const sources = map.sources;
  const lines = readFileSync(join(directory, item.file), "utf8").split("\n");
  const mappings = map.mappings.split(";");

  const byPackage = new Map();
  const bySource = new Map();
  let attributed = 0;
  let sourceIndex = 0;

  for (let lineNumber = 0; lineNumber < lines.length; lineNumber += 1) {
    const text = lines[lineNumber];
    const raw = mappings[lineNumber] ?? "";
    const segments = [];
    let column = 0;
    for (const segment of raw.split(",")) {
      if (!segment) continue;
      const values = decodeVlq(segment);
      column += values[0];
      if (values.length >= 4) {
        sourceIndex += values[1];
        segments.push([column, sourceIndex]);
      }
    }
    segments.sort((a, b) => a[0] - b[0]);
    let previous = 0;
    for (let index = 0; index < segments.length; index += 1) {
      const [start, source] = segments[index];
      const end = index + 1 < segments.length ? segments[index + 1][0] : text.length;
      const from = Math.max(start, previous);
      const bytes = Buffer.byteLength(text.slice(from, Math.max(end, from)), "utf8");
      const name = sources[source];
      bySource.set(name, (bySource.get(name) ?? 0) + bytes);
      byPackage.set(packageOf(name), (byPackage.get(packageOf(name)) ?? 0) + bytes);
      attributed += bytes;
      previous = Math.max(previous, end);
    }
  }

  const total = item.bytes;
  return {
    file: item.file,
    totalBytes: total,
    attributedBytes: attributed,
    unattributedBytes: total - attributed,
    byPackage: Object.fromEntries([...byPackage].sort((a, b) => b[1] - a[1])),
    bySource: Object.fromEntries([...bySource].sort((a, b) => b[1] - a[1])),
  };
}

function moduleInventory(directory, jsItems) {
  const ids = new Set();
  for (const item of jsItems) {
    const mapPath = join(directory, `${item.file}.map`);
    if (!existsSync(mapPath)) continue;
    const map = JSON.parse(readFileSync(mapPath, "utf8"));
    for (const source of map.sources) {
      const marker = source.lastIndexOf("node_modules/");
      if (marker !== -1) ids.add(source.slice(marker + "node_modules/".length));
    }
  }
  const sorted = [...ids].sort();
  return {
    echartsCharts: sorted.filter((id) => /^echarts\/lib\/chart\/[^/]+\/install[^/]*\.js$/.test(id)),
    echartsComponents: sorted.filter((id) =>
      /^echarts\/lib\/component\/[^/]+\/install[^/]*\.js$/.test(id),
    ),
    renderers: sorted.filter((id) => /^echarts\/lib\/renderer\/install[^/]*\.js$/.test(id)),
    problems: registrationProblems(sorted),
  };
}

function main() {
  if (!existsSync(join(root, "dist", "manifest.json"))) {
    build("dist", false);
  }
  const shipped = inventory(join(root, "dist"));

  build("dist-measure", true);
  const measured = inventory(join(root, "dist-measure"));

  const attribution = measured.items.map((item) => attribute(join(root, "dist-measure"), item));
  const packages = {};
  let unattributed = 0;
  let attributedTotal = 0;
  for (const entry of attribution) {
    attributedTotal += entry.attributedBytes;
    unattributed += entry.unattributedBytes;
    for (const [name, bytes] of Object.entries(entry.byPackage)) {
      packages[name] = (packages[name] ?? 0) + bytes;
    }
  }
  const byPackage = Object.fromEntries(
    Object.entries(packages).sort((a, b) => b[1] - a[1]),
  );
  const modules = moduleInventory(join(root, "dist-measure"), measured.items);

  const report = {
    entry: shipped.entryFile,
    entryUrl: shipped.entryUrl,
    limitBytes: LIMIT_BYTES,
    cssLimitBytes: CSS_LIMIT_BYTES,
    decodedJsBytes: shipped.jsBytes,
    overBudgetBytes: Math.max(0, shipped.jsBytes - LIMIT_BYTES),
    decodedCssBytes: shipped.cssBytes,
    chunks: shipped.items.map(({ key, file, url, bytes, lazy }) => ({ key, file, url, bytes, lazy })),
    css: shipped.css.map(({ file, url, bytes }) => ({ file, url, bytes })),
    attribution: {
      method:
        "sourcemap generated-column segments; each segment's emitted byte range is " +
        "charged to its source, aggregated by package; unmapped bytes are unattributed",
      measuredFileBytes: measured.jsBytes,
      byPackage,
      unattributedBytes: unattributed,
      attributedBytes: attributedTotal,
      attributedPlusUnattributed: attributedTotal + unattributed,
    },
    modules,
  };
  console.log(JSON.stringify(report, null, 2));

  const problems = [];
  if (shipped.jsBytes > LIMIT_BYTES) {
    problems.push(`decoded JavaScript is ${shipped.jsBytes} bytes, cap is ${LIMIT_BYTES}`);
  }
  if (shipped.cssBytes > CSS_LIMIT_BYTES) {
    problems.push(`decoded CSS is ${shipped.cssBytes} bytes, cap is ${CSS_LIMIT_BYTES}`);
  }
  problems.push(...modules.problems);
  if (problems.length > 0) {
    console.error(problems.join("\n"));
    process.exit(1);
  }
}

main();
