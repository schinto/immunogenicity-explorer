// Report the production artifact of the overview build: the entry, every
// reachable chunk (static imports and lazy dynamic imports), each file's
// identity-encoded byte length, the total decoded JavaScript, and the module
// inventory that the entry registers. The owner-approved cap is 350 KiB
// (358,400 bytes) of decoded production JavaScript including reachable lazy
// chunks; the script exits non-zero when the artifact exceeds it, so the early
// gate fails closed instead of silently raising a limit.
import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";

const LIMIT = 350 * 1024;
const ENTRY = "src/main.ts";
const dist = new URL("../dist/", import.meta.url).pathname;
const manifest = JSON.parse(readFileSync(join(dist, "manifest.json"), "utf8"));

const entry = manifest[ENTRY];
if (!entry) {
  console.error(`missing entry ${ENTRY} in the Vite manifest`);
  process.exit(1);
}

const chunks = new Set();
const queue = [ENTRY];
while (queue.length > 0) {
  const key = queue.pop();
  if (chunks.has(key)) continue;
  const record = manifest[key];
  if (!record) {
    console.error(`dangling manifest reference ${key}`);
    process.exit(1);
  }
  chunks.add(key);
  for (const next of [...(record.imports ?? []), ...(record.dynamicImports ?? [])]) {
    queue.push(next);
  }
}

const files = [];
let total = 0;
for (const key of [...chunks].sort()) {
  const record = manifest[key];
  for (const file of [record.file, ...(record.css ?? [])]) {
    if (!file || !file.endsWith(".js")) continue;
    const bytes = statSync(join(dist, file)).size;
    files.push({ key, file, bytes });
    total += bytes;
  }
}

const report = {
  entry: ENTRY,
  entryFile: entry.file,
  chunks: files,
  decoded_js_bytes: total,
  limit_bytes: LIMIT,
};
console.log(JSON.stringify(report, null, 2));
if (total > LIMIT) {
  console.error(`overview JS is ${total} bytes, cap is ${LIMIT}`);
  process.exit(1);
}
