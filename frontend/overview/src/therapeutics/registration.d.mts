export const REQUIRED_INSTALLERS: string[];
export const REQUIRED_REGISTRATIONS: string[];
export const REQUIRED_APP_MODULES: string[];
export const APPROVED_CHART_DIRECTORIES: string[];
export const APPROVED_RENDERERS: string[];
export const APPROVED_COMPONENT_INSTALLERS: string[];
export const REQUIRED_MODULES: string[];
export function collectModuleIds(bundle: unknown): string[];
export function moduleProblems(ids: string[]): string[];
export function therapeuticsRegistrationGate(): {
  name: string;
  generateBundle(options: unknown, bundle: unknown): void;
};
