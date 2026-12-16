// Public production-build registration controls for the therapeutics entry
// (spec 005 revision 2, AC9).
//
// Each control copies the real `src/therapeutics` tree into a scratch project,
// replaces only the registration block of `charts.ts` so one required
// installer is present in the emitted inventory but called behind a condition
// the ordinary browser path does not satisfy, and runs the pinned Vite
// production build with the real registration gate. The result is a genuine
// production entry, not a hand-written fixture.
//
// Two condition forms are supported:
//
//   "document-undefined" -> active when `typeof document === "undefined"` or
//     the unset dataset flag is true. This is the review's exact false pass:
//     the installer runs in Node (where `document` is absent) so the Node
//     probe accepts it, and is inactive on the ordinary page so only the
//     browser evidence can reject it.
//   "document-present" -> active only when a document exists and the unset
//     dataset flag is true, so both the Node probe and the browser reject it.
//
// Both keep every installer import in the emitted chunk, so the module
// inventory still lists all five installers: presence in the inventory is
// never accepted as registration evidence.

import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { build } from "vite";

import { therapeuticsRegistrationGate } from "./registration.mjs";

/** The five controls, one per required installer, in the frozen AC9 order. */
export const MISSING_REGISTRATION_CONTROLS = [
  { name: "bar", registration: "BarChart" },
  { name: "scatter", registration: "ScatterChart" },
  { name: "grid", registration: "GridComponent" },
  { name: "tooltip", registration: "TooltipComponent" },
  { name: "svg", registration: "SVGRenderer" },
];

const BEGIN = "// registration-controls: begin";
const END = "// registration-controls: end";

const CONDITION_SOURCE = {
  "document-undefined": (registration) =>
    `typeof document === "undefined" || document.documentElement.dataset.render${registration} === "true"`,
  "document-present": (registration) =>
    `typeof document !== "undefined" && document.documentElement.dataset.render${registration} === "true"`,
};

function controlRegistrationSource(registration, condition) {
  const others = MISSING_REGISTRATION_CONTROLS.map((entry) => entry.registration).filter(
    (name) => name !== registration,
  );
  const watchedOthers = others
    .map((name) => `watchedInstaller("${name}", ${name})`)
    .join(", ");
  return [
    "// The generated production registration control.",
    `const controlActive = ${CONDITION_SOURCE[condition](registration)};`,
    `use([${watchedOthers}] as never);`,
    `if (controlActive) use([watchedInstaller("${registration}", ${registration})] as never);`,
  ].join("\n");
}

/** Replace the registration block of a copied `charts.ts` copy. */
export function patchCharts(source, registration, condition) {
  const begin = source.indexOf(BEGIN);
  const end = source.indexOf(END);
  if (begin === -1 || end === -1 || end < begin) {
    throw new Error("charts.ts registration-control markers are missing");
  }
  return (
    source.slice(0, begin + BEGIN.length) +
    "\n" +
    controlRegistrationSource(registration, condition) +
    "\n" +
    source.slice(end)
  );
}

/**
 * Build one production control in `workDir` and return its `dist` directory.
 *
 * `workDir` must live under the overview package so the pinned `node_modules`
 * resolve, and `sourceDir` is the checkout's `src/therapeutics` directory.
 * The same Vite options as `vite.therapeutics.config.ts` apply.
 */
export async function buildMissingRegistrationControl({
  workDir,
  sourceDir,
  registration,
  condition,
}) {
  rmSync(workDir, { recursive: true, force: true });
  mkdirSync(workDir, { recursive: true });
  cpSync(sourceDir, join(workDir, "src", "therapeutics"), { recursive: true });

  const chartsPath = join(workDir, "src", "therapeutics", "charts.ts");
  writeFileSync(
    chartsPath,
    patchCharts(readFileSync(chartsPath, "utf8"), registration, condition),
  );

  await build({
    configFile: false,
    root: workDir,
    base: "/assets/therapeutics/",
    logLevel: "silent",
    plugins: [therapeuticsRegistrationGate()],
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    build: {
      manifest: "manifest.json",
      outDir: "dist",
      emptyOutDir: true,
      sourcemap: false,
      lib: {
        entry: "src/therapeutics/main.ts",
        formats: ["es"],
        fileName: () => "entry.js",
      },
      rolldownOptions: {
        output: {
          minify: true,
          chunkFileNames: "chunks/[name].js",
          assetFileNames: "assets/[name][extname]",
        },
      },
    },
  });

  return join(workDir, "dist");
}
