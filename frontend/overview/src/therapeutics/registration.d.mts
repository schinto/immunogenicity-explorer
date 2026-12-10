export const REQUIRED_MODULES: string[];
export const FORBIDDEN_PREFIXES: string[];
export function collectModuleIds(bundle: unknown): string[];
export function moduleProblems(ids: string[]): string[];
export function therapeuticsRegistrationGate(): {
  name: string;
  generateBundle(options: unknown, bundle: unknown): void;
};
