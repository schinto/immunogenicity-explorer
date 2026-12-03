export declare const REQUIRED_INSTALLERS: string[];
export declare const APPROVED_CHART_DIRECTORIES: string[];
export declare const APPROVED_RENDERERS: string[];
export declare const APPROVED_COMPONENT_INSTALLERS: string[];
export declare function collectModuleIds(
  bundle: Record<string, unknown>,
): string[];
export declare function registrationProblems(ids: string[]): string[];
export declare function registrationGate(): {
  name: string;
  generateBundle(options: unknown, bundle: Record<string, unknown>): void;
};
