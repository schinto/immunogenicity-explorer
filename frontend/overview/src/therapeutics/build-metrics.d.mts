export const ENTRY_KEY: string;
export const URL_PREFIX: string;
export const METRICS_FILE: string;
export const MODULES_FILE: string;
export const CAPS: {
  decodedJsBytes: number;
  gzipJsBytes: number;
  decodedCssBytes: number;
};
export function inventory(directory: string): {
  entryKey: string;
  entryFile: string;
  entryUrl: string;
  js: Array<{
    key: string;
    file: string;
    url: string;
    kind: string;
    bytes: number;
    lazy: boolean;
  }>;
  css: Array<{
    key: string;
    file: string;
    url: string;
    kind: string;
    bytes: number;
    lazy: boolean;
  }>;
  jsBytes: number;
  cssBytes: number;
};
export function measureBundle(
  directory: string,
  caps?: typeof CAPS,
): { report: Record<string, unknown>; problems: string[] };
export function main(argv?: string[], caps?: typeof CAPS): number;
