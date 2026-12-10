export const ENTRY_KEY: string;
export const URL_PREFIX: string;
export const METRICS_FILE: string;
export const MODULES_FILE: string;
export const CAPS: { decodedJsBytes: number; decodedCssBytes: number };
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
export function main(argv?: string[], caps?: typeof CAPS): number;
