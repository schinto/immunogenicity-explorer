// Build-output module gate for the therapeutics enhancement entry (spec 005,
// AC9). The server-rendered page uses no client chart library: the owner
// approved a 350 KiB decoded JavaScript cap, and the smallest production
// ECharts registration (one chart plus grid and a renderer) already measures
// about 495 KB decoded, before any page code. This gate makes that decision
// explicit: the entry must contain its own two modules and must never pull in
// ECharts or zrender.

export const REQUIRED_MODULES = [
  "src/therapeutics/main.ts",
  "src/therapeutics/enhancement.ts",
];

export const FORBIDDEN_PREFIXES = ["echarts/", "zrender/"];

/** Normalize an emitted module id to its package/source-relative form. */
function normalizeId(id) {
  const posix = String(id).replaceAll("\\", "/");
  const marker = "node_modules/";
  const index = posix.lastIndexOf(marker);
  if (index !== -1) return posix.slice(index + marker.length);
  const source = posix.lastIndexOf("/src/therapeutics/");
  return source === -1 ? posix : posix.slice(source + 1);
}

function satisfies(id, required) {
  return id === required || id.endsWith(`/${required}`);
}

/** Collect the normalized module ids of every emitted chunk. */
export function collectModuleIds(bundle) {
  const ids = new Set();
  for (const output of Object.values(bundle)) {
    if (output.type !== "chunk" || !output.modules) continue;
    for (const id of Object.keys(output.modules)) {
      ids.add(normalizeId(id));
    }
  }
  return [...ids].sort();
}

/** Return the human-readable module problems; empty means approved. */
export function moduleProblems(ids) {
  const problems = [];
  for (const required of REQUIRED_MODULES) {
    if (!ids.some((id) => satisfies(id, required))) {
      problems.push(`required module is missing from the build output: ${required}`);
    }
  }
  for (const id of ids) {
    for (const prefix of FORBIDDEN_PREFIXES) {
      if (id.startsWith(prefix)) {
        problems.push(`forbidden module in the therapeutics build output: ${id}`);
      }
    }
  }
  return problems;
}

/** Vite/Rollup plugin that fails the build on a module violation. */
export function therapeuticsRegistrationGate() {
  return {
    name: "therapeutics-registration-gate",
    generateBundle(_options, bundle) {
      const modules = collectModuleIds(bundle);
      const problems = moduleProblems(modules);
      if (problems.length > 0) {
        throw new Error("therapeutics module gate failed:\n" + problems.join("\n"));
      }
      this.emitFile({
        type: "asset",
        fileName: "therapeutics-modules.json",
        source:
          JSON.stringify(
            {
              requiredModules: REQUIRED_MODULES,
              forbiddenPrefixes: FORBIDDEN_PREFIXES,
              modules,
            },
            null,
            2,
          ) + "\n",
      });
    },
  };
}
