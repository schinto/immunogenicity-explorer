// Shared production inventory for the overview bundle (spec 004 AC15).
//
// The Vite manifest is the single source of truth for emitted files. Starting
// at the dashboard entry, walk both static and dynamic import edges, count
// every distinct emitted URL exactly once, and classify a file reached over
// both edge kinds as eager (eager wins). Lazy dynamic chunks are part of the
// total even when first paint never requests them.

import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { OVERVIEW_ASSET_MOUNT } from "./paths.mjs";

export const ENTRY_KEY = "src/main.ts";
export const URL_PREFIX = OVERVIEW_ASSET_MOUNT;

export function readManifest(directory) {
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

export function classify(file) {
  if (file.endsWith(".js") || file.endsWith(".mjs")) return "js";
  if (file.endsWith(".css")) return "css";
  return "other";
}

export function inventory(directory) {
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
