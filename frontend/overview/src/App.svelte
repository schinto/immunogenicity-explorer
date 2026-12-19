<script lang="ts">
  import { afterUpdate, onMount, tick } from "svelte";

  import { init } from "./charts";

  type Share = { available: number; eligible: number; percent: number | null };
  type Ref = number;
  type Group = {
    value: string;
    label: string;
    cohorts: number;
    observations: Ref[];
  };
  type Facet = { key: string; groups: Group[]; spelling_variants: string[][] };
  type Bin = {
    key: string;
    cohorts: number;
    small_cohorts: number;
    observations: Ref[];
  };
  type Contrast = {
    trial_id: string;
    inn: string;
    ada_target: string;
    sc: Ref[];
    iv: Ref[];
    sc_median_pct: number;
    iv_median_pct: number;
    difference_pp: number;
    all_small: boolean;
  };
  type GapState = { key: string; cohorts: number };
  type GapField = { key: string; share: Share; states: GapState[] };
  type Chip = { param: string; value: string; label: string };
  type Summary = {
    view_version: number;
    dataset_version: string;
    observation_version: number;
    observations_url: string;
    query: Record<string, string>;
    state: "ready" | "empty";
    vocabulary: Record<string, string[]>;
    plot_points: { ref: Ref[]; rate_pct: number[]; small: boolean[] };
    panels: {
      c1: {
        trials: number;
        inns: number;
        cohorts: number;
        patients_analyzed: number;
        assay_description: Share;
        nab_data: Share;
      };
      c2: { scale: string; zero_positive: number; bins: Bin[] };
      c3: { facets: Facet[] };
      c4: {
        across_studies: { sc: Ref[]; iv: Ref[] };
        contrasts: Contrast[];
        matched_trials: number;
        matched_inns: number;
        excluded_conflicting_arms: number;
      };
      c5: { years: { year: string; cohorts: number; median_pct: number | null; observations: Ref[] }[] };
      c6: { completeness: GapField[]; source_rows: Record<string, number> };
      c7: { exploratory: boolean; chips: Chip[]; reset_url: string; baseline: null | { cohorts: number; observations: Ref[] } };
    };
  };
  // Exact integer provenance uses a `Symbol` key, so an object that arrives
  // over the wire can never impersonate an integer token produced by the
  // decoder below.
  const EXACT_INTEGER = Symbol("ida-exact-integer");
  type ExactIntegerToken = { [EXACT_INTEGER]: string };
  type Observation = {
    source_index: number;
    // Exact decimal text of the count tokens. JSON integers outside the JS
    // safe range are kept as their literal digits so x/n never round.
    x_text: string;
    n_text: string;
    trial_id: string | null;
    arm_id: string | null;
    ada_target: string | null;
    inn: string | null;
    source_type: string | null;
    source_identifier: string | null;
    source_href: string | null;
    exposure: string | null;
    rate_pct: number;
    wilson_lo_pct: number;
    wilson_hi_pct: number;
    source_rate_pct: number | null;
    discrepancy_pp: number | null;
    small: boolean;
  };
  type ObservationPayload = {
    observation_version: number;
    dataset_version: string;
    rows: number;
    dictionaries: Record<string, string[]>;
    columns: Record<string, (number | boolean | null | ExactIntegerToken)[]>;
  };

  const PARAM_ORDER = [
    "indication",
    "route",
    "modality",
    "species",
    "randomized",
    "year",
    "ada_bin",
    "baseline",
    "has_assay",
    "hide_small",
    "scale",
  ] as const;
  const DEFAULTS: Record<string, string> = {
    baseline: "0",
    has_assay: "",
    hide_small: "0",
    scale: "linear",
  };
  const FACETS = ["indication", "route", "modality", "species", "randomized", "year"] as const;
  const CONTEXT = ["indication", "route", "modality", "species"] as const;
  const ADA_BINS = [
    "zero",
    "0-10",
    "10-20",
    "20-30",
    "30-40",
    "40-50",
    "50-60",
    "60-70",
    "70-80",
    "80-90",
    "90-100",
  ];
  const PARAM_LABELS: Record<string, string> = {
    indication: "Indication",
    route: "Route",
    modality: "Protein modality",
    species: "Species",
    randomized: "Randomized",
    year: "Trial start year",
    ada_bin: "ADA frequency class",
    baseline: "Baseline",
    has_assay: "Assay description",
    hide_small: "Small cohorts",
  };
  const CONTEXT_LABELS: Record<string, string> = {
    indication: "Indication",
    route: "Route",
    modality: "Protein modality",
    species: "Species",
  };
  const GAP_LABELS: Record<string, string> = {
    assay_description: "Assay description",
    assay_sensitivity: "Assay sensitivity",
    nab: "NAb data",
    titers: "ADA titers",
    pk_impact: "PK impact",
    efficacy_impact: "Efficacy impact",
    hypersensitivity: "Hypersensitivity",
  };
  const STATE_LABELS: Record<string, string> = {
    reported: "Reported",
    zero_positive: "Zero positive",
    not_tested: "Not tested",
    not_reported: "Not reported",
    documented: "Documented",
    investigated_without_effect: "Investigated without effect",
    inconclusive: "Inconclusive",
  };
  const DIAGNOSTIC_KEYS = [
    "missing_ada_n",
    "excluded_exposure",
    "null_cohort_key",
    "discrepancy_over_0_5_through_2_pp",
    "discrepancy_over_2_pp",
  ] as const;
  const SOURCE_ROWS: Record<string, string> = {
    missing_ada_n: "Source rows without an ADA denominator",
    excluded_exposure: "Source rows with excluded exposure status",
    null_cohort_key: "Source rows without a cohort key",
    discrepancy_over_0_5_through_2_pp: "Discrepancies over 0.5 through 2 pp",
    discrepancy_over_2_pp: "Discrepancies over 2 pp",
  };
  const WHY: Record<string, string> = {
    c1: "These tiles summarize the selected exposed observations, not a census of therapeutics or unique patients. The assay and NAb tiles show how often those fields were reported.",
    c2: "The distribution uses one selected observation per exposed cohort; ADA frequency is measured at a timepoint, not incidence. Each cohort's x/n and 95% Wilson interval convey the precision of that observation, including when no positives were observed.",
    c3: "The facets describe how the reported observations are distributed across their recorded categories. Assay and study-context differences prevent like-for-like comparisons across products.",
    c4: "The two sides distinguish a descriptive across-study distribution from a contrast between matched arms in the same trial. Even within a trial the arms can differ in dose and schedule; the comparison does not imply causation.",
    c5: "Calendar-year differences can reflect changes in assay methods and should not be read as clinical trends. In the golimumab re-test example, reported positivity was 4.1% with one assay and 31.7% with the newer drug-tolerant assay; it is a measurement example, not a clinical inference.",
    c6: "A field that was not reported, an explicitly untested observation, and a tested observation with zero positives are different states. Reporting gaps constrain what can be compared or interpreted, including assessments of exposure or efficacy.",
    c7: "Filters narrow the descriptive view without changing the selected observation for a cohort. The filtered view is exploratory; multiple comparisons are not adjusted.",
  };
  const WHY_REFS: Record<string, number[]> = {
    c1: [1],
    c2: [1, 2, 8],
    c3: [1, 3, 4],
    c4: [1, 3, 4, 5],
    c5: [6, 7],
    c6: [1, 9],
    c7: [1, 2],
  };
  const API_KIND = "application/json";

  let summary: Summary | null = null;
  let phase: "loading" | "unavailable" | "invalid" | "updated" | "ready" | "empty" = "loading";
  let invalidFields: string[] = [];
  let observations: Map<number, Observation> | null = null;
  let detailsPhase: "idle" | "loading" | "ready" | "unavailable" | "updated" = "idle";
  let detailsError = "";
  let pinnedVersion: string | null = null;
  let observationsUrl = "";
  let observationVersion = 1;
  // The observation snapshot is query-independent and belongs to exactly one
  // dataset version. `detailVersion` records which version it was decoded for;
  // `detailRequestVersion`/`detailPending` describe the one in-flight request so
  // a second accepted summary shares it instead of aborting it.
  let detailVersion: string | null = null;
  let detailRequestVersion: string | null = null;
  let detailPending = false;
  let detailTerminal: "unavailable" | "updated" | null = null;
  let detailTerminalVersion: string | null = null;
  let detailController: AbortController | null = null;
  let summaryController: AbortController | null = null;
  let summaryGeneration = 0;
  let observationGeneration = 0;
  let retryPending = false;
  let lastRequestedSearch: string | null = null;
  let summaryConflict = false;
  let themeScheme = "light";
  // Spec 005 slice 3: server-owned INN to evidence-URL map embedded in the
  // shell. Reading it adds no request and no wire field to the overview JSON;
  // only canonical same-origin destinations from the shared resolver are kept.
  let therapeuticLinks: Record<string, string> = {};
  function readTherapeuticLinks(): Record<string, string> {
    const node = document.getElementById("therapeutic-link-context");
    if (!node) return {};
    try {
      const parsed = JSON.parse(node.textContent || "{}");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
      const links: Record<string, string> = {};
      for (const [inn, href] of Object.entries(parsed)) {
        if (typeof inn === "string" && typeof href === "string" && href.startsWith("/therapeutics/")) {
          links[inn] = href;
        }
      }
      return links;
    } catch {
      return {};
    }
  }
  onMount(() => {
    therapeuticLinks = readTherapeuticLinks();
  });

  // Chart-data tables are native disclosures that start closed. Their rows are
  // only mounted while open, so a closed disclosure exposes no row actions to
  // the keyboard or the accessibility tree and mounts no observation rows.
  let c2DataOpen = false;
  // C4 has two independently operable disclosures: the across-studies
  // distributions and the within-trial contrasts are different chart sides.
  let c4AcrossOpen = false;
  let c4ContrastOpen = false;
  let c5DataOpen = false;
  let baselineDataOpen = false;
  let baselineEmptyDataOpen = false;
  let c3DataOpen: Record<string, boolean> = {};
  // Per-year C5 disclosures keep their own open state: opening one year never
  // opens a neighbour when its observation details arrive.
  let c5YearOpen: Record<string, boolean> = {};
  // A C2 chart that cannot initialise falls back to a compact list carrying
  // the same exact bin labels and counts as visible evidence.
  let c2FallbackVisible = false;
  let c2ChartFailed = false;
  // Pagination of the exposed observations is local and never fetches.
  const OBSERVATION_PAGE_SIZE = 25;
  let observationPage = 1;

  // Form controls mirror the committed canonical query.
  let form: Record<string, string> = {
    indication: "",
    route: "",
    modality: "",
    species: "",
    randomized: "",
    year: "",
    ada_bin: "",
    baseline: "0",
    has_assay: "",
    hide_small: "0",
    scale: "linear",
  };

  // The seven C1-C7 targets are reachable through real section anchors. They
  // carry no scroll tracking and no `aria-current`: only the destination of an
  // explicit activation, never the scroll position, decides history and focus.
  const SECTIONS = [
    { id: "panel-c1", label: "C1 Scope" },
    { id: "panel-c2", label: "C2 ADA" },
    { id: "panel-c3", label: "C3 Context" },
    { id: "panel-c4", label: "C4 Comparisons" },
    { id: "panel-c5", label: "C5 Year" },
    { id: "panel-c6", label: "C6 Gaps" },
    { id: "panel-c7", label: "C7 Filters" },
  ] as const;
  const ACTIVE_FILTERS_ID = "overview-active-filters";
  // Destination of the latest summary request, consumed when that request is
  // accepted. Only the generation that owns the accepted summary may apply it;
  // a newer request, Retry included, supersedes the previous destination.
  let pendingFocusDestination: string | null = null;
  let intendedDestination: string | null = null;
  // Whether the pending request's focus intent belongs to an explicit user
  // action (Apply, Reset, Retry, row/chart action, section jump). Passive
  // history traversal only restores scroll; it never acquires action focus.
  let focusIntentActive = false;
  // A user-initiated load (Apply, Reset, Retry) owns recovery focus when it
  // fails; a direct load or history traversal does not steal focus.
  let focusOnFailure = false;
  // Identity of the history entry the pending request committed, and whether
  // that request was started by an explicit user action rather than a direct
  // load or passive traversal. Scroll, focus and the Retry destination are
  // resolved from the entry the user is actually on, so an abandoned section
  // jump can never keep focus or redirect a later Retry.
  let entryCounter = 0;
  let requestEntryId = -1;
  let requestExplicit = false;
  // Every history entry records the document lifetime that wrote it. After a
  // reload the counter restarts while older entries keep their ids, so a
  // numeric comparison alone cannot prove that an explicit action happened
  // during the live request. Only an entry written by this document can carry
  // action intent; entries persisted from an earlier lifetime restore scroll
  // only.
  const documentLifetime =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  // The phone filter form starts closed below 768 CSS px and is a plain visible
  // form at and above that boundary.
  let phoneLayout = false;
  let filtersOpen = false;
  // The compact section row is horizontally scrollable at phone width. The
  // decorative cue names the hidden remainder only while links are still
  // offscreen; it is never a second control and never carries aria-current.
  let sectionNav: HTMLElement | null = null;
  let sectionOverflowing = false;
  // The `Changes not applied` hint compares the canonical form with the
  // committed URL query; editing never re-renders accepted chips or results.
  let formDiffers = false;

  const chartNodes = new Map<string, HTMLDivElement>();
  const charts = new Map<string, ReturnType<typeof init>>();
  const clickBound = new Set<string>();
  let chartsDirty = false;
  let themeMedia: MediaQueryList | null = null;
  let c5SegmentLines: { x1: number; y1: number; x2: number; y2: number }[] = [];
  let c5SegmentPairs: string[] = [];
  let c5OverlayWidth = 0;
  let c5OverlayHeight = 0;

  function bindChartClick(key: string, handler: (name: string) => void) {
    const chart = charts.get(key);
    if (!chart || clickBound.has(key)) return;
    clickBound.add(key);
    chart.on("click", (params) => {
      const name = typeof params.name === "string" ? params.name : "";
      if (name) handler(name);
    });
  }

  function chartHost(node: HTMLDivElement) {
    const key = node.id;
    chartNodes.set(key, node);
    chartsDirty = true;
    return {
      destroy() {
        chartNodes.delete(key);
        // The next mount creates a fresh instance; the click binding must be
        // re-established for it rather than staying consumed by the disposed
        // chart.
        clickBound.delete(key);
        const chart = charts.get(key);
        if (chart) {
          chart.dispose();
          charts.delete(key);
        }
      },
    };
  }

  function color(name: string): string {
    const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return value || "#155b92";
  }

  function initialQuery(): string {
    return window.location.search;
  }

  function canonicalSearch(params: Record<string, string>): string {
    const search = new URLSearchParams();
    for (const name of PARAM_ORDER) {
      const value = params[name] ?? "";
      if (!value || value === DEFAULTS[name]) continue;
      search.set(name, value);
    }
    const text = search.toString();
    return text ? `?${text}` : "";
  }

  function queryFromSearch(search: string): Record<string, string> {
    const params = new URLSearchParams(search);
    const result: Record<string, string> = {};
    for (const name of PARAM_ORDER) {
      if (params.has(name)) result[name] = params.get(name) ?? "";
    }
    return result;
  }

  function queryFromUrl(): Record<string, string> {
    return queryFromSearch(window.location.search);
  }

  function committedSearch(): string {
    return canonicalSearch(queryFromUrl());
  }

  function historySearch(): string {
    // Anchor-only movement preserves the exact query the address denotes. A
    // valid query is written in canonical form (one entry per changed query);
    // a rejected query is kept verbatim so a section jump cannot silently
    // repair or drop the query that produced the invalid-filter view.
    return queryIdentity(window.location.search).startsWith("invalid:")
      ? window.location.search
      : committedSearch();
  }

  function queryIdentity(search: string): string {
    // Two spellings of the same accepted query share one identity (key order,
    // encoding and defaults canonicalise away). Anything the typed contract
    // rejects — an unknown or repeated key — is never equivalent to a valid
    // query, so traversal cannot mistake it for a section-only move.
    const params = new URLSearchParams(search);
    for (const key of new Set(params.keys())) {
      if (!(PARAM_ORDER as readonly string[]).includes(key)) return `invalid:${search}`;
      if (params.getAll(key).length > 1) return `invalid:${search}`;
    }
    return canonicalSearch(queryFromSearch(search));
  }

  function isEffectivelyUnfilteredUrl(): boolean {
    // True only for an address that denotes the bare, valid overview query:
    // no unknown or repeated keys and every value is empty or a default.
    const params = new URLSearchParams(window.location.search);
    for (const key of new Set(params.keys())) {
      if (!(PARAM_ORDER as readonly string[]).includes(key)) return false;
      if (params.getAll(key).length > 1) return false;
      const value = params.get(key) ?? "";
      if (value !== "" && value !== DEFAULTS[key]) return false;
    }
    return true;
  }

  function isSectionFragment(fragment: string): boolean {
    return [ACTIVE_FILTERS_ID, ...SECTIONS.map((section) => section.id)].includes(fragment);
  }

  function sectionTarget(fragment: string): HTMLElement | null {
    // Unknown fragments are inert: they resolve to no element and never move
    // focus, scroll or history on their own.
    if (fragment === ACTIVE_FILTERS_ID) return document.getElementById(ACTIVE_FILTERS_ID);
    if (!SECTIONS.some((section) => section.id === fragment)) return null;
    return document.getElementById(`${fragment}-title`);
  }

  function navigateHistory(
    search: string,
    destination: string | null | undefined,
    push: boolean,
  ): number {
    // `undefined` keeps the address fragment (direct load, reload, traversal);
    // `null` deliberately drops it (Reset); a string sets the destination.
    const hash =
      destination === undefined
        ? window.location.hash
        : destination
          ? `#${destination}`
          : "";
    // One changed query and its destination fragment are one history entry.
    const url = `/overview${search}${hash}`;
    entryCounter += 1;
    const state = {
      overview: search,
      destination,
      id: entryCounter,
      explicit: destination !== undefined,
      lifetime: documentLifetime,
    };
    if (push) history.pushState(state, "", url);
    else history.replaceState(state, "", url);
    return entryCounter;
  }

  function readActiveEntry(event?: PopStateEvent): {
    id: number;
    search: string;
    destination: string | null;
    explicit: boolean;
    lifetime: string | null;
  } {
    // The active entry is the single source of truth for what the address
    // denotes after traversal. A pushState entry carries its own destination;
    // the initial document entry falls back to the fragment that loaded it.
    const state = (event?.state ?? history.state) as {
      overview?: unknown;
      destination?: unknown;
      id?: unknown;
      lifetime?: unknown;
    } | null;
    const search = typeof state?.overview === "string" ? state.overview : initialQuery();
    const id = typeof state?.id === "number" ? state.id : 0;
    let destination: string | null;
    if (state && typeof state.destination === "string") destination = state.destination;
    else if (state && state.destination === null) destination = null;
    else destination = currentFragment();
    const lifetime = typeof state?.lifetime === "string" ? state.lifetime : null;
    return { id, search, destination, explicit: Boolean(state?.explicit), lifetime };
  }

  async function focusDestination(fragment: string | null): Promise<void> {
    if (!fragment) return;
    await tick();
    const target = sectionTarget(fragment);
    if (!target) return;
    target.focus({ preventScroll: true });
    // `scroll-margin-top` on the target keeps the focused heading below the
    // sticky section row instead of behind it.
    target.scrollIntoView({ block: "start", behavior: "auto" });
  }

  function currentFragment(): string | null {
    // `location.hash` carries the raw fragment. A malformed percent escape is
    // not a destination: it must resolve to nothing instead of throwing and
    // turning a valid summary into a failure.
    const raw = window.location.hash.slice(1);
    if (!raw) return null;
    let decoded: string;
    try {
      decoded = decodeURIComponent(raw);
    } catch {
      return null;
    }
    return isSectionFragment(decoded) ? decoded : null;
  }

  async function restoreFragmentScroll(): Promise<void> {
    // Direct loads, reloads and history traversal restore a valid target after
    // rendering, without focusing it and without ever pulling an unfragmented
    // address back to C1/C2.
    const fragment = currentFragment();
    if (!fragment) return;
    await tick();
    const target = sectionTarget(fragment);
    if (!target) return;
    target.scrollIntoView({ block: "start", behavior: "auto" });
    // Layout above the target can still settle after the accepted summary
    // paints (for example a disclosure row remount); restore the same
    // unobscured position once the next frame has laid out.
    await new Promise<void>((resolve) => {
      window.requestAnimationFrame(() => resolve());
    });
    if (currentFragment() !== fragment) return;
    target.scrollIntoView({ block: "start", behavior: "auto" });
  }

  function onSectionLink(event: MouseEvent, fragment: string): void {
    // Modified activation (Ctrl/Cmd/Shift/Alt-click or a non-primary button)
    // keeps native link behaviour, including opening a new tab.
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    event.preventDefault();
    if (!isSectionFragment(fragment) || fragment === ACTIVE_FILTERS_ID) return;
    // Section-only movement keeps the committed query, membership, local page
    // and disclosure state, and never starts a request. A rejected query is
    // preserved verbatim so the fragment action cannot rewrite the address.
    navigateHistory(historySearch(), fragment, true);
    // The latest explicit destination is what a Retry must restore, whatever
    // the current phase (pending request, recovery, or accepted summary).
    intendedDestination = fragment;
    if (phase === "loading") {
      // An explicit section jump outranks the pending request's focus target,
      // and a Retry after a failure keeps this destination too. The jump makes
      // the pending request a user-initiated journey: if it fails, recovery
      // must be reachable instead of leaving focus on the nav link.
      pendingFocusDestination = fragment;
      focusIntentActive = true;
      focusOnFailure = true;
    } else if (phase === "ready" || phase === "empty") {
      void focusDestination(fragment);
    } else if (phase === "unavailable") {
      // Recovery views have no panel headings; keep the user on the recovery
      // action so the retry remains reachable and focus is not stranded.
      void focusRecovery("overview-unavailable");
    } else if (phase === "invalid") {
      void focusRecovery("invalid-filters");
    }
  }

  function onFilterToggle(event: Event): void {
    const node = event.currentTarget as HTMLDetailsElement;
    if (!phoneLayout) {
      // At and above the boundary the form is an always-open plain form.
      node.open = true;
      filtersOpen = true;
      return;
    }
    if (!node.open && canonicalSearch(form) !== committedSearch()) {
      // An attempted close while the draft differs from the committed query
      // stays open; the hint and the controls remain together.
      node.open = true;
      filtersOpen = true;
      return;
    }
    filtersOpen = node.open;
  }

  function committedValue(name: string): string {
    return queryFromUrl()[name] ?? "";
  }

  function actionLabel(name: string, value: string): "Clear" | "Filter" {
    return committedValue(name) === value ? "Clear" : "Filter";
  }

  function syncForm(params: Record<string, string>) {
    form = {
      indication: params.indication ?? "",
      route: params.route ?? "",
      modality: params.modality ?? "",
      species: params.species ?? "",
      randomized: params.randomized ?? "",
      year: params.year ?? "",
      ada_bin: params.ada_bin ?? "",
      baseline: params.baseline ?? "0",
      has_assay: params.has_assay ?? "",
      hide_small: params.hide_small ?? "0",
      scale: params.scale ?? "linear",
    };
  }

  function fail(message: string) {
    detailsPhase = "unavailable";
    detailsError = message;
    observations = null;
    detailVersion = null;
    detailTerminal = "unavailable";
    detailTerminalVersion = pinnedVersion;
  }

  function resetDisclosures() {
    // A changed committed query starts every chart, year and baseline
    // disclosure closed again. Fragment-only movement and uncommitted form
    // drafts never call this, so an open disclosure survives them.
    c2DataOpen = false;
    c4AcrossOpen = false;
    c4ContrastOpen = false;
    c5DataOpen = false;
    baselineDataOpen = false;
    baselineEmptyDataOpen = false;
    c3DataOpen = {};
    c5YearOpen = {};
  }

  function resetSummaryState() {
    summary = null;
    // A changed or traversed query starts the local observation pager at the
    // first page. Anchor-only movement and still-uncommitted form edits never
    // call this function, so they retain the current page.
    observationPage = 1;
    resetDisclosures();
  }

  function canonicalHistoryUpdate(
    search: string,
    destination: string | null | undefined,
    push: boolean,
  ) {
    return navigateHistory(search, destination, push);
  }

  function expectedObservationsUrl(datasetVersion: string, candidate: string): boolean {
    return observationsRouteMatches(candidate) && observationParam(candidate) === datasetVersion;
  }

  function observationParam(candidate: string): string | null {
    try {
      const url = new URL(candidate, window.location.origin);
      if (url.origin !== window.location.origin || url.pathname !== "/overview/observations") {
        return null;
      }
      if ([...url.searchParams.keys()].length !== 1) return null;
      return url.searchParams.get("dataset_version");
    } catch {
      return null;
    }
  }

  function observationsRouteMatches(candidate: string): boolean {
    const param = observationParam(candidate);
    return param !== null && param !== "";
  }

  function failSummary(generation: number, recoveryId = "overview-unavailable"): void {
    if (generation !== summaryGeneration) return;
    phase = "unavailable";
    // A user-initiated failure focuses its recovery heading; an explicit
    // section jump meanwhile only changes which heading a *successful* reply
    // would focus, never whether the failure becomes reachable.
    if (focusOnFailure) {
      void focusRecovery(recoveryId);
    }
  }

  async function focusRecovery(id: string): Promise<void> {
    await tick();
    document.getElementById(id)?.focus();
  }

  async function loadSummary(
    search: string,
    push: boolean,
    destination: string | null | undefined = undefined,
    recoverFocus = false,
  ) {
    // A summary dataset-version conflict is latched: only an explicit page
    // reload may leave it. popstate and form actions must not resume fetching.
    if (summaryConflict) return;
    summaryGeneration += 1;
    const generation = summaryGeneration;
    lastRequestedSearch = search;
    // The accepted response owns this destination; a newer request replaces it.
    intendedDestination = destination ?? null;
    pendingFocusDestination = destination ?? null;
    focusIntentActive = recoverFocus;
    focusOnFailure = recoverFocus;
    requestExplicit = recoverFocus;
    summaryController?.abort();
    const controller = new AbortController();
    summaryController = controller;
    resetSummaryState();
    phase = "loading";
    // The requested canonical address is committed before the request so a
    // failure, retry or version conflict keeps the query the user asked for.
    requestEntryId = canonicalHistoryUpdate(search, destination, push);
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(`/overview/data${search}`, {
        headers: { Accept: API_KIND },
        signal: controller.signal,
        cache: "no-store",
      });
      if (generation !== summaryGeneration) return;
      if (response.status === 422) {
        const body = await response.json().catch(() => null);
        if (generation !== summaryGeneration) return;
        // Only the typed invalid-filter contract is a category diagnosis.
        // Any other 422 body is an untyped failure, never a filter verdict.
        if (isInvalidFilters(body)) {
          invalidFields = [...body.fields].sort();
          phase = "invalid";
          if (focusOnFailure) {
            void focusRecovery("invalid-filters");
          }
          return;
        }
        failSummary(generation);
        return;
      }
      if (!response.ok) {
        failSummary(generation);
        return;
      }
      const body = await response.json().catch(() => null);
      if (generation !== summaryGeneration) return;
      if (!isSummary(body)) {
        failSummary(generation);
        return;
      }
      // The canonical query echoed by the response must describe the request
      // that produced it. Comparing the semantic parameters ignores key order,
      // URL encoding and default values that canonicalise away; any other echo
      // would render a filter that contradicts the requested URL.
      if (!queryMatchesRequest(search, body.query)) {
        failSummary(generation);
        return;
      }
      // The summary and its observation route must describe the same dataset
      // version before any version conflict can be classified; a mismatched
      // pair is a contract failure, not a dataset update.
      if (!expectedObservationsUrl(body.dataset_version, body.observations_url)) {
        failSummary(generation);
        return;
      }
      if (pinnedVersion !== null && body.dataset_version !== pinnedVersion) {
        phase = "updated";
        summaryConflict = true;
        summary = null;
        return;
      }
      if (pinnedVersion === null) pinnedVersion = body.dataset_version;
      observationsUrl = body.observations_url;
      observationVersion = body.observation_version;
      summary = body;
      syncForm(body.query);
      phase = body.state === "empty" ? "empty" : "ready";
      reconcileDetails();
      await tick();
      const focusTarget = pendingFocusDestination;
      pendingFocusDestination = null;
      focusIntentActive = false;
      if (generation !== summaryGeneration) return;
      if (focusTarget) await focusDestination(focusTarget);
      else await restoreFragmentScroll();
      await firstMeaningfulView(generation);
    } catch (error) {
      if (generation !== summaryGeneration) return;
      if (controller.signal.aborted) failSummary(generation);
      else failSummary(generation);
    } finally {
      clearTimeout(timer);
    }
  }

  function isShare(value: unknown): value is Share {
    if (!value || typeof value !== "object") return false;
    const share = value as Partial<Share>;
    return (
      Number.isInteger(share.available) &&
      Number.isInteger(share.eligible) &&
      (typeof share.percent === "number" || share.percent === null)
    );
  }

  function isRefArray(value: unknown): value is Ref[] {
    return Array.isArray(value) && value.every((ref) => Number.isInteger(ref) && ref > 0);
  }

  function isDatasetUpdated(value: unknown): boolean {
    if (!value || typeof value !== "object") return false;
    return (value as { error?: unknown }).error === "overview_dataset_updated";
  }

  function isInvalidFilters(value: unknown): value is { error: string; fields: string[] } {
    if (!value || typeof value !== "object") return false;
    const body = value as { error?: unknown; fields?: unknown };
    if (body.error !== "invalid_filters") return false;
    if (!Array.isArray(body.fields) || body.fields.length === 0) return false;
    return body.fields.every((field) => typeof field === "string" && field !== "");
  }

  function isSpellingPair(value: unknown): value is string[] {
    return (
      Array.isArray(value) &&
      value.length === 2 &&
      value.every((label) => typeof label === "string")
    );
  }

  // The canonical query object carries only the frozen parameter names with
  // nonempty string values and no defaults. An array or any other wire shape is
  // not a query object even though it is typeof "object".
  function isCanonicalQuery(value: unknown): value is Record<string, string> {
    if (!value || typeof value !== "object" || Array.isArray(value)) return false;
    return Object.entries(value as Record<string, unknown>).every(
      ([name, entry]) =>
        (PARAM_ORDER as readonly string[]).includes(name) &&
        typeof entry === "string" &&
        entry !== "" &&
        entry !== DEFAULTS[name],
    );
  }

  // Semantic equivalence between the requested address and the response's
  // canonical query. Both sides are reduced to the frozen parameter names with
  // nonempty, non-default decoded values, so equivalent key order and encoding
  // pass while a missing, extra or altered parameter fails.
  function queryMatchesRequest(search: string, query: Record<string, string>): boolean {
    const params = new URLSearchParams(search);
    const expected: Record<string, string> = {};
    for (const name of PARAM_ORDER) {
      const value = params.get(name) ?? "";
      if (!value || value === DEFAULTS[name]) continue;
      expected[name] = value;
    }
    const names = Object.keys(query);
    if (names.length !== Object.keys(expected).length) return false;
    return names.every((name) => expected[name] === query[name]);
  }

  // Source-row diagnostics are a fixed five-key object. A missing counter is a
  // partial C6 response, not an acceptable summary.
  function isSourceRows(value: unknown): value is Record<string, number> {
    if (!value || typeof value !== "object" || Array.isArray(value)) return false;
    const keys = Object.keys(value);
    if (keys.length !== DIAGNOSTIC_KEYS.length) return false;
    return DIAGNOSTIC_KEYS.every((key) =>
      Number.isInteger((value as Record<string, unknown>)[key]),
    );
  }

  function isSummary(value: unknown): value is Summary {
    if (!value || typeof value !== "object") return false;
    const candidate = value as Partial<Summary>;
    if (candidate.view_version !== 2) return false;
    if (typeof candidate.dataset_version !== "string" || !candidate.dataset_version) return false;
    if (candidate.observation_version !== 1) return false;
    if (typeof candidate.observations_url !== "string") return false;
    if (!observationsRouteMatches(candidate.observations_url)) return false;
    if (candidate.state !== "ready" && candidate.state !== "empty") return false;
    if (!isCanonicalQuery(candidate.query)) return false;
    if (!candidate.vocabulary || typeof candidate.vocabulary !== "object") return false;
    for (const facet of FACETS) {
      const values = candidate.vocabulary[facet];
      if (!Array.isArray(values) || !values.every((entry) => typeof entry === "string")) return false;
    }
    if (!candidate.plot_points) return false;
    if (!isRefArray(candidate.plot_points.ref)) return false;
    // The frozen contract requires unique ascending source indices; a reorder
    // is not a schema-valid summary even though it keeps the same members.
    if (
      !candidate.plot_points.ref.every(
        (ref, index, refs) => index === 0 || ref > refs[index - 1],
      )
    )
      return false;
    if (!Array.isArray(candidate.plot_points.rate_pct)) return false;
    if (!Array.isArray(candidate.plot_points.small)) return false;
    if (candidate.plot_points.rate_pct.length !== candidate.plot_points.ref.length) return false;
    if (candidate.plot_points.small.length !== candidate.plot_points.ref.length) return false;
    if (!candidate.plot_points.rate_pct.every((rate) => typeof rate === "number" && Number.isFinite(rate))) return false;
    if (!candidate.plot_points.small.every((flag) => typeof flag === "boolean")) return false;
    const panels = candidate.panels;
    if (!panels || typeof panels !== "object") return false;
    const c1 = panels.c1;
    if (!c1 || typeof c1 !== "object") return false;
    for (const key of ["trials", "inns", "cohorts", "patients_analyzed"] as const) {
      if (!Number.isInteger(c1[key]) || (c1[key] as number) < 0) return false;
    }
    if (!isShare(c1.assay_description) || !isShare(c1.nab_data)) return false;
    const c2 = panels.c2;
    if (!c2 || typeof c2 !== "object" || !Array.isArray(c2.bins)) return false;
    if (typeof c2.scale !== "string" || !Number.isInteger(c2.zero_positive)) return false;
    if (!c2.bins.every((bin) => bin && typeof bin.key === "string" && bin.key !== "" && Number.isInteger(bin.cohorts) && Number.isInteger(bin.small_cohorts) && isRefArray(bin.observations))) return false;
    const c3 = panels.c3;
    if (!c3 || !Array.isArray(c3.facets)) return false;
    if (!c3.facets.every((facet) => facet && typeof facet.key === "string" && Array.isArray(facet.groups) && Array.isArray(facet.spelling_variants) && facet.spelling_variants.every(isSpellingPair) && facet.groups.every((group: Group) => group && typeof group.value === "string" && typeof group.label === "string" && Number.isInteger(group.cohorts) && isRefArray(group.observations)))) return false;
    const c4 = panels.c4;
    if (!c4 || typeof c4 !== "object" || !Array.isArray(c4.contrasts)) return false;
    if (!c4.across_studies || !isRefArray(c4.across_studies.sc) || !isRefArray(c4.across_studies.iv)) return false;
    if (!Number.isInteger(c4.matched_trials) || !Number.isInteger(c4.matched_inns) || !Number.isInteger(c4.excluded_conflicting_arms)) return false;
    if (!c4.contrasts.every((contrast) => contrast && typeof contrast.trial_id === "string" && typeof contrast.inn === "string" && typeof contrast.ada_target === "string" && isRefArray(contrast.sc) && isRefArray(contrast.iv) && typeof contrast.sc_median_pct === "number" && typeof contrast.iv_median_pct === "number" && typeof contrast.difference_pp === "number" && typeof contrast.all_small === "boolean")) return false;
    const c5 = panels.c5;
    if (!c5 || !Array.isArray(c5.years)) return false;
    if (!c5.years.every((year) => year && typeof year.year === "string" && Number.isInteger(year.cohorts) && (typeof year.median_pct === "number" || year.median_pct === null) && isRefArray(year.observations))) return false;
    const c6 = panels.c6;
    if (!c6 || !Array.isArray(c6.completeness) || !isSourceRows(c6.source_rows)) return false;
    if (!c6.completeness.every((field) => field && typeof field.key === "string" && isShare(field.share) && Array.isArray(field.states) && field.states.every((state: GapState) => state && typeof state.key === "string" && Number.isInteger(state.cohorts)))) return false;
    const c7 = panels.c7;
    if (!c7 || typeof c7 !== "object" || typeof c7.exploratory !== "boolean" || !Array.isArray(c7.chips) || typeof c7.reset_url !== "string") return false;
    if (!c7.chips.every((chip) => chip && typeof chip.param === "string" && typeof chip.value === "string" && typeof chip.label === "string")) return false;
    if (c7.baseline !== null && !(c7.baseline && Number.isInteger(c7.baseline.cohorts) && isRefArray(c7.baseline.observations))) return false;
    return true;
  }

  function nextFrame(phase?: "ready-first" | "ready-second"): Promise<number> {
    return new Promise((resolve) => {
      const callback = (time: number) => resolve(time);
      // The phase tag lets the public first-view evidence bind each accepted
      // frame to this readiness chain instead of to any unrelated callback
      // that happens to share an animation frame.
      if (phase) {
        (callback as FrameRequestCallback & { __overviewPhase?: string }).__overviewPhase = phase;
      }
      requestAnimationFrame(callback);
    });
  }

  function isCheckVisible(node: Element): boolean {
    const check = (node as Element & {
      checkVisibility?: (options: Record<string, boolean>) => boolean;
    }).checkVisibility;
    if (check) {
      return check.call(node, {
        checkOpacity: true,
        checkVisibilityCSS: true,
      });
    }
    const style = getComputedStyle(node);
    if (style.visibility === "hidden" || style.display === "none") return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function viewIsVisible(): boolean {
    // A valid empty/no-match view has its own exact visible diagnostics and no
    // C1/C2 section; its separate naive baseline still starts after this.
    const empty = document.getElementById("overview-empty");
    if (empty && isCheckVisible(empty)) {
      const c6 = document.getElementById("c6-table-empty");
      if (!c6 || !isCheckVisible(c6)) return false;
      const c6Rows = Array.from(c6.querySelectorAll("tbody tr"));
      return c6Rows.length > 0 && c6Rows.every(isCheckVisible);
    }
    // The readiness chain may only start once the exact accepted C1 values and
    // a populated C2 chart (or its visible exact table) are actually visible.
    for (const id of ["kpi-trials", "kpi-inns", "kpi-cohorts", "kpi-patients"]) {
      const node = document.getElementById(id);
      if (!node || !(node.textContent ?? "").trim() || !isCheckVisible(node)) return false;
    }
    return c2EvidenceVisible();
  }

  type C2BarPixel = {
    key: string;
    cohorts: number;
    x: number | null;
    y: number | null;
    base: number | null;
  };

  function resolvedColorAlpha(value: string): number {
    // Alpha channel of a resolved CSS colour. Chromium resolves SVG
    // `fill="transparent"` to e.g. `rgba(0, 0, 0, 0)`, so a literal keyword
    // check is not enough; parse the resolved alpha instead.
    const text = (value || "").trim().toLowerCase();
    if (!text || text === "none" || text === "transparent") return 0;
    const match = text.match(/^(?:rgba?|hsla?)\(([^)]*)\)$/);
    if (!match) return 1;
    const parts = match[1].split(/[,\s/]+/).filter(Boolean);
    if (parts.length >= 4) {
      const alpha = Number.parseFloat(parts[3]);
      return Number.isFinite(alpha) ? alpha : 1;
    }
    return 1;
  }

  function barFillIsPainted(node: Element): boolean {
    // Effective painted fill: the resolved SVG fill's own alpha and the product
    // of the element's own (and ancestor) fill-opacity/opacity. A
    // geometry-correct bar made invisible with `fill-opacity="0"`, a
    // zero-alpha `transparent` fill or an invisible ancestor is not evidence.
    const style = getComputedStyle(node);
    const fill = (style.fill || node.getAttribute("fill") || "").trim().toLowerCase();
    const fillAlpha = resolvedColorAlpha(fill);
    if (fillAlpha <= 0) return false;
    let alpha = fillAlpha;
    const svg = (node as SVGElement).ownerSVGElement ?? null;
    let current: Element | null = node;
    while (current && current !== svg) {
      const computed = getComputedStyle(current);
      const fillOpacity = Number.parseFloat(computed.fillOpacity);
      if (Number.isFinite(fillOpacity)) alpha *= fillOpacity;
      const opacity = Number.parseFloat(computed.opacity);
      if (Number.isFinite(opacity)) alpha *= opacity;
      current = current.parentElement;
    }
    return alpha > 0;
  }

  function c2BarPixels(instance: ReturnType<typeof init>, bins: Bin[]): C2BarPixel[] {
    // The exact chart-relative pixel position of each accepted bin's centre,
    // top edge and baseline, derived from the live chart coordinate system. The
    // category centre is always kept, even for an accepted-zero bin on a log
    // axis that has no drawable y-coordinate, so an unexpected positive mark in
    // that class can still be rejected.
    const log = summary?.panels.c2.scale === "log";
    const axisMin = log ? 1 : 0;
    return bins.map((bin, index) => {
      const basePoint = instance.convertToPixel({ seriesIndex: 0 }, [index, axisMin]);
      const x =
        Array.isArray(basePoint) && Number.isFinite(basePoint[0]) ? basePoint[0] : null;
      const base =
        Array.isArray(basePoint) && Number.isFinite(basePoint[1]) ? basePoint[1] : null;
      if (log && bin.cohorts === 0) {
        return { key: bin.key, cohorts: bin.cohorts, x, y: null, base };
      }
      const point = instance.convertToPixel({ seriesIndex: 0 }, [index, bin.cohorts]);
      if (!Array.isArray(point) || point.length < 2) {
        return { key: bin.key, cohorts: bin.cohorts, x, y: null, base };
      }
      return { key: bin.key, cohorts: bin.cohorts, x, y: point[1], base };
    });
  }

  function chartShowsC2Bins(chart: HTMLElement, bins: Bin[]): boolean {
    // The chart is evidence only when its SVG is itself visible, carries every
    // exact accepted class label as visible text, and every non-zero accepted
    // bin has its own visible bar whose *rendered* position and extent match
    // that bin's exact palette coordinate and value. Rendered client geometry
    // (chart-relative bounding rectangles) is used, so a translated, copied,
    // rescaled or otherwise displaced mark cannot prove its bin; hidden marks
    // and metadata alone never qualify.
    const svg = chart.querySelector("svg");
    if (!svg || !isCheckVisible(svg)) return false;
    const visibleText = Array.from(svg.querySelectorAll("text"))
      .filter(isCheckVisible)
      .map((node) => (node.textContent ?? "").trim());
    if (!bins.every((bin) => visibleText.includes(bin.key))) return false;
    const instance = charts.get("c2-chart");
    if (!instance) return false;
    const chartRect = chart.getBoundingClientRect();
    const pixels = c2BarPixels(instance, bins);
    const bars = Array.from(svg.querySelectorAll("path"))
      .filter((node) => {
        if (!isCheckVisible(node)) return false;
        if (!barFillIsPainted(node)) return false;
        const d = node.getAttribute("d") ?? "";
        return /z/i.test(d);
      })
      .map((node) => {
        const rect = node.getBoundingClientRect();
        return {
          left: rect.left - chartRect.left,
          right: rect.right - chartRect.left,
          top: rect.top - chartRect.top,
          bottom: rect.bottom - chartRect.top,
          width: rect.width,
          height: rect.height,
        };
      });
    const tolerance = 2.5;
    const used = new Set<number>();
    for (let index = 0; index < bins.length; index++) {
      const pixel = pixels[index];
      const px = pixel.x;
      const py = pixel.y;
      const base = pixel.base;
      if (px === null) continue;
      if (bins[index].cohorts <= 0) {
        // An accepted-zero bin must not carry a positive rendered mark of its
        // own, in either scale; a zero-height bar at the baseline is legitimate
        // and its category centre stays available even without a log y value.
        const positiveMark = bars.some(
          (bar) =>
            bar.height > 2 &&
            Math.abs((bar.left + bar.right) / 2 - px) <= tolerance,
        );
        if (positiveMark) return false;
        continue;
      }
      if (py === null) return false;
      const match = bars.findIndex(
        (bar, barIndex) =>
          !used.has(barIndex) &&
          bar.width > 0 &&
          bar.height >= 0 &&
          Math.abs((bar.left + bar.right) / 2 - px) <= tolerance &&
          Math.abs(bar.top - py) <= tolerance &&
          (base === null || Math.abs(bar.bottom - base) <= tolerance),
      );
      if (match < 0) return false;
      used.add(match);
    }
    return true;
  }

  function c2EvidenceVisible(): boolean {
    // A populated chart with public exact bin evidence, or the visible compact
    // fallback list carrying the same exact accepted labels and counts. The
    // closed C2 table is never required to prove the first meaningful view.
    if (!summary) return false;
    const bins = summary.panels.c2.bins;
    const chart = document.getElementById("c2-chart") as HTMLDivElement | null;
    if (
      chart &&
      chart.dataset.c2State === "ready" &&
      isCheckVisible(chart) &&
      chart.clientWidth > 0 &&
      chartShowsC2Bins(chart, bins)
    ) {
      try {
        const evidence = JSON.parse(chart.dataset.c2Bins ?? "[]");
        if (
          Array.isArray(evidence) &&
          evidence.length === bins.length &&
          evidence.every(
            (entry, index) =>
              entry.key === bins[index].key && entry.cohorts === bins[index].cohorts,
          )
        ) {
          return true;
        }
      } catch {
        return false;
      }
    }
    const fallback = document.getElementById("c2-fallback");
    if (!fallback || !isCheckVisible(fallback)) return false;
    const items = Array.from(fallback.querySelectorAll("[data-c2-bin]"));
    if (items.length !== bins.length) return false;
    return items.every((item, index) => {
      const expected = bins[index];
      return (
        item.getAttribute("data-c2-bin") === expected.key &&
        item.getAttribute("data-c2-count") === String(expected.cohorts) &&
        (item.textContent ?? "").trim() === `${expected.key}: ${expected.cohorts} cohorts` &&
        isCheckVisible(item)
      );
    });
  }

  function afterTask(): Promise<void> {
    // A zero-delay task runs after the current frame's callbacks, so the next
    // animation frame has its own distinct timestamp even when a browser would
    // otherwise batch callbacks scheduled during frame processing.
    return new Promise((resolve) => setTimeout(resolve, 0));
  }

  async function firstMeaningfulView(generation: number) {
    // The readiness chain is bound to the accepted summary generation it was
    // started for. A query committed while the chain is in flight supersedes
    // it: the stale chain must neither emit the mark nor start details for the
    // newer view, whose own accepted response starts a fresh chain.
    const current = () => generation === summaryGeneration && summary !== null;
    if (!current()) return;
    // The readiness chain may only start once the exact accepted C1 values and
    // a populated C2 chart (or its visible exact table) are actually visible;
    // nothing here marks or starts details if that never happens.
    let visibleGuard = 0;
    while (!viewIsVisible() && visibleGuard < 60) {
      if (!current()) return;
      await afterTask();
      if (!current()) return;
      await nextFrame();
      visibleGuard += 1;
    }
    if (!current() || !viewIsVisible()) return;
    // Two distinct consecutive animation frames, measured from the callbacks
    // themselves and after the visible values, prove that the visible C1/C2
    // view survived one full frame before the mark and the observation request.
    const first = await nextFrame("ready-first");
    if (!current()) return;
    let second = await nextFrame("ready-second");
    let guard = 0;
    while (!(second > first) && guard < 4) {
      if (!current()) return;
      await afterTask();
      if (!current()) return;
      second = await nextFrame("ready-second");
      guard += 1;
    }
    // A readiness chain that never observed two distinct frames is not proven,
    // and a superseded generation is not the accepted view: emit no mark and
    // start no details, so the two-stage fetch can never run ahead of the
    // visible C1/C2 view.
    if (!current() || !(second > first)) return;
    // The mark carries the exact readiness frames so the public evidence can
    // tie the two frames to this chain rather than to unrelated callbacks.
    performance.mark("overview-first-meaningful-view", {
      detail: { readinessFrames: [first, second] },
    });
    startObservationsIfNeeded(generation);
  }

  function reconcileDetails() {
    if (!pinnedVersion) return;
    if (detailTerminal && detailTerminalVersion === pinnedVersion) {
      detailsPhase = detailTerminal;
      return;
    }
    if (observations && detailVersion === pinnedVersion) {
      if (coversCurrentRefs(observations)) {
        detailsPhase = "ready";
        detailsError = "";
      } else {
        // A snapshot that does not cover every reference of the accepted query
        // is never partially revealed, not even after a filter change.
        fail("The observation data did not cover the current view.");
      }
      return;
    }
    if (detailPending && detailRequestVersion === pinnedVersion) {
      detailsPhase = "loading";
      return;
    }
    if (detailsPhase === "unavailable" || detailsPhase === "updated") return;
    detailsPhase = "idle";
  }

  function startObservationsIfNeeded(generation?: number) {
    if (generation !== undefined && generation !== summaryGeneration) return;
    if (!summary || !pinnedVersion) return;
    if (detailTerminal && detailTerminalVersion === pinnedVersion) {
      detailsPhase = detailTerminal;
      return;
    }
    if (observations && detailVersion === pinnedVersion) {
      reconcileDetails();
      return;
    }
    if (detailPending && detailRequestVersion === pinnedVersion) {
      // Share the single pending request; never abort and refetch it.
      detailsPhase = "loading";
      return;
    }
    void loadObservations();
  }

  async function loadObservations() {
    if (!pinnedVersion || detailPending) return;
    const requestedVersion = pinnedVersion;
    observationGeneration += 1;
    const generation = observationGeneration;
    detailController?.abort();
    const controller = new AbortController();
    detailController = controller;
    detailPending = true;
    detailRequestVersion = requestedVersion;
    detailsPhase = "loading";
    detailsError = "";
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(observationsUrl, {
        headers: { Accept: API_KIND },
        signal: controller.signal,
        cache: "no-store",
      });
      if (generation !== observationGeneration) return;
      if (response.status === 409) {
        const body = await response.json().catch(() => null);
        if (generation !== observationGeneration) return;
        // Only the typed dataset-update conflict is a reload verdict. Any
        // other 409 is an ordinary availability failure with explicit Retry.
        if (!isDatasetUpdated(body)) {
          fail("The observation data could not be served.");
          return;
        }
        detailsPhase = "updated";
        observations = null;
        detailVersion = null;
        detailTerminal = "updated";
        detailTerminalVersion = requestedVersion;
        return;
      }
      if (!response.ok) {
        fail("The observation data could not be served.");
        return;
      }
      // Read the raw body so integer count tokens can be decoded exactly
      // instead of being rounded by `response.json()`.
      const text = await response.text();
      if (generation !== observationGeneration) return;
      const body = parseExactJson(text);
      if (generation !== observationGeneration) return;
      if (!isObservationPayload(body, observationVersion)) {
        fail("The observation data did not match its contract.");
        return;
      }
      const decoded = decodeObservations(body);
      if (decoded === null) {
        fail("The observation data did not match its contract.");
        return;
      }
      // The request URL and the payload must describe the same version before
      // either can be compared with the summary's version.
      if (observationParam(observationsUrl) !== requestedVersion) {
        fail("The observation data did not match its contract.");
        return;
      }
      // The body is fully validated before any version classification.
      if (body.dataset_version !== requestedVersion) {
        detailsPhase = "updated";
        observations = null;
        detailVersion = null;
        detailTerminal = "updated";
        detailTerminalVersion = requestedVersion;
        return;
      }
      observations = decoded;
      detailVersion = requestedVersion;
      detailTerminal = null;
      detailTerminalVersion = null;
      if (summary && pinnedVersion === requestedVersion) {
        if (coversCurrentRefs(decoded)) {
          detailsPhase = "ready";
          detailsError = "";
        } else {
          // A snapshot for the accepted summary that does not cover every
          // reference is a failed coverage state with an explicit Retry, never
          // a partial table and never an indefinite loading state.
          fail("The observation data did not cover the current view.");
        }
      } else {
        // No accepted summary has arrived yet: keep the pending state until
        // the accepted summary reconciles the shared snapshot.
        detailsPhase = "loading";
      }
    } catch (error) {
      if (generation !== observationGeneration) return;
      if (controller.signal.aborted) {
        fail("The observation request timed out.");
      } else {
        fail("The observation request failed.");
      }
    } finally {
      if (generation === observationGeneration) detailPending = false;
      clearTimeout(timer);
    }
  }

  // JSON numbers beyond the JS safe range are not representable as `number`.
  // Each such integer token is rewritten as a marker object with a per-parse
  // random key before parsing, so the exact digits survive. JSON grammar is
  // checked first: a malformed numeric token (for example a leading zero) is
  // left untouched so JSON.parse rejects the whole document. A parsed value
  // can only become an integer token when the reviver sees the random marker
  // key, which the wire cannot guess, and the result is branded with a
  // Symbol that no parsed object can carry.
  const JSON_NUMBER = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/;
  const JSON_INTEGER = /^-?(?:0|[1-9]\d*)$/;
  const MARKER_PREFIX = "__ida_exact_integer_";

  function quoteUnsafeIntegers(text: string, marker: string): string {
    let out = "";
    let inString = false;
    let index = 0;
    while (index < text.length) {
      const char = text[index];
      if (inString) {
        out += char;
        if (char === "\\") {
          out += text[index + 1] ?? "";
          index += 2;
          continue;
        }
        if (char === '"') inString = false;
        index += 1;
        continue;
      }
      if (char === '"') {
        inString = true;
        out += char;
        index += 1;
        continue;
      }
      if (char === "-" || (char >= "0" && char <= "9")) {
        let end = index + 1;
        while (end < text.length && /[0-9.eE+-]/.test(text[end])) end += 1;
        const token = text.slice(index, end);
        if (!JSON_NUMBER.test(token)) {
          // Malformed numeric syntax: JSON.parse must reject the document, so
          // never normalize it into a string or marker.
          out += token;
          index = end;
          continue;
        }
        if (JSON_INTEGER.test(token)) {
          const numeric = Number(token);
          if (!Number.isSafeInteger(numeric)) {
            out += `{"${marker}":${JSON.stringify(token)}}`;
            index = end;
            continue;
          }
        } else if (Number.isInteger(Number(token))) {
          // A non-integer literal that rounds to an integer (a long fraction
          // that collapses under IEEE-754, or an underflowing exponent) must
          // not reach a count column as a plain integer. Rewrite it with its
          // exact text so count decoding can reject it as a non-integer token.
          out += `{"${marker}":${JSON.stringify(token)}}`;
          index = end;
          continue;
        }
        out += token;
        index = end;
        continue;
      }
      out += char;
      index += 1;
    }
    return out;
  }

  function parseExactJson(text: string): unknown {
    const marker = MARKER_PREFIX + Math.random().toString(36).slice(2) + Date.now().toString(36);
    try {
      return JSON.parse(quoteUnsafeIntegers(text, marker), (key, value) => {
        if (
          value !== null
          && typeof value === "object"
          && !Array.isArray(value)
          && Object.keys(value).length === 1
          && typeof (value as Record<string, unknown>)[marker] === "string"
        ) {
          return { [EXACT_INTEGER]: (value as Record<string, string>)[marker] };
        }
        return value;
      });
    } catch {
      return null;
    }
  }

  function isObservationPayload(value: unknown, version: number): value is ObservationPayload {
    if (!value || typeof value !== "object") return false;
    const candidate = value as Partial<ObservationPayload>;
    if (candidate.observation_version !== version) return false;
    if (typeof candidate.dataset_version !== "string" || !candidate.dataset_version) return false;
    if (!Number.isInteger(candidate.rows) || (candidate.rows ?? -1) < 0) return false;
    if (!candidate.columns || typeof candidate.columns !== "object") return false;
    if (!candidate.dictionaries || typeof candidate.dictionaries !== "object") return false;
    for (const name of TEXT_COLUMNS) {
      const dictionary = candidate.dictionaries[name];
      if (!Array.isArray(dictionary) || !dictionary.every((entry) => typeof entry === "string")) return false;
    }
    return true;
  }

  const NUMERIC_COLUMNS = [
    "source_index",
    "x",
    "n",
    "rate_pct",
    "wilson_lo_pct",
    "wilson_hi_pct",
    "source_rate_pct",
    "discrepancy_pp",
    "small",
  ];
  const TEXT_COLUMNS = [
    "trial_id",
    "arm_id",
    "ada_target",
    "inn",
    "source_type",
    "source_identifier",
    "source_href",
    "exposure",
  ];
  const NULLABLE_TEXT = new Set(["inn", "source_type", "source_identifier", "source_href"]);

  function decodeObservations(payload: ObservationPayload): Map<number, Observation> | null {
    const rows = payload.rows;
    for (const name of [...NUMERIC_COLUMNS, ...TEXT_COLUMNS]) {
      const column = payload.columns[name];
      if (!Array.isArray(column) || column.length !== rows) return null;
    }
    for (const name of TEXT_COLUMNS) {
      const dictionary = payload.dictionaries[name];
      if (!Array.isArray(dictionary)) return null;
      if (!dictionary.every((entry) => typeof entry === "string")) return null;
    }
    const decoded = new Map<number, Observation>();
    let previous = -1;
    for (let index = 0; index < rows; index += 1) {
      const source_index = payload.columns.source_index[index];
      if (typeof source_index !== "number" || !Number.isInteger(source_index) || source_index <= 0) {
        return null;
      }
      if (source_index <= previous) return null;
      previous = source_index;
      const texts: Record<string, string | null> = {};
      for (const name of TEXT_COLUMNS) {
        const cell = payload.columns[name][index];
        if (cell === null) {
          if (!NULLABLE_TEXT.has(name)) {
            // `exposure` and the identity columns are never null.
            return null;
          }
          texts[name] = null;
          continue;
        }
        if (typeof cell !== "number" || !Number.isInteger(cell)) return null;
        const dictionary = payload.dictionaries[name];
        if (cell < 0 || cell >= dictionary.length) return null;
        texts[name] = dictionary[cell];
      }
      const exactCount = (name: string): { text: string; big: bigint } | null => {
        const cell = payload.columns[name][index];
        if (typeof cell === "number" && Number.isSafeInteger(cell)) {
          return { text: String(cell), big: BigInt(cell) };
        }
        if (
          cell !== null
          && typeof cell === "object"
          && (cell as ExactIntegerToken)[EXACT_INTEGER] !== undefined
        ) {
          const text = (cell as ExactIntegerToken)[EXACT_INTEGER];
          if (JSON_INTEGER.test(text)) return { text, big: BigInt(text) };
        }
        // A literal JSON string is never an integer cell.
        return null;
      };
      const numeric = (name: string): number | null => {
        const cell = payload.columns[name][index];
        if (
          cell !== null
          && typeof cell === "object"
          && (cell as ExactIntegerToken)[EXACT_INTEGER] !== undefined
        ) {
          const text = (cell as ExactIntegerToken)[EXACT_INTEGER];
          if (!JSON_NUMBER.test(text)) return null;
          const value = Number(text);
          return Number.isFinite(value) ? value : null;
        }
        return typeof cell === "number" && Number.isFinite(cell) ? cell : null;
      };
      const optionalNumber = (name: string): number | null | undefined => {
        const cell = payload.columns[name][index];
        if (cell === null) return null;
        if (
          cell !== null
          && typeof cell === "object"
          && (cell as ExactIntegerToken)[EXACT_INTEGER] !== undefined
        ) {
          const text = (cell as ExactIntegerToken)[EXACT_INTEGER];
          if (!JSON_NUMBER.test(text)) return undefined;
          const value = Number(text);
          return Number.isFinite(value) ? value : undefined;
        }
        if (typeof cell === "number" && Number.isFinite(cell)) return cell;
        return undefined;
      };
      const xCount = exactCount("x");
      const nCount = exactCount("n");
      const rate = numeric("rate_pct");
      const lo = numeric("wilson_lo_pct");
      const hi = numeric("wilson_hi_pct");
      const sourceRate = optionalNumber("source_rate_pct");
      const discrepancy = optionalNumber("discrepancy_pp");
      const small = payload.columns.small[index];
      if (xCount === null || nCount === null || rate === null || lo === null || hi === null) {
        return null;
      }
      if (sourceRate === undefined || discrepancy === undefined) return null;
      if (nCount.big <= 0n || xCount.big < 0n || xCount.big > nCount.big) return null;
      if (typeof small !== "boolean") return null;
      if (texts.exposure !== "exposed" && texts.exposure !== "naive") return null;
      // The source rate and its discrepancy are a pair: either both exist or
      // neither does, and the pair must agree with the count-derived rate.
      if ((sourceRate === null) !== (discrepancy === null)) return null;
      decoded.set(source_index, {
        source_index,
        x_text: xCount.text,
        n_text: nCount.text,
        trial_id: texts.trial_id,
        arm_id: texts.arm_id,
        ada_target: texts.ada_target,
        inn: texts.inn,
        source_type: texts.source_type,
        source_identifier: texts.source_identifier,
        source_href: texts.source_href,
        exposure: texts.exposure,
        rate_pct: rate,
        wilson_lo_pct: lo,
        wilson_hi_pct: hi,
        source_rate_pct: numeric("source_rate_pct"),
        discrepancy_pp: numeric("discrepancy_pp"),
        small,
      });
    }
    return decoded;
  }

  function currentRefs(): { exposed: Ref[]; naive: Ref[] } {
    if (!summary) return { exposed: [], naive: [] };
    const exposed = new Set<number>(summary.plot_points.ref);
    for (const bin of summary.panels.c2.bins) for (const ref of bin.observations) exposed.add(ref);
    for (const facet of summary.panels.c3.facets) {
      for (const group of facet.groups) for (const ref of group.observations) exposed.add(ref);
    }
    for (const ref of summary.panels.c4.across_studies.sc) exposed.add(ref);
    for (const ref of summary.panels.c4.across_studies.iv) exposed.add(ref);
    for (const contrast of summary.panels.c4.contrasts) {
      for (const ref of contrast.sc) exposed.add(ref);
      for (const ref of contrast.iv) exposed.add(ref);
    }
    for (const year of summary.panels.c5.years) for (const ref of year.observations) exposed.add(ref);
    const naive = new Set<number>(summary.panels.c7.baseline?.observations ?? []);
    return { exposed: [...exposed], naive: [...naive] };
  }

  function coversCurrentRefs(decoded: Map<number, Observation>): boolean {
    const refs = currentRefs();
    for (const ref of refs.exposed) {
      const observation = decoded.get(ref);
      if (!observation || observation.exposure !== "exposed") return false;
    }
    for (const ref of refs.naive) {
      const observation = decoded.get(ref);
      if (!observation || observation.exposure !== "naive") return false;
    }
    return true;
  }

  function observationsFor(refs: Ref[]): Observation[] {
    if (!observations) return [];
    const result: Observation[] = [];
    for (const ref of refs) {
      const observation = observations.get(ref);
      if (observation) result.push(observation);
    }
    return result;
  }

  function exposedRefs(): Ref[] {
    return summary?.plot_points.ref ?? [];
  }

  function observationPageCount(): number {
    return Math.max(1, Math.ceil(exposedRefs().length / OBSERVATION_PAGE_SIZE));
  }

  // The pager values are derived from explicit reads so the template tracks
  // them in legacy reactivity: local paging must repaint the rows, the range
  // announcement and the button bounds without any request.
  $: pageTotal = summary?.plot_points.ref?.length ?? 0;
  $: pageCount = Math.max(1, Math.ceil(pageTotal / OBSERVATION_PAGE_SIZE));
  $: pageFirst = pageTotal === 0 ? 0 : (observationPage - 1) * OBSERVATION_PAGE_SIZE + 1;
  $: pageLast = Math.min(pageTotal, observationPage * OBSERVATION_PAGE_SIZE);
  $: pagedObservations = (() => {
    void observations;
    return observationsFor(
      (summary?.plot_points.ref ?? []).slice(
        (observationPage - 1) * OBSERVATION_PAGE_SIZE,
        observationPage * OBSERVATION_PAGE_SIZE,
      ),
    );
  })();

  async function changeObservationPage(delta: number): Promise<void> {
    const next = Math.min(observationPageCount(), Math.max(1, observationPage + delta));
    if (next === observationPage) return;
    observationPage = next;
    await tick();
    // Keep the table heading and the new range in view, while focus and the
    // announcement stay together on the live status: a keyboard user is not
    // dropped at the document body and does not lose the cohort context.
    document.getElementById("observations-heading")?.scrollIntoView({ block: "start" });
    document.getElementById("observations-page-status")?.focus({ preventScroll: true });
  }

  function toggleC5Year(key: string, isOpen: boolean): void {
    c5YearOpen = { ...c5YearOpen, [key]: isOpen };
  }

  function acrossStudies(): [string, Ref[]][] {
    // Only the routes that actually carry accepted observations become axes.
    // An empty route list contributes no category, so a one-route view never
    // shows an empty SC or IV axis; both empty means no across-studies chart.
    if (!summary) return [];
    const routes: [string, Ref[]][] = [
      ["SC", summary.panels.c4.across_studies.sc],
      ["IV", summary.panels.c4.across_studies.iv],
    ];
    return routes.filter(([, refs]) => refs.length > 0);
  }

  function c4MissingRouteText(): string {
    // Identify the route that the current filters removed, without inventing a
    // scientific no-match from a pending or failed fetch. Only a summary that
    // is actually rendered reaches this copy.
    if (!summary) return "";
    const scPresent = summary.panels.c4.across_studies.sc.length > 0;
    const ivPresent = summary.panels.c4.across_studies.iv.length > 0;
    if (scPresent === ivPresent) return "";
    return scPresent
      ? "No eligible Intravenous cohorts match the current filters."
      : "No eligible Subcutaneous cohorts match the current filters.";
  }

  function c4ChartAriaLabel(): string {
    // The accessible name states exactly which routes the surviving chart
    // plots, so a one-route view does not announce the removed route.
    const arms = acrossStudies().map(([arm]) => arm);
    if (arms.length === 2) return "SC and IV rates across studies";
    return `${arms[0]} rates across studies`;
  }

  function c4ContrastEmptyReason(): string {
    // Explanations derive from the committed route filter and the accepted
    // payload, never from a pending or failed detail request. The wording
    // never promises that removing a filter will produce a pair.
    const route = summary?.query?.route ?? "";
    if (route === "Subcutaneous") {
      return "The current route filter only permits Subcutaneous; a within-trial contrast needs both SC and IV arms.";
    }
    if (route === "Intravenous") {
      return "The current route filter only permits Intravenous; a within-trial contrast needs both SC and IV arms.";
    }
    if (route) {
      return "Matching uses only the exact Subcutaneous and Intravenous routes.";
    }
    return "No eligible pair with the same trial, assessed INN and ADA target and distinct arms was found under the current filters.";
  }

  function c4SummaryRows(): { arm: string; ref: Ref; rate: number; small: boolean }[] {
    // The semantic table equivalent of the C4 across-studies chart while the
    // observation snapshot is pending or failed. It exposes only the summary
    // coordinate (rate and small flag); x/n, Wilson bounds and sources are
    // observation-dependent and are not presented here.
    if (!summary) return [];
    const rateByRef = new Map<number, number>();
    const smallByRef = new Map<number, boolean>();
    summary.plot_points.ref.forEach((ref, index) => {
      rateByRef.set(ref, summary!.plot_points.rate_pct[index]);
      smallByRef.set(ref, summary!.plot_points.small[index]);
    });
    const rows: { arm: string; ref: Ref; rate: number; small: boolean }[] = [];
    for (const [arm, refs] of acrossStudies()) {
      for (const ref of refs) {
        const rate = rateByRef.get(ref);
        if (rate === undefined) continue;
        rows.push({ arm, ref, rate, small: smallByRef.get(ref) ?? false });
      }
    }
    return rows;
  }

  function commitFrom(
    base: Record<string, string>,
    overrides: Record<string, string>,
    destination: string | null = ACTIVE_FILTERS_ID,
  ) {
    const params = { ...base, ...overrides };
    const search = canonicalSearch(params);
    syncForm(params);
    if (search === committedSearch()) {
      // An unchanged query neither fetches nor adds a history entry; it only
      // reflects and focuses the requested destination.
      if (destination) {
        navigateHistory(search, destination, false);
        void focusDestination(destination);
      }
      return;
    }
    void loadSummary(search, true, destination, true);
  }

  // Single-facet actions (chart/table toggles, chip removal) act on the
  // canonical committed query. Unsubmitted form drafts apply only when the
  // form itself is submitted.
  function commitCommitted(overrides: Record<string, string>, destination: string) {
    commitFrom(queryFromUrl(), overrides, destination);
  }

  function applyFilters(event: Event) {
    event.preventDefault();
    commitFrom(form, {}, ACTIVE_FILTERS_ID);
  }

  function onFilterKey(event: KeyboardEvent) {
    if (event.key === "Enter") {
      event.preventDefault();
      commitFrom(form, {}, ACTIVE_FILTERS_ID);
    }
  }

  function toggleFacet(param: string, value: string, source: string = ACTIVE_FILTERS_ID) {
    const current = queryFromUrl()[param] ?? "";
    commitCommitted({ [param]: current === value ? "" : value }, source);
  }

  function removeChip(chip: Chip) {
    if (chip.param === "baseline") commitCommitted({ baseline: "0" }, ACTIVE_FILTERS_ID);
    else if (chip.param === "hide_small") commitCommitted({ hide_small: "0" }, ACTIVE_FILTERS_ID);
    else commitCommitted({ [chip.param]: "" }, ACTIVE_FILTERS_ID);
  }

  function resetOverview(event: Event) {
    event.preventDefault();
    form = {
      indication: "",
      route: "",
      modality: "",
      species: "",
      randomized: "",
      year: "",
      ada_bin: "",
      baseline: "0",
      has_assay: "",
      hide_small: "0",
      scale: "linear",
    };
    if (isEffectivelyUnfilteredUrl() && (phase === "ready" || phase === "empty")) {
      // Already on a valid unfiltered address: only strip a stale fragment,
      // without a new entry or a request.
      navigateHistory("", null, false);
      return;
    }
    // Reset targets the bare /overview address: no destination fragment. An
    // invalid or failed filter state still needs a fresh request to recover.
    void loadSummary("", true, null, true);
  }

  function retrySummary(event?: Event) {
    event?.preventDefault();
    if (retryPending) return;
    retryPending = true;
    void loadSummary(
      lastRequestedSearch ?? initialQuery(),
      false,
      intendedDestination ?? undefined,
      true,
    ).finally(() => {
      retryPending = false;
    });
  }

  function retryDetails(event: Event) {
    event.preventDefault();
    // Repeated rapid activation shares the one explicit retry instead of
    // aborting it and starting a second request.
    if (detailPending) return;
    // Retry is the only authorized recovery from a detail failure; it clears
    // the latched terminal state and performs exactly one new request.
    detailTerminal = null;
    detailTerminalVersion = null;
    detailsPhase = "idle";
    detailPending = false;
    void loadObservations();
  }

  function reloadPage(event: Event) {
    event.preventDefault();
    window.location.reload();
  }

  function resolveJourneyForEntry(active: {
    id: number;
    destination: string | null;
    explicit: boolean;
    lifetime: string | null;
  }): void {
    // One central rule for scroll, focus and Retry: the active history entry
    // decides, and only intent recorded by this document lifetime counts.
    // Back on the request's own entry keeps only the focus its own action owns;
    // an entry written after the request began by a still-current explicit
    // action owns focus; an older entry means any action focus was abandoned
    // and expires. An entry persisted across a reload keeps its old id but not
    // its authority: it restores scroll only.
    const sameLifetime = active.lifetime === documentLifetime;
    if (sameLifetime && active.id === requestEntryId) {
      pendingFocusDestination = requestExplicit ? active.destination : null;
      focusIntentActive = requestExplicit;
      focusOnFailure = requestExplicit;
    } else if (sameLifetime && active.id > requestEntryId && active.explicit) {
      pendingFocusDestination = active.destination;
      focusIntentActive = true;
      focusOnFailure = true;
    } else {
      pendingFocusDestination = null;
      focusIntentActive = false;
      focusOnFailure = false;
    }
  }

  function onPopState(event: PopStateEvent) {
    // Anchor-only traversal between entries that denote the same committed
    // query is never a query change: the accepted summary, recovery state,
    // disclosure state, local page and draft stay exactly as they were, and no
    // request starts. That holds after a failure too, where the address was
    // committed by the failed request. Raw spelling differences
    // (`?scale=linear` versus the canonical bare address) are the same query;
    // a rejected query is not.
    if (
      lastRequestedSearch !== null &&
      queryIdentity(window.location.search) === queryIdentity(lastRequestedSearch)
    ) {
      const active = readActiveEntry(event);
      // A Retry follows the entry the user actually returned to, so an
      // abandoned section jump cannot redirect it.
      intendedDestination = active.destination;
      if (phase === "loading") {
        resolveJourneyForEntry(active);
      }
      if (phase === "ready" || phase === "empty") {
        void restoreFragmentScroll();
      }
      return;
    }
    const params = queryFromUrl();
    syncForm(params);
    void loadSummary(window.location.search, false, undefined, false);
  }

  function formatNumber(value: number | null): string {
    if (value === null || !Number.isFinite(value)) return "Not available";
    return Number.isInteger(value) ? String(value) : value.toFixed(2);
  }

  function countText(observation: Observation): string {
    return `${observation.x_text}/${observation.n_text}`;
  }

  // The contrast chart's wrapped category labels need their own vertical band:
  // ECharts does not grow a fixed-height host, so a long trial/INN/target can
  // otherwise paint over the neighbouring category. The width estimate matches
  // the wrapping width configured below, with a readable minimum per row.
  function c4DiffChartHeight(): number {
    const rows = summary?.panels.c4.contrasts ?? [];
    const lineHeight = phoneLayout ? 12 : 14;
    const charsPerLine = phoneLayout ? 18 : 42;
    const minimum = phoneLayout ? 220 : 260;
    if (!rows.length) return minimum;
    let height = 88;
    for (const row of rows) {
      const label = `${row.trial_id} · ${row.inn} · ${row.ada_target}`;
      const lines = Math.ceil(label.length / charsPerLine);
      height += Math.max(phoneLayout ? 44 : 32, lines * lineHeight + 10);
    }
    return Math.max(minimum, height);
  }

  // The first response carries every plotted cohort's rate and small flag, so
  // a semantic table equivalent exists before (or without) the observations.
  function groupRates(refs: Ref[]): { ref: Ref; rate: number; small: boolean }[] {
    if (!summary) return [];
    const inventory = new Map<number, { rate: number; small: boolean }>();
    summary.plot_points.ref.forEach((ref, index) => {
      inventory.set(ref, {
        rate: summary!.plot_points.rate_pct[index],
        small: summary!.plot_points.small[index],
      });
    });
    const rows: { ref: Ref; rate: number; small: boolean }[] = [];
    for (const ref of refs) {
      const entry = inventory.get(ref);
      if (entry) rows.push({ ref, ...entry });
    }
    return rows;
  }

  function formatPct(value: number | null): string {
    if (value === null || !Number.isFinite(value)) return "Not available";
    return `${value.toFixed(2)}%`;
  }

  function shareText(share: Share): string {
    if (share.percent === null) return `Not available (0 of ${share.eligible})`;
    return `${formatPct(share.percent)} (${share.available} of ${share.eligible})`;
  }

  function groupLabel(facet: Facet, group: Group): string {
    if (group.value === "~missing") return facet.key === "year" ? "Unknown year" : "Not reported";
    return group.label;
  }

  function yearLabel(year: string): string {
    return year === "~missing" ? "Unknown year" : year;
  }

  function sourceText(observation: Observation): string {
    return observation.source_identifier ?? "Not reported";
  }

  function observationLabel(observation: Observation): string {
    const parts = [observation.trial_id, observation.arm_id, observation.ada_target];
    return parts.filter(Boolean).join(" · ");
  }

  // Complete context for one C4 contrast arm: count, rate, Wilson interval,
  // small flag and the flagged source-rate comparison. The contrast median and
  // difference never receive an interval of their own.
  function armContext(observation: Observation): string {
    const sourceRate = observation.source_rate_pct === null
      ? "Source rate: Not reported"
      : `Source rate: ${formatPct(observation.source_rate_pct)} (${formatNumber(observation.discrepancy_pp)} pp)`;
    return `${observation.arm_id} · ${countText(observation)} · ${formatPct(observation.rate_pct)} · 95% Wilson ${formatPct(observation.wilson_lo_pct)} – ${formatPct(observation.wilson_hi_pct)}${observation.small ? " · n < 10" : ""} · ${sourceRate} · ${observation.source_type ?? "Source not reported"}: `;
  }

  function matchesTheme() {
    themeScheme = themeMedia?.matches ? "dark" : "light";
    chartsDirty = true;
    renderCharts();
  }

  function medianGap(year: { median_pct: number | null }) {
    return year.median_pct === null;
  }

  function palette() {
    return {
      text: color("--text"),
      secondary: color("--text-secondary"),
      divider: color("--divider"),
      rate: color("--rate"),
      quantity: color("--quantity"),
      accent: color("--accent"),
      small: color("--status-muted"),
    };
  }

  // Draw the C5 median layer segments between adjacent eligible years only.
  // ECharts' registered module set has no line chart, so the segments are
  // rendered as a small SVG overlay using the chart's own pixel projection.
  // A year without a median (fewer than 10 cohorts) leaves a gap: no segment
  // is drawn across it, and non-adjacent eligible years never connect.
  function renderC5Segments(
    chart: ReturnType<typeof init>,
    years: { year: string; median_pct: number | null }[],
  ) {
    const eligible = years
      .map((year, index) => ({ index, year }))
      .filter((entry) => entry.year.median_pct !== null);
    type YearPoint = { index: number; year: { year: string; median_pct: number | null } };
    const pairs: [YearPoint, YearPoint][] = [];
    for (let index = 1; index < eligible.length; index += 1) {
      if (eligible[index].index === eligible[index - 1].index + 1) {
        pairs.push([eligible[index - 1], eligible[index]]);
      }
    }
    const lines: { x1: number; y1: number; x2: number; y2: number }[] = [];
    for (const [from, to] of pairs) {
      const a = chart.convertToPixel(
        { seriesIndex: 1 },
        [from.index, from.year.median_pct],
      );
      const b = chart.convertToPixel(
        { seriesIndex: 1 },
        [to.index, to.year.median_pct],
      );
      if (Array.isArray(a) && Array.isArray(b)) {
        lines.push({ x1: a[0], y1: a[1], x2: b[0], y2: b[1] });
      }
    }
    const node = chartNodes.get("c5-chart");
    c5OverlayWidth = node?.clientWidth ?? 0;
    c5OverlayHeight = node?.clientHeight ?? 0;
    c5SegmentLines = lines;
    c5SegmentPairs = pairs.map(([from, to]) => `${from.year.year}–${to.year.year}`);
  }

  function renderCharts() {
    if (!summary || !chartsDirty) return;
    chartsDirty = false;
    const colors = palette();
    const points = new Map<number, number>();
    summary.plot_points.ref.forEach((ref, index) => points.set(ref, summary!.plot_points.rate_pct[index]));

    const chartFor = (key: string) => {
      const node = chartNodes.get(key);
      if (!node) return null;
      let chart = charts.get(key);
      if (!chart) {
        chart = init(node, null, { renderer: "svg" });
        charts.set(key, chart);
      }
      return chart;
    };

    const c2Node = document.getElementById("c2-chart") as HTMLDivElement | null;
    let c2: ReturnType<typeof init> | null = null;
    if (!c2ChartFailed) {
      try {
        c2 = chartFor("c2-chart");
        if (c2) {
          const log = summary.panels.c2.scale === "log";
          c2.setOption(
            {
              animation: false,
              backgroundColor: "transparent",
              textStyle: { color: colors.text },
              grid: { left: 48, right: 12, top: 24, bottom: 48 },
              tooltip: { trigger: "axis" },
              xAxis: {
                type: "category",
                data: summary.panels.c2.bins.map((bin) => bin.key),
                axisLabel: { color: colors.secondary, interval: 0, rotate: 45 },
                axisLine: { lineStyle: { color: colors.divider } },
              },
              yAxis: {
                type: log ? "log" : "value",
                min: log ? 1 : 0,
                axisLabel: { color: colors.secondary },
                splitLine: { lineStyle: { color: colors.divider } },
              },
              series: [
                {
                  type: "bar",
                  data: summary.panels.c2.bins.map((bin) => ({
                    value: log && bin.cohorts === 0 ? null : bin.cohorts,
                    name: bin.key,
                  })),
                  itemStyle: { color: colors.rate },
                },
              ],
            },
            true,
          );
          if (c2Node) {
            // Stable, scoped public evidence of the exact accepted bins.
            c2Node.dataset.c2State = "ready";
            c2Node.dataset.c2Bins = JSON.stringify(
              summary.panels.c2.bins.map((bin) => ({ key: bin.key, cohorts: bin.cohorts })),
            );
            // Public geometry evidence: the exact rendered top edge and centre
            // of every drawable accepted bin at the moment of render. The
            // first-view predicate compares the visible SVG bar boxes against
            // it, so wrong positions or counts cannot pass on labels alone.
            c2Node.dataset.c2Geometry = JSON.stringify(
              c2BarPixels(c2, summary.panels.c2.bins),
            );
          }
          bindChartClick("c2-chart", (name) => toggleFacet("ada_bin", name, "panel-c2"));
        }
      } catch {
        // A chart that cannot initialise must never host hidden evidence: drop
        // the partial render and show the exact compact list instead.
        c2ChartFailed = true;
        c2FallbackVisible = true;
        if (c2) c2.dispose();
        charts.delete("c2-chart");
        if (c2Node) {
          delete c2Node.dataset.c2State;
          delete c2Node.dataset.c2Bins;
          delete c2Node.dataset.c2Geometry;
          c2Node.replaceChildren();
        }
      }
    } else if (chartNodes.has("c2-chart")) {
      c2FallbackVisible = true;
    }
    const smallRefs = new Set<number>();
    summary.plot_points.ref.forEach((ref, index) => {
      if (summary!.plot_points.small[index]) smallRefs.add(ref);
    });
    for (const facet of summary.panels.c3.facets) {
      const chart = chartFor(`c3-chart-${facet.key}`);
      if (!chart) continue;
      const rows: { value: number[]; name: string; ref: number }[] = [];
      facet.groups.forEach((group, index) => {
        for (const ref of group.observations) {
          const rate = points.get(ref);
          if (rate !== undefined) rows.push({ value: [rate, index], name: group.value, ref });
        }
      });
      const regular = rows.filter((row) => !smallRefs.has(row.ref));
      const small = rows.filter((row) => smallRefs.has(row.ref));
      const host = chartNodes.get(`c3-chart-${facet.key}`);
      if (host) {
        host.dataset.points = JSON.stringify(
          rows.map((row) => ({
            ref: row.ref,
            category: facet.groups[row.value[1]]?.value ?? "",
            rate: row.value[0],
            small: smallRefs.has(row.ref),
            symbol: smallRefs.has(row.ref) ? "triangle" : "circle",
          })),
        );
      }
      chart.setOption(
        {
          animation: false,
          backgroundColor: "transparent",
          textStyle: { color: colors.text },
          grid: { left: 8, right: 12, top: 12, bottom: 24 },
          tooltip: { trigger: "item" },
          xAxis: {
            type: "value",
            min: 0,
            max: 100,
            axisLabel: { color: colors.secondary },
            splitLine: { lineStyle: { color: colors.divider } },
          },
          yAxis: {
            type: "category",
            data: facet.groups.map((group) => groupLabel(facet, group)),
            axisLabel: { color: colors.secondary },
          },
          series: [
            {
              type: "scatter",
              name: "Cohort",
              symbol: "circle",
              symbolSize: 6,
              data: regular.map((row) => ({ value: row.value, name: row.name })),
              itemStyle: { color: colors.quantity },
            },
            {
              type: "scatter",
              name: "Small cohort (n < 10)",
              symbol: "triangle",
              symbolSize: 8,
              data: small.map((row) => ({ value: row.value, name: row.name })),
              itemStyle: { color: colors.rate },
            },
          ],
        },
        true,
      );
      const applied = chart.getOption().series as Array<{
        name?: string;
        symbol?: string;
        data?: Array<{ value?: number[] } | number[]>;
      }>;
      if (host) {
        host.dataset.series = JSON.stringify(
          applied.map((entry) => ({
            name: entry.name ?? "",
            symbol: entry.symbol ?? "",
            data: (entry.data ?? []).map((item) =>
              Array.isArray(item) ? item : (item.value ?? []),
            ),
          })),
        );
      }
      bindChartClick(`c3-chart-${facet.key}`, (name) => toggleFacet(facet.key, name, "panel-c3"));
    }

    const c4 = chartFor("c4-chart");
    if (c4) {
      // The category axis and the series data share one ordered arm key list,
      // built only from the route lists that carry accepted observations. A
      // missing route therefore contributes no category, never an empty axis.
      const routeGroups = acrossStudies();
      const arms = routeGroups.map(([arm]) => `${arm} across studies`);
      const routeRows = routeGroups
        .flatMap(([, refs], index) => refs.map((ref) => ({ arm: index, ref })))
        .filter(({ ref }) => points.get(ref) !== undefined)
        .map(({ arm, ref }) => ({
          arm,
          ref,
          rate: points.get(ref) as number,
          small: smallRefs.has(ref),
          symbol: smallRefs.has(ref) ? "triangle" : "circle",
        }));
      const series = routeGroups.flatMap((_, arm) => [
        {
          name: arms[arm],
          type: "scatter",
          symbol: "circle",
          symbolSize: 5,
          data: routeRows
            .filter((row) => row.arm === arm && !row.small)
            .map((row) => ({ value: [row.rate, row.arm], ref: row.ref })),
          itemStyle: { color: arm === 0 ? colors.rate : colors.quantity },
        },
        {
          name: arms[arm],
          type: "scatter",
          symbol: "triangle",
          symbolSize: 8,
          data: routeRows
            .filter((row) => row.arm === arm && row.small)
            .map((row) => ({ value: [row.rate, row.arm], ref: row.ref })),
          itemStyle: { color: colors.rate },
        },
      ]);
      // Semantic coordinate evidence for the rendered chart, generated from
      // the exact plotted route rows rather than re-derived independently.
      const coordinates = routeRows.map((row) => ({
        series: arms[row.arm],
        category: arms[row.arm],
        rate: row.rate,
        ref: row.ref,
        small: row.small,
        symbol: row.symbol,
      }));
      const host = chartNodes.get("c4-chart");
      if (host) {
        host.dataset.coordinates = JSON.stringify(coordinates);
        // The applied category axis, exposed separately from the data points
        // so a retained empty route tick cannot hide behind plotted rows.
        host.dataset.categories = JSON.stringify(arms);
      }
      c4.setOption(
        {
          animation: false,
          backgroundColor: "transparent",
          textStyle: { color: colors.text },
          grid: { left: 72, right: 16, top: 24, bottom: 56 },
          tooltip: { trigger: "item" },
          xAxis: {
            type: "value",
            min: 0,
            max: 100,
            name: "ADA frequency at a timepoint (%)",
            nameLocation: "middle",
            nameGap: 32,
            nameTextStyle: { color: colors.secondary, fontSize: phoneLayout ? 9 : 10 },
            axisLabel: { color: colors.secondary },
            splitLine: { lineStyle: { color: colors.divider } },
          },
          yAxis: {
            type: "category",
            data: arms,
            axisLabel: { color: colors.secondary },
          },
          series,
        },
        true,
      );
      if (host) {
        const applied = c4.getOption().series as Array<{
          name?: string;
          symbol?: string;
          data?: Array<{ value?: number[] } | number[]>;
        }>;
        host.dataset.series = JSON.stringify(
          applied.map((entry) => ({
            name: entry.name ?? "",
            symbol: entry.symbol ?? "",
            data: (entry.data ?? []).map((item) =>
              Array.isArray(item) ? item : (item.value ?? []),
            ),
          })),
        );
      }
    }

    const c4Diff = chartFor("c4-difference-chart");
    if (c4Diff) {
      // Each contrast is one full trial/INN/ADA-target tuple. Two valid groups
      // can share a trial, and their readable labels can even coincide when a
      // tuple part contains the separator, so the ECharts category is a
      // collision-free ordinal key. The readable label is presentation only.
      const diffRows = summary.panels.c4.contrasts.map((contrast, index) => ({
        key: `c4-${index}`,
        label: `${contrast.trial_id} · ${contrast.inn} · ${contrast.ada_target}`,
        trial_id: contrast.trial_id,
        inn: contrast.inn,
        ada_target: contrast.ada_target,
        difference: contrast.difference_pp,
      }));
      const diffByKey = new Map(diffRows.map((row) => [row.key, row]));
      c4Diff.setOption(
        {
          animation: false,
          backgroundColor: "transparent",
          textStyle: { color: colors.text },
          grid: {
            left: phoneLayout ? 8 : 56,
            right: phoneLayout ? 12 : 16,
            top: 24,
            bottom: 64,
          },
          tooltip: { trigger: "item" },
          xAxis: {
            type: "value",
            name: "SC minus IV difference (pp)",
            nameLocation: "middle",
            nameGap: phoneLayout ? 46 : 40,
            nameTextStyle: { color: colors.secondary, fontSize: phoneLayout ? 9 : 10 },
            axisLabel: {
              color: colors.secondary,
              hideOverlap: true,
              fontSize: phoneLayout ? 10 : 12,
              formatter: (value: number) => `${value > 0 ? "+" : ""}${value}`,
            },
            splitNumber: phoneLayout ? 3 : 5,
            splitLine: { lineStyle: { color: colors.divider } },
          },
          yAxis: {
            type: "category",
            data: diffRows.map((row) => row.key),
            axisLabel: {
              color: colors.secondary,
              interval: 0,
              width: phoneLayout ? 116 : 240,
              overflow: "break",
              lineHeight: phoneLayout ? 12 : 14,
              fontSize: phoneLayout ? 10 : 12,
              formatter: (value: string) => diffByKey.get(value)?.label ?? value,
            },
          },
          series: [
            {
              type: "scatter",
              symbolSize: 8,
              data: diffRows.map((row) => ({
                value: [row.difference, row.key],
                name: row.label,
              })),
              itemStyle: { color: colors.rate },
            },
          ],
        },
        true,
      );
      // Publish the *applied* option, not the input rows: the categories and
      // point coordinates are read back from ECharts after setOption, so a
      // regression that plots by trial id (or by a colliding label) is visible
      // here instead of only in an independent copy of the payload.
      const applied = c4Diff.getOption() as {
        yAxis?: { data?: Array<string | number> } | Array<{ data?: Array<string | number> }>;
        series?:
          | { data?: Array<{ value?: Array<string | number> } | Array<string | number>> }
          | Array<{ data?: Array<{ value?: Array<string | number> } | Array<string | number>> }>;
      };
      const axisOption = applied.yAxis;
      const axes = Array.isArray(axisOption) ? axisOption : axisOption ? [axisOption] : [];
      const categories = (axes[0]?.data ?? []).map((value) => String(value));
      const categorySet = new Set(categories);
      const seriesOption = applied.series;
      const appliedSeries = Array.isArray(seriesOption)
        ? seriesOption
        : seriesOption
          ? [seriesOption]
          : [];
      const plotted = (appliedSeries[0]?.data ?? [])
        .map((item) => {
          const value = Array.isArray(item) ? item : (item.value ?? []);
          const key = String(value[1]);
          const row = diffByKey.get(key);
          if (!row || !categorySet.has(key)) return null;
          return {
            category: key,
            label: row.label,
            trial_id: row.trial_id,
            inn: row.inn,
            ada_target: row.ada_target,
            difference: Number(value[0]),
          };
        })
        .filter((point): point is NonNullable<typeof point> => point !== null);
      const diffHost = chartNodes.get("c4-difference-chart");
      if (diffHost) {
        diffHost.dataset.differenceCategories = JSON.stringify(categories);
        diffHost.dataset.differenceCoordinates = JSON.stringify(plotted);
      }
      // The contrast categories are trials, not a filter facet. No chart
      // control maps them onto an unrelated parameter; the adjacent
      // accessible contrast table carries the data equivalent.
    }

    const c5 = chartFor("c5-chart");
    if (c5) {
      const years = summary.panels.c5.years.filter((year) => year.year !== "~missing");
      c5.setOption(
        {
          animation: false,
          backgroundColor: "transparent",
          textStyle: { color: colors.text },
          grid: { left: 64, right: 56, top: 24, bottom: 32 },
          tooltip: { trigger: "axis" },
          xAxis: {
            type: "category",
            data: years.map((year) => year.year),
            axisLabel: {
              color: colors.secondary,
              formatter: (value: string) => {
                const year = summary!.panels.c5.years.find((entry) => entry.year === value);
                return year && year.median_pct === null ? `${value}*` : value;
              },
            },
            axisLine: { lineStyle: { color: colors.divider } },
          },
          yAxis: [
            {
              type: "value",
              name: "Cohort count",
              nameLocation: "middle",
              nameGap: 40,
              nameTextStyle: { color: colors.secondary, fontSize: phoneLayout ? 9 : 12 },
              axisLabel: { color: colors.secondary },
              splitLine: { lineStyle: { color: colors.divider } },
            },
            {
              type: "value",
              min: 0,
              max: 100,
              name: "Median ADA frequency at a timepoint (%)",
              nameLocation: "middle",
              nameGap: phoneLayout ? 40 : 48,
              nameTextStyle: { color: colors.secondary, fontSize: phoneLayout ? 9 : 12 },
              axisLabel: { color: colors.secondary },
              splitLine: { show: false },
            },
          ],
          series: [
            {
              name: "Cohort count",
              type: "bar",
              data: years.map((year) => year.cohorts),
              itemStyle: { color: colors.quantity },
            },
            {
              name: "Median ADA frequency",
              type: "scatter",
              yAxisIndex: 1,
              symbolSize: 7,
              data: years.map((year, index) =>
                year.median_pct === null ? null : [index, year.median_pct],
              ),
              itemStyle: { color: colors.rate },
            },
          ],
        },
        true,
      );
      bindChartClick("c5-chart", (name) => toggleFacet("year", name, "panel-c5"));
      renderC5Segments(c5, years);
    }

    const c5Unknown = chartFor("c5-unknown-chart");
    if (c5Unknown) {
      const unknown = summary.panels.c5.years.filter((year) => year.year === "~missing");
      c5Unknown.setOption(
        {
          animation: false,
          backgroundColor: "transparent",
          textStyle: { color: colors.text },
          grid: { left: 48, right: 16, top: 24, bottom: 32 },
          tooltip: { trigger: "axis" },
          xAxis: {
            type: "category",
            data: ["Unknown year"],
            axisLabel: { color: colors.secondary },
            axisLine: { lineStyle: { color: colors.divider } },
          },
          yAxis: { type: "value", axisLabel: { color: colors.secondary } },
          series: [
            {
              type: "bar",
              data: unknown.map((year) => year.cohorts),
              itemStyle: { color: colors.quantity },
            },
          ],
        },
        true,
      );
      bindChartClick("c5-unknown-chart", () => toggleFacet("year", "~missing", "panel-c5"));
    }
  }

  function updateSectionCue() {
    const node = sectionNav;
    if (!node) return;
    const overflowing = node.scrollWidth > node.clientWidth + 1;
    const atEnd = node.scrollLeft + node.clientWidth >= node.scrollWidth - 1;
    node.dataset.overflowing = overflowing && !atEnd ? "true" : "false";
    sectionOverflowing = overflowing && !atEnd && node.clientWidth < 768;
  }

  function onResize() {
    phoneLayout = window.matchMedia("(max-width: 767px)").matches;
    updateSectionCue();
    chartsDirty = true;
    renderCharts();
  }

  // The hint is exactly the canonical difference between the draft form and the
  // committed URL query; defaults and emptied controls canonicalise away.
  $: formDiffers =
    summary !== null && canonicalSearch(form) !== committedSearch();

  onMount(() => {
    themeMedia = window.matchMedia("(prefers-color-scheme: dark)");
    themeScheme = themeMedia.matches ? "dark" : "light";
    phoneLayout = window.matchMedia("(max-width: 767px)").matches;
    updateSectionCue();
    themeMedia.addEventListener("change", matchesTheme);
    window.addEventListener("popstate", onPopState);
    window.addEventListener("resize", onResize);
    const initial = queryFromUrl();
    syncForm(initial);
    void loadSummary(initialQuery(), false, undefined);
    return () => {
      themeMedia?.removeEventListener("change", matchesTheme);
      window.removeEventListener("popstate", onPopState);
      window.removeEventListener("resize", onResize);
      summaryController?.abort();
      detailController?.abort();
      for (const chart of charts.values()) chart.dispose();
      charts.clear();
    };
  });

  afterUpdate(() => {
    if (summary) renderCharts();
  });
</script>

{#snippet filterFields()}
  <div class="filter-grid">
    {#each FACETS as facet}
      <label class="filter-field" for={`filter-${facet}`}>
        <span>{PARAM_LABELS[facet]}</span>
        <select id={`filter-${facet}`} bind:value={form[facet]} on:keydown={onFilterKey}>
          <option value="">All</option>
          {#each summary?.vocabulary[facet] ?? [] as value}
            <option value={value}>{value === "~missing" ? (facet === "year" ? "Unknown year" : "Not reported") : value}</option>
          {/each}
        </select>
      </label>
    {/each}
    <label class="filter-field" for="filter-ada-bin">
      <span>ADA frequency class</span>
      <select id="filter-ada-bin" bind:value={form.ada_bin} on:keydown={onFilterKey}>
        <option value="">All</option>
        {#each ADA_BINS as key}
          <option value={key}>{key}</option>
        {/each}
      </select>
    </label>
    <label class="filter-field" for="filter-has-assay">
      <span>Assay description</span>
      <select id="filter-has-assay" bind:value={form.has_assay} on:keydown={onFilterKey}>
        <option value="">All</option>
        <option value="1">Has description</option>
        <option value="0">No description</option>
      </select>
    </label>
    <label class="filter-field" for="filter-scale">
      <span>Count axis</span>
      <select id="filter-scale" bind:value={form.scale} on:keydown={onFilterKey}>
        <option value="linear">Linear</option>
        <option value="log">Logarithmic</option>
      </select>
    </label>
    <label class="filter-check" for="filter-baseline">
      <input id="filter-baseline" type="checkbox" checked={form.baseline === "1"} on:change={(event) => (form.baseline = event.currentTarget.checked ? "1" : "0")} />
      <span>Therapeutic-naive baseline</span>
    </label>
    <label class="filter-check" for="filter-hide-small">
      <input id="filter-hide-small" type="checkbox" checked={form.hide_small === "1"} on:change={(event) => (form.hide_small = event.currentTarget.checked ? "1" : "0")} />
      <span>Hide small cohorts</span>
    </label>
    <div class="filter-submit">
      <button type="submit" id="apply-overview-filters">Apply filters</button>
      <p id="filters-pending-change" class="filters-pending-change" role="status">{formDiffers ? "Changes not applied" : ""}</p>
    </div>
  </div>
{/snippet}

{#snippet newTabCue()}<span class="visually-hidden"> (opens in a new tab)</span><svg class="new-tab-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /></svg>{/snippet}

<section id="overview" aria-label="Overview" data-scheme={themeScheme}>
  <div class="overview-heading">
    <p id="overview-rule">Highest reported value per cohort (IDC rule). Displayed maximum is count-derived.</p>
  </div>

  {#if phase === "loading"}
    <p id="loading-overview" role="status">Loading overview</p>
  {:else if phase === "unavailable"}
    <div id="overview-unavailable" role="alert" tabindex="-1">
      <p>Overview unavailable</p>
      <p>The overview could not be loaded. The requested address was kept.</p>
      <p class="recovery-links">
        <button type="button" id="summary-retry" on:click={retrySummary}>Retry</button>
        <a href="/cohorts" id="unavailable-cohort-link">Open the cohort table</a>
        <a href="https://codeload.github.com/Immunogenicity-Database-Collaborative/IDC-DB/zip/f5a381206c37585b1fd2f120d9b188c86360534a" id="unavailable-download-link">Pinned IDC archive download</a>
      </p>
    </div>
  {:else if phase === "invalid"}
    <div id="invalid-filters" role="alert" tabindex="-1">
      <p>Invalid overview filters</p>
      <ul id="invalid-field-list">
        {#each invalidFields as field}
          <li>{field}</li>
        {/each}
      </ul>
      <p class="recovery-links">
        <button type="button" id="invalid-retry" on:click={resetOverview}>Reset filters</button>
        <a href="/overview" id="invalid-reset-link">Overview without filters</a>
      </p>
    </div>
  {:else if phase === "updated"}
    <div id="dataset-updated" role="alert">
      <p>Daten aktualisiert – bitte neu laden</p>
      <p>The dataset changed after this view was opened. Reload the current address to continue with the new dataset.</p>
      <p class="recovery-links"><a href={window.location.pathname + window.location.search + window.location.hash} id="reload-overview" on:click={reloadPage}>Reload overview</a></p>
    </div>
  {:else if phase === "empty"}
    <p id="overview-empty" role="status">No matching exposed cohorts</p>
    <p><a href="/overview" id="empty-reset" on:click={resetOverview}>Reset filters</a></p>
  {/if}

  <div id="overview-sections-bar">
    <nav
      id="overview-sections"
      aria-label="Overview sections"
      bind:this={sectionNav}
      on:scroll={updateSectionCue}
    >
      {#each SECTIONS as section}
        <a
          href={`#${section.id}`}
          on:click={(event) => onSectionLink(event, section.id)}
          on:focus={(event) => event.currentTarget.scrollIntoView({ block: "nearest", inline: "nearest" })}
        >{section.label}</a>
      {/each}
    </nav>
    <span id="section-scroll-cue" aria-hidden="true" class:visible={sectionOverflowing}>More sections →</span>
  </div>

  {#if summary}
    <details id="phone-filters" class="phone-filters" open={!phoneLayout || filtersOpen} on:toggle={onFilterToggle}>
      <summary id="phone-filters-summary">Filters ({summary.panels.c7.chips.length} active)</summary>
      <form id="overview-filters" aria-label="Overview filters" on:submit={applyFilters}>{@render filterFields()}</form>
    </details>

    {#if summary.panels.c7.exploratory}
      <p id="exploratory-banner" role="status">Exploratory: many comparisons, not adjusted</p>
    {/if}
    <div id="overview-active-filters" class="active-filters" role="group" tabindex="-1" aria-labelledby="active-filters-label">
      <h3 id="active-filters-label">Active filters</h3>
      {#if summary.panels.c7.chips.length}
        <ul id="filter-chips" aria-label="Active filters">
          {#each summary.panels.c7.chips as chip}
            <li>
              <span>{chip.label}</span>
              <button type="button" class="chip-remove" aria-label={`Remove ${chip.label}`} on:click={() => removeChip(chip)}>Remove</button>
            </li>
          {/each}
        </ul>
      {:else}
        <p id="no-active-filters">No active filters</p>
      {/if}
    </div>
    <p><a href="/overview" id="reset-overview" on:click={resetOverview}>Reset</a></p>

    {#if phase === "ready"}
      <div id="overview-content">
        <section id="panel-c1" class="panel" aria-labelledby="panel-c1-title">
          <h2 id="panel-c1-title" tabindex="-1">C1. Scope</h2>
          <p class="tier">descriptive across products</p>
          <dl class="kpis">
            <div><dt>Trials</dt><dd id="kpi-trials">{summary.panels.c1.trials}</dd></div>
            <div><dt>Assessed INNs</dt><dd id="kpi-inns">{summary.panels.c1.inns}</dd></div>
            <div><dt>Cohorts</dt><dd id="kpi-cohorts">{summary.panels.c1.cohorts}</dd></div>
            <div><dt>ADA denominators (sum of n, not unique patients)</dt><dd id="kpi-patients">{summary.panels.c1.patients_analyzed}</dd></div>
            <div><dt>Assay description reported</dt><dd id="kpi-assay">{shareText(summary.panels.c1.assay_description)}</dd></div>
            <div><dt>NAb data reported</dt><dd id="kpi-nab">{shareText(summary.panels.c1.nab_data)}</dd></div>
          </dl>
          <details class="why"><summary>Why this view? — C1 Scope</summary><p>{WHY.c1} {#each WHY_REFS.c1 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c2" class="panel" aria-labelledby="panel-c2-title">
          <h2 id="panel-c2-title" tabindex="-1">C2. ADA distribution</h2>
          <p class="tier">descriptive across products</p>
          <p>ADA frequency at a timepoint. Zero-positive cohorts: <span id="c2-zero-positive">{summary.panels.c2.zero_positive}</span></p>
          {#if !c2ChartFailed}
            <div class="chart" id="c2-chart" use:chartHost role="img" aria-label="ADA frequency distribution by class"></div>
          {/if}
          {#if c2FallbackVisible}
            <ul id="c2-fallback" class="chart-fallback" aria-label="ADA frequency class cohort counts">
              {#each summary.panels.c2.bins as bin}
                <li data-c2-bin={bin.key} data-c2-count={bin.cohorts}>{bin.key}: {bin.cohorts} cohorts</li>
              {/each}
            </ul>
          {/if}
          <details class="chart-data" id="c2-data" bind:open={c2DataOpen}>
            <summary>View C2 ADA frequency class data</summary>
            {#if c2DataOpen}
              <table id="c2-table">
                <caption>ADA frequency classes, cohort counts and small cohorts</caption>
                <thead><tr><th scope="col">Class</th><th scope="col">Cohorts</th><th scope="col">Small cohorts (n &lt; 10)</th><th scope="col">Filter</th></tr></thead>
                <tbody>
                  {#each summary.panels.c2.bins as bin}
                    <tr><th scope="row">{bin.key}</th><td>{bin.cohorts}</td><td>{bin.small_cohorts}</td><td><button type="button" class="chart-action" aria-label={`${actionLabel("ada_bin", bin.key)} ADA frequency class ${bin.key}`} on:click={() => toggleFacet("ada_bin", bin.key, "panel-c2")}>{actionLabel("ada_bin", bin.key)}</button></td></tr>
                  {/each}
                </tbody>
              </table>
            {/if}
          </details>
          <details class="why"><summary>Why this view? — C2 ADA distribution</summary><p>{WHY.c2} {#each WHY_REFS.c2 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c3" class="panel" aria-labelledby="panel-c3-title">
          <h2 id="panel-c3-title" tabindex="-1">C3. Context</h2>
          <p class="tier">descriptive across products</p>
          <p class="caveat">Differences in assay methods preclude meaningful comparisons across products. Attributed to FDA draft labeling guidance <a href="/about/methods#ref-5">[5]</a>.</p>
          {#each summary.panels.c3.facets as facet}
            <h3 id={`c3-${facet.key}-title`}>{CONTEXT_LABELS[facet.key]}</h3>
            <details class="why"><summary>Why this view? — C3 Context: {CONTEXT_LABELS[facet.key]}</summary><p>{WHY.c3} {#each WHY_REFS.c3 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
            {#if facet.spelling_variants.length}
              <p class="spelling-note">Spelling variants retained as distinct categories: {facet.spelling_variants.map((pair) => pair.join(" / ")).join("; ")}</p>
            {/if}
            <div class="chart" id={`c3-chart-${facet.key}`} use:chartHost role="img" aria-label={`${CONTEXT_LABELS[facet.key]} rate distribution`}></div>
            <details class="chart-data" id={`c3-${facet.key}-data`} open={c3DataOpen[facet.key] ?? false} on:toggle={(event) => (c3DataOpen = { ...c3DataOpen, [facet.key]: event.currentTarget.open })}>
              <summary>View C3 {CONTEXT_LABELS[facet.key]} data</summary>
              {#if c3DataOpen[facet.key] ?? false}
            <div class="detail-scope-status">
              {#if detailsPhase === "ready"}
                <p id={`c3-${facet.key}-status`} role="status">{CONTEXT_LABELS[facet.key]} observation details ready.</p>
              {:else if detailsPhase === "loading"}
                <p id={`c3-${facet.key}-status`} role="status">Loading {CONTEXT_LABELS[facet.key]} observation details</p>
              {:else if detailsPhase === "unavailable"}
                <div id={`c3-${facet.key}-unavailable`} role="alert">
                  <p>{CONTEXT_LABELS[facet.key]} observation details unavailable</p>
                  <button type="button" id={`c3-${facet.key}-retry`} on:click={retryDetails}>Retry observations</button>
                </div>
              {:else if detailsPhase === "updated"}
                <div id={`c3-${facet.key}-updated`} role="alert">
                  <p>The observation data belongs to another dataset version.</p>
                  <a href={window.location.pathname + window.location.search} id={`c3-${facet.key}-reload`} on:click={reloadPage}>Reload overview</a>
                </div>
              {/if}
            </div>
            <table id={`c3-table-${facet.key}`}>
              <caption>{CONTEXT_LABELS[facet.key]} categories and cohort counts</caption>
              <thead><tr><th scope="col">Category</th><th scope="col">Cohorts</th><th scope="col">Observations</th><th scope="col">ADA frequency detail</th><th scope="col">Filter</th></tr></thead>
              <tbody>
                {#each facet.groups as group}
                  <tr><th scope="row">{groupLabel(facet, group)}</th><td>{group.cohorts}</td><td>{group.observations.length}</td><td>{#if detailsPhase === "ready"}<details class="group-details"><summary>{groupLabel(facet, group)} observation details</summary><ul>{#each observationsFor(group.observations) as observation}<li data-ref={observation.source_index}>{observationLabel(observation)}: {countText(observation)} ({formatPct(observation.rate_pct)}, 95% Wilson {formatPct(observation.wilson_lo_pct)} – {formatPct(observation.wilson_hi_pct)}){observation.small ? " · small cohort (n < 10)" : ""} · Source rate: {observation.source_rate_pct === null ? "Not reported" : `${formatPct(observation.source_rate_pct)} (${formatNumber(observation.discrepancy_pp)} pp)`} · {observation.source_type ?? "Source not reported"}: {#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer">{sourceText(observation)}{@render newTabCue()}</a>{:else}{sourceText(observation)}{/if}</li>{/each}</ul></details>{:else}<div class="c3-rate-values"><p>ADA frequency per cohort (load details for x/n):</p><ul>{#each groupRates(group.observations) as point}<li data-ref={point.ref}>#{point.ref}: {formatPct(point.rate)}{point.small ? " · small cohort (n < 10)" : ""}</li>{/each}</ul></div>{/if}</td><td><button type="button" class="chart-action" aria-label={`${actionLabel(facet.key, group.value)} ${CONTEXT_LABELS[facet.key]} ${groupLabel(facet, group)}`} on:click={() => toggleFacet(facet.key, group.value, "panel-c3")}>{actionLabel(facet.key, group.value)}</button></td></tr>
                {/each}
              </tbody>
            </table>
              {/if}
            </details>
          {/each}
        </section>

        <section id="panel-c4" class="panel" aria-labelledby="panel-c4-title">
          <h2 id="panel-c4-title" tabindex="-1">C4. Within trial vs across studies</h2>
          <p class="tier">within-trial contrast · descriptive across products</p>
          <p id="c4-totals">{summary.panels.c4.matched_trials} matching trials, {summary.panels.c4.matched_inns} matching INNs, {summary.panels.c4.excluded_conflicting_arms} excluded conflicting arms.</p>
          <div class="c4-side" data-c4-side="across-studies">
            <p class="tier">descriptive across products</p>
            <p class="caveat">Differences in assay methods preclude meaningful comparisons across products. Attributed to FDA draft labeling guidance <a href="/about/methods#ref-5">[5]</a>.</p>
          </div>
          <div class="c4-side" data-c4-side="within-trial">
            <p class="tier">within-trial contrast</p>
            <p class="caveat">Differences in assay methods preclude meaningful comparisons across products. Attributed to FDA draft labeling guidance <a href="/about/methods#ref-5">[5]</a>. Arms can differ in dose and schedule; the comparison does not imply causation.</p>
          </div>
          {#if acrossStudies().length}
            <div class="chart" id="c4-chart" use:chartHost role="img" aria-label={c4ChartAriaLabel()}></div>
            <p class="chart-key" id="c4-shape-key">
              <span class="chart-key-item"><svg class="key-triangle" aria-hidden="true" focusable="false" viewBox="0 0 12 11"><path d="M6 1 11 10 1 10Z" /></svg> Small cohort (n &lt; 10)</span>
              <span class="chart-key-item"><svg class="key-circle" aria-hidden="true" focusable="false" viewBox="0 0 12 12"><circle cx="6" cy="6" r="5" /></svg> Other cohort</span>
            </p>
            {#if c4MissingRouteText()}
              <p id="c4-across-missing-route">{c4MissingRouteText()}</p>
            {/if}
          {:else}
            <p id="c4-across-empty">No eligible Subcutaneous or Intravenous cohorts match the current filters.</p>
          {/if}
          {#if summary.panels.c4.contrasts.length}
            <div class="chart" id="c4-difference-chart" use:chartHost role="img" style={`height: ${c4DiffChartHeight()}px`} aria-label="Within-trial SC minus IV median differences in percentage points"></div>
          {:else}
            <div id="c4-contrast-empty" class="c4-contrast-empty">
              <h3 id="c4-contrast-empty-title">Within-trial contrast</h3>
              <p id="c4-no-contrasts">No eligible within-trial contrasts. {c4ContrastEmptyReason()}</p>
            </div>
          {/if}
          {#if acrossStudies().length}
          <details class="chart-data" id="c4-across-data" bind:open={c4AcrossOpen}>
            <summary>View C4 across-studies SC and IV data</summary>
            {#if c4AcrossOpen}
          <div class="detail-scope-status">
            {#if detailsPhase === "ready"}
              <p id="c4-across-status" role="status">Across-studies SC and IV observation details ready.</p>
            {:else if detailsPhase === "loading"}
              <p id="c4-across-status" role="status">Loading across-studies observation details</p>
            {:else if detailsPhase === "unavailable"}
              <div id="c4-across-unavailable" role="alert">
                <p>Across-studies observation details unavailable</p>
                <button type="button" id="c4-across-retry" on:click={retryDetails}>Retry observations</button>
              </div>
            {:else if detailsPhase === "updated"}
              <div id="c4-across-updated" role="alert">
                <p>The observation data belongs to another dataset version.</p>
                <a href={window.location.pathname + window.location.search} id="c4-across-reload" on:click={reloadPage}>Reload overview</a>
              </div>
            {/if}
          </div>
          {#if detailsPhase !== "ready"}
            <table id="c4-across-studies-summary-table">
              <caption>Across-studies SC and IV summary rates; counts, intervals and sources load with observations</caption>
              <thead><tr><th scope="col">Arm</th><th scope="col">Cohort reference</th><th scope="col">ADA frequency</th><th scope="col">Small cohort</th></tr></thead>
              <tbody>
                {#each c4SummaryRows() as row}
                  <tr><th scope="row">{row.arm}</th><td>{row.ref}</td><td>{formatPct(row.rate)}</td><td>{row.small ? "n < 10" : ""}</td></tr>
                {/each}
              </tbody>
            </table>
          {/if}
          {#if detailsPhase === "ready"}
            <table id="c4-across-studies-table">
              <caption>Across-studies SC and IV observations</caption>
              <thead><tr><th scope="col">Arm</th><th scope="col">Cohort</th><th scope="col">x/n</th><th scope="col">ADA frequency</th><th scope="col">95% Wilson</th><th scope="col">Source rate comparison</th><th scope="col">Small cohort</th><th scope="col">Source type</th><th scope="col">Source</th></tr></thead>
              <tbody>
                {#each acrossStudies() as [arm, refs]}
                  {#each observationsFor(refs) as observation}
                    <tr><th scope="row">{arm}</th><td>{observationLabel(observation)}</td><td>{countText(observation)}</td><td>{formatPct(observation.rate_pct)}</td><td>{formatPct(observation.wilson_lo_pct)} – {formatPct(observation.wilson_hi_pct)}</td><td>{observation.source_rate_pct === null ? "Not reported" : `${formatPct(observation.source_rate_pct)} (${formatNumber(observation.discrepancy_pp)} pp)`}</td><td>{observation.small ? "n < 10" : ""}</td><td>{observation.source_type ?? "Not reported"}</td><td>{#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer">{sourceText(observation)}{@render newTabCue()}</a>{:else}{sourceText(observation)}{/if}</td></tr>
                  {/each}
                {/each}
              </tbody>
            </table>
          {/if}
            {/if}
          </details>
          {/if}
          {#if summary.panels.c4.contrasts.length}
          <details class="chart-data" id="c4-contrasts-data" bind:open={c4ContrastOpen}>
            <summary>View C4 within-trial contrast data</summary>
            {#if c4ContrastOpen}
          <div class="detail-scope-status">
            {#if detailsPhase === "ready"}
              <p id="c4-contrast-status" role="status">Within-trial contrast observation details ready.</p>
            {:else if detailsPhase === "loading"}
              <p id="c4-contrast-status" role="status">Loading within-trial contrast observation details</p>
            {:else if detailsPhase === "unavailable"}
              <div id="c4-contrast-unavailable" role="alert">
                <p>Within-trial contrast observation details unavailable</p>
                <button type="button" id="c4-contrast-retry" on:click={retryDetails}>Retry observations</button>
              </div>
            {:else if detailsPhase === "updated"}
              <div id="c4-contrast-updated" role="alert">
                <p>The observation data belongs to another dataset version.</p>
                <a href={window.location.pathname + window.location.search} id="c4-contrast-reload" on:click={reloadPage}>Reload overview</a>
              </div>
            {/if}
          </div>
            <table id="c4-contrasts-table">
              <caption>Within-trial SC minus IV median differences in percentage points</caption>
              <thead><tr><th scope="col">Trial</th><th scope="col">INN</th><th scope="col">ADA target</th><th scope="col">SC arms</th><th scope="col">IV arms</th><th scope="col">SC median</th><th scope="col">IV median</th><th scope="col">Difference (pp)</th><th scope="col">Group note</th></tr></thead>
              <tbody>
                {#each summary.panels.c4.contrasts as contrast}
                  <tr data-trial={contrast.trial_id} data-inn={contrast.inn} data-ada-target={contrast.ada_target}><th scope="row">{contrast.trial_id}</th><td>{#if therapeuticLinks[contrast.inn]}<a class="inn-evidence-link" href={therapeuticLinks[contrast.inn]} aria-label={`${contrast.inn} — therapeutic evidence`}>{contrast.inn}</a>{:else}{contrast.inn}{/if}</td><td>{contrast.ada_target}</td><td>{#if detailsPhase === "ready"}{#each observationsFor(contrast.sc) as observation}<div>{armContext(observation)}{#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer">{sourceText(observation)}{@render newTabCue()}</a>{:else}{sourceText(observation)}{/if}</div>{/each}{/if}</td><td>{#if detailsPhase === "ready"}{#each observationsFor(contrast.iv) as observation}<div>{armContext(observation)}{#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer">{sourceText(observation)}{@render newTabCue()}</a>{:else}{sourceText(observation)}{/if}</div>{/each}{/if}</td><td>{formatPct(contrast.sc_median_pct)}</td><td>{formatPct(contrast.iv_median_pct)}</td><td>{formatNumber(contrast.difference_pp)}</td><td class="c4-group-note">{#if contrast.all_small}<span class="small-group-label">Small cohorts (all arms n &lt; 10)</span>{:else}<span class="not-small-group">Not all arms below 10 patients</span>{/if}</td></tr>
                {/each}
              </tbody>
            </table>
            {/if}
          </details>
          {/if}
          <details class="why"><summary>Why this view? — C4 Within trial vs across studies</summary><p>{WHY.c4} {#each WHY_REFS.c4 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c5" class="panel" aria-labelledby="panel-c5-title">
          <h2 id="panel-c5-title" tabindex="-1">C5. Trial start year</h2>
          <p class="tier">descriptive across products</p>
          <p class="caveat">Newer drug-tolerant assays can detect more ADA; changes over calendar time may reflect measurement changes, not a clinical trend.</p>
          <div class="chart-overlay-wrap">
            <div class="chart" id="c5-chart" use:chartHost role="img" aria-label="Cohort counts and median rates by trial start year"></div>
            <svg class="chart-overlay" width={c5OverlayWidth} height={c5OverlayHeight} data-segments={c5SegmentPairs.join(",")} aria-hidden="true">
              {#each c5SegmentLines as line}
                <line x1={line.x1} y1={line.y1} x2={line.x2} y2={line.y2}></line>
              {/each}
            </svg>
          </div>
          <p class="chart-key" id="c5-series-key">
            <span class="chart-key-item"><span class="key-bar" aria-hidden="true"></span> Cohort count (bars, left axis)</span>
            <span class="chart-key-item"><span class="key-dot" aria-hidden="true"></span> Median ADA frequency (points, right axis)</span>
          </p>
          <p id="c5-sparse-note" class="sparse-note">* Too few cohorts: years with fewer than 10 cohorts have no median point.</p>
          <h3>Unknown year (separate from the time axis)</h3>
          <div class="chart" id="c5-unknown-chart" use:chartHost role="img" aria-label="Cohort counts with an unknown trial start year"></div>
          <details class="chart-data" id="c5-data" bind:open={c5DataOpen}>
            <summary>View C5 trial start year data</summary>
            {#if c5DataOpen}
          <table id="c5-table">
            <caption>Cohort counts, cohort frequency distribution and median ADA frequency by trial start year</caption>
            <thead><tr><th scope="col">Trial start year</th><th scope="col">Cohorts</th><th scope="col">Median ADA frequency</th><th scope="col">Note</th><th scope="col">Cohort ADA frequencies</th><th scope="col">Filter</th></tr></thead>
            <tbody>
              {#each summary.panels.c5.years as year}
                <tr data-year={year.year}>
                  <th scope="row">{yearLabel(year.year)}</th>
                  <td>{year.cohorts}</td>
                  <td>{medianGap(year) ? "Not available" : formatPct(year.median_pct)}</td>
                  <td>{medianGap(year) && year.year !== "~missing" ? "Too few cohorts" : ""}</td>
                  <td>
                    <details class="c5-year-details" id={`c5-year-${year.year}-details`} data-year={year.year} open={c5YearOpen[year.year] ?? false} on:toggle={(event) => toggleC5Year(year.year, event.currentTarget.open)}>
                      <summary>{yearLabel(year.year)} cohort ADA frequencies</summary>
                      {#if c5YearOpen[year.year] ?? false}
                        <div class="detail-scope-status">
                          {#if detailsPhase === "ready"}
                            <p id={`c5-year-${year.year}-status`} role="status">{yearLabel(year.year)} observation details ready.</p>
                          {:else if detailsPhase === "loading"}
                            <p id={`c5-year-${year.year}-status`} role="status">Loading {yearLabel(year.year)} observation details</p>
                          {:else if detailsPhase === "unavailable"}
                            <div id={`c5-year-${year.year}-unavailable`} role="alert">
                              <p>{yearLabel(year.year)} observation details unavailable</p>
                              <button type="button" id={`c5-year-${year.year}-retry`} on:click={retryDetails}>Retry observations</button>
                            </div>
                          {:else if detailsPhase === "updated"}
                            <div id={`c5-year-${year.year}-updated`} role="alert">
                              <p>The observation data belongs to another dataset version.</p>
                              <a href={window.location.pathname + window.location.search} id={`c5-year-${year.year}-reload`} on:click={reloadPage}>Reload overview</a>
                            </div>
                          {/if}
                        </div>
                        {#if detailsPhase === "ready"}
                          <ul class="c5-rate-values">{#each observationsFor(year.observations) as observation}<li data-ref={observation.source_index}>{observationLabel(observation)}: {countText(observation)} ({formatPct(observation.rate_pct)}, 95% Wilson {formatPct(observation.wilson_lo_pct)} – {formatPct(observation.wilson_hi_pct)}){observation.small ? " · small cohort (n < 10)" : ""}{#if observation.source_rate_pct !== null} · Source-reported ADA frequency: {formatPct(observation.source_rate_pct)} ({formatNumber(observation.discrepancy_pp)} pp){/if} · {observation.source_type ?? "Source not reported"}: {#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer">{sourceText(observation)}{@render newTabCue()}</a>{:else}{sourceText(observation)}{/if}</li>{/each}</ul>
                        {:else}
                          <p class="c5-plot-note">
                            {#if detailsPhase === "loading"}
                              Plotted cohort coordinates while observation details load; x/n, intervals and sources follow with those details.
                            {:else if detailsPhase === "unavailable"}
                              Plotted cohort coordinates; the observation details are unavailable.
                            {:else if detailsPhase === "updated"}
                              Plotted cohort coordinates; the observation details belong to another dataset version.
                            {:else}
                              Plotted cohort coordinates; x/n, intervals and sources appear with the observation details.
                            {/if}
                          </p>
                          <ul class="c5-rate-values">{#each groupRates(year.observations) as point}<li data-ref={point.ref}>#{point.ref}: {formatPct(point.rate)}{point.small ? " · small cohort (n < 10)" : ""}</li>{/each}</ul>
                        {/if}
                      {/if}
                    </details>
                  </td>
                  <td><button type="button" class="chart-action" aria-label={`${actionLabel("year", year.year)} trial start year ${yearLabel(year.year)}`} on:click={() => toggleFacet("year", year.year, "panel-c5")}>{actionLabel("year", year.year)}</button></td>
                </tr>
              {/each}
            </tbody>
          </table>
            {/if}
          </details>
          <details class="why"><summary>Why this view? — C5 Trial start year</summary><p>{WHY.c5} {#each WHY_REFS.c5 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c6" class="panel" aria-labelledby="panel-c6-title">
          <h2 id="panel-c6-title" tabindex="-1">C6. Data gaps</h2>
          <p class="tier">descriptive across products</p>
          <table id="c6-table">
            <caption>Reporting completeness over the selected exposed cohorts</caption>
            <thead><tr><th scope="col">Field</th><th scope="col">Available share</th><th scope="col">States</th></tr></thead>
            <tbody>
              {#each summary.panels.c6.completeness as field}
                <tr><th scope="row">{GAP_LABELS[field.key] ?? field.key}</th><td>{shareText(field.share)}</td><td>{field.states.map((state) => `${STATE_LABELS[state.key] ?? state.key}: ${state.cohorts}`).join(" · ")}</td></tr>
              {/each}
            </tbody>
          </table>
          <h3>Source rows before timepoint selection</h3>
          <p class="scope-note">Diagnostic totals count source rows, not cohorts; buckets may overlap.</p>
          <dl id="c6-source-rows">
            {#each Object.entries(summary.panels.c6.source_rows) as [key, value]}
              <div><dt>{SOURCE_ROWS[key] ?? key}</dt><dd>{value}</dd></div>
            {/each}
          </dl>
          <div id="c6-limitations" class="scope-note">
            <h3>Not captured in this dataset</h3>
            <ul>
              <li>Structured numeric assay sensitivity, tolerance and cut-point information (free text may exist).</li>
              <li>Drug concentrations.</li>
              <li>Patient-level persistence.</li>
              <li>HLA type.</li>
              <li>Product quality attributes.</li>
            </ul>
          </div>
          <details class="why"><summary>Why this view? — C6 Data gaps</summary><p>{WHY.c6} {#each WHY_REFS.c6 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c7" class="panel" aria-labelledby="panel-c7-title">
          <h2 id="panel-c7-title" tabindex="-1">C7. Linked filtering</h2>
          <p class="tier">exploratory</p>
          <p id="c7-summary">{summary.panels.c7.exploratory ? "Exploratory: many comparisons, not adjusted" : "No filters applied"}</p>
          <p>{summary.panels.c7.chips.length} active filters; <a href="/overview" id="c7-reset" on:click={resetOverview}>Reset</a></p>
          {#if summary.panels.c7.baseline}
            <p id="baseline-count">Therapeutic-naive baseline: {summary.panels.c7.baseline.cohorts} cohorts (kept separate)</p>
          {/if}
          <details class="why"><summary>Why this view? — C7 Linked filters</summary><p>{WHY.c7} {#each WHY_REFS.c7 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-details" class="panel" aria-labelledby="panel-details-title">
          <h2 id="panel-details-title">Cohort observations</h2>
          {#if detailsPhase === "loading"}
            <p id="loading-observations" role="status">Loading observations</p>
          {:else if detailsPhase === "unavailable"}
            <div id="observations-unavailable" role="alert">
              <p>Observations unavailable</p>
              <p>{detailsError}</p>
              <button type="button" id="observations-retry" on:click={retryDetails}>Retry observations</button>
            </div>
          {:else if detailsPhase === "updated"}
            <div id="detail-dataset-updated" role="alert">
              <p>Daten aktualisiert – bitte neu laden</p>
              <p>The observation data belongs to another dataset version.</p>
              <a href={window.location.pathname + window.location.search} id="reload-details" on:click={reloadPage}>Reload overview</a>
            </div>
          {:else if detailsPhase === "ready" && summary.panels.c7.baseline}
            <h3>Therapeutic-naive baseline</h3>
            <p>Naive cohorts are kept separate and never merged into exposed values.</p>
            <details class="chart-data" id="baseline-data" bind:open={baselineDataOpen}>
              <summary>View therapeutic-naive baseline data</summary>
              {#if baselineDataOpen}
            <table id="baseline-table">
              <caption>Therapeutic-naive baseline observations</caption>
              <thead><tr><th scope="col">Cohort</th><th scope="col">x/n</th><th scope="col">ADA frequency</th><th scope="col">95% Wilson interval</th><th scope="col">Source-reported ADA frequency</th><th scope="col">Source type</th><th scope="col">Source</th></tr></thead>
              <tbody>
                {#each observationsFor(summary.panels.c7.baseline.observations) as observation}
                  <tr><th scope="row">{observationLabel(observation)}</th><td>{countText(observation)}</td><td>{formatPct(observation.rate_pct)}</td><td>{formatPct(observation.wilson_lo_pct)} – {formatPct(observation.wilson_hi_pct)}</td><td>{observation.source_rate_pct === null ? "Not reported" : `${formatPct(observation.source_rate_pct)} (${formatNumber(observation.discrepancy_pp)} pp)`}</td><td>{observation.source_type ?? "Not reported"}</td><td>{#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer">{sourceText(observation)}{@render newTabCue()}</a>{:else}{sourceText(observation)}{/if}</td></tr>
                {/each}
              </tbody>
            </table>
              {/if}
            </details>
          {/if}

          {#if detailsPhase === "ready"}
            <h3 id="observations-heading">Exposed cohort details</h3>
            <p id="observations-page-status" role="status" tabindex="-1">Showing cohorts {pageFirst}–{pageLast} of {pageTotal}. Page {observationPage} of {pageCount}.</p>
            {#if pageCount > 1}
              <nav id="observations-pager" aria-label="Cohort observation pages">
                <button type="button" id="observations-prev" disabled={observationPage === 1} on:click={() => changeObservationPage(-1)}>Previous cohorts</button>
                <button type="button" id="observations-next" disabled={observationPage === pageCount} on:click={() => changeObservationPage(1)}>Next cohorts</button>
              </nav>
            {/if}
            <table id="observations-table">
              <caption>Selected exposed observations for the current view</caption>
              <thead><tr><th scope="col">Cohort</th><th scope="col">x/n</th><th scope="col">ADA frequency</th><th scope="col">95% Wilson interval</th><th scope="col">Source-reported ADA frequency</th><th scope="col">Small cohort</th><th scope="col">Source</th></tr></thead>
              <tbody>
                {#each pagedObservations as observation}
                  <tr class:small={observation.small} data-ref={observation.source_index}>
                    <th scope="row" data-label="Cohort">{observationLabel(observation)}</th>
                    <td data-label="x/n">{countText(observation)}</td>
                    <td data-label="ADA frequency">{formatPct(observation.rate_pct)}</td>
                    <td data-label="95% Wilson interval">{formatPct(observation.wilson_lo_pct)} – {formatPct(observation.wilson_hi_pct)}</td>
                    <td data-label="Source-reported ADA frequency"><span class="cell-marker">{observation.source_rate_pct === null ? "No flagged comparison" : formatPct(observation.source_rate_pct)}</span>{#if observation.discrepancy_pp !== null} ({formatNumber(observation.discrepancy_pp)} pp){/if}</td>
                    <td data-label="Small cohort"><span class="cell-marker">{observation.small ? "Small cohort (n < 10)" : "Not a small cohort"}</span></td>
                    <td data-label="Source">{#if observation.source_type}{observation.source_type}: {/if}{#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer">{sourceText(observation)}{@render newTabCue()}</a>{:else}{sourceText(observation)}{/if}</td>
                  </tr>
                {/each}
              </tbody>
            </table>
          {/if}
        </section>
      </div>
    {:else if phase === "empty"}
      <div id="overview-empty-content" class="empty-content">
        <section id="panel-c1" class="panel" aria-labelledby="panel-c1-title">
          <h2 id="panel-c1-title" tabindex="-1">C1. Scope</h2>
          <p id="empty-scope-note">No exposed cohort matches the current filters. Applicable diagnostics and any separate naive baseline remain visible below.</p>
        </section>
        <section id="panel-c2" class="panel" aria-labelledby="panel-c2-title">
          <h2 id="panel-c2-title" tabindex="-1">C2. ADA distribution</h2>
          <p>No exposed cohort matches the current filters, so there is no ADA distribution to show.</p>
        </section>
        <section id="panel-c3" class="panel" aria-labelledby="panel-c3-title">
          <h2 id="panel-c3-title" tabindex="-1">C3. Context</h2>
          <p>No exposed cohort matches the current filters, so there is no clinical context to group.</p>
        </section>
        <section id="panel-c4" class="panel" aria-labelledby="panel-c4-title">
          <h2 id="panel-c4-title" tabindex="-1">C4. Within trial vs across studies</h2>
          <div class="c4-side" data-c4-side="across-studies">
            <p class="tier">descriptive across products</p>
            <p class="caveat">Differences in assay methods preclude meaningful comparisons across products. Attributed to FDA draft labeling guidance <a href="/about/methods#ref-5">[5]</a>.</p>
          </div>
          <div class="c4-side" data-c4-side="within-trial">
            <p class="tier">within-trial contrast</p>
            <p class="caveat">Differences in assay methods preclude meaningful comparisons across products. Attributed to FDA draft labeling guidance <a href="/about/methods#ref-5">[5]</a>. Arms can differ in dose and schedule; the comparison does not imply causation.</p>
          </div>
          <p id="c4-totals">{summary.panels.c4.matched_trials} matching trials, {summary.panels.c4.matched_inns} matching INNs, {summary.panels.c4.excluded_conflicting_arms} excluded conflicting arms.</p>
          <p id="c4-across-empty">No eligible Subcutaneous or Intravenous cohorts match the current filters.</p>
          <div id="c4-contrast-empty" class="c4-contrast-empty">
            <h3 id="c4-contrast-empty-title">Within-trial contrast</h3>
            <p id="c4-no-contrasts">No eligible within-trial contrasts. {c4ContrastEmptyReason()}</p>
          </div>
        </section>
        <section id="panel-c5" class="panel" aria-labelledby="panel-c5-title">
          <h2 id="panel-c5-title" tabindex="-1">C5. Trial start year</h2>
          <p>No exposed cohort matches the current filters, so there is no start-year distribution to show.</p>
        </section>
        <section id="panel-c6" class="panel" aria-labelledby="panel-c6-title">
          <h2 id="panel-c6-title" tabindex="-1">C6. Data gaps</h2>
          <section id="empty-panels" aria-label="Empty view diagnostics">
            <table id="c6-table-empty">
              <caption>Source rows before timepoint selection</caption>
              <thead><tr><th scope="col">Diagnostic</th><th scope="col">Source rows</th></tr></thead>
              <tbody>
                {#each Object.entries(summary.panels.c6.source_rows) as [key, value]}
                  <tr><th scope="row">{SOURCE_ROWS[key] ?? key}</th><td>{value}</td></tr>
                {/each}
              </tbody>
            </table>
          </section>
        </section>
        <section id="panel-c7" class="panel" aria-labelledby="panel-c7-title">
          <h2 id="panel-c7-title" tabindex="-1">C7. Linked filtering</h2>
          <p>This empty view comes from the committed filters above; the therapeutic-naive baseline stays separate from exposed values.</p>
          {#if summary.panels.c7.baseline}
            <p id="baseline-count-empty">Therapeutic-naive baseline: {summary.panels.c7.baseline.cohorts} cohorts (kept separate)</p>
          {/if}
          {#if detailsPhase === "ready" && summary.panels.c7.baseline}
            <h3>Therapeutic-naive baseline</h3>
            <p>The therapeutic-naive baseline has {summary.panels.c7.baseline.cohorts} cohorts and is kept separate from exposed values.</p>
            <details class="chart-data" id="baseline-data-empty" bind:open={baselineEmptyDataOpen}>
              <summary>View therapeutic-naive baseline data</summary>
              {#if baselineEmptyDataOpen}
            <table id="baseline-table-empty">
              <caption>Therapeutic-naive baseline observations</caption>
              <thead><tr><th scope="col">Cohort</th><th scope="col">x/n</th><th scope="col">ADA frequency</th><th scope="col">95% Wilson interval</th><th scope="col">Source-reported ADA frequency</th><th scope="col">Source type</th><th scope="col">Source</th></tr></thead>
              <tbody>
                {#each observationsFor(summary.panels.c7.baseline.observations) as observation}
                  <tr><th scope="row">{observationLabel(observation)}</th><td>{countText(observation)}</td><td>{formatPct(observation.rate_pct)}</td><td>{formatPct(observation.wilson_lo_pct)} – {formatPct(observation.wilson_hi_pct)}</td><td>{observation.source_rate_pct === null ? "Not reported" : `${formatPct(observation.source_rate_pct)} (${formatNumber(observation.discrepancy_pp)} pp)`}</td><td>{observation.source_type ?? "Not reported"}</td><td>{#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer">{sourceText(observation)}{@render newTabCue()}</a>{:else}{sourceText(observation)}{/if}</td></tr>
                {/each}
              </tbody>
            </table>
              {/if}
            </details>
          {:else if detailsPhase === "loading"}
            <p id="loading-empty-observations" role="status">Loading the separate naive baseline</p>
          {:else if detailsPhase === "unavailable"}
            <div id="empty-observations-unavailable" role="alert">
              <p>The separate naive baseline details could not be loaded.</p>
              <button type="button" id="empty-observations-retry" on:click={retryDetails}>Retry observations</button>
            </div>
          {:else if detailsPhase === "updated"}
            <div id="empty-detail-dataset-updated" role="alert">
              <p>Daten aktualisiert – bitte neu laden</p>
              <p>The observation data belongs to another dataset version.</p>
              <a href={window.location.pathname + window.location.search + window.location.hash} id="reload-details" on:click={reloadPage}>Reload overview</a>
            </div>
          {/if}
        </section>
      </div>
    {/if}
  {/if}
</section>

<style>
  #overview {
    max-width: 1120px;
    margin: 0 auto;
    padding: 1rem;
  }
  .overview-heading h1 {
    margin: 0 0 0.25rem;
  }
  #overview-rule {
    margin: 0 0 1rem;
    color: var(--text-secondary);
  }
  #overview-filters {
    background: var(--surface);
    border: 1px solid var(--divider);
    border-radius: 0.5rem;
    padding: 0.75rem;
    margin-bottom: 0.75rem;
  }
  .filter-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
    gap: 0.75rem;
    align-items: end;
  }
  .filter-field {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
    font-size: 0.9rem;
  }
  .filter-field select {
    min-height: 44px;
    padding: 0.4rem 0.5rem;
    font: inherit;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--outline);
    border-radius: 0.35rem;
  }
  .filter-check {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    min-height: 44px;
    font-size: 0.9rem;
  }
  .filter-check input {
    width: 24px;
    height: 24px;
  }
  #apply-overview-filters,
  .chip-remove,
  #summary-retry,
  #observations-retry,
  #empty-observations-retry,
  #invalid-retry,
  .chart-action,
  #overview a,
  #overview button {
    min-height: 44px;
    min-width: 44px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
  .visually-hidden {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }
  .filter-check {
    min-height: 44px;
    width: 100%;
    cursor: pointer;
  }
  #apply-overview-filters {
    padding: 0.5rem 1rem;
    font: inherit;
    font-weight: 600;
    color: var(--on-accent);
    background: var(--accent);
    border: 1px solid var(--accent);
    border-radius: 0.35rem;
    cursor: pointer;
  }
  #exploratory-banner {
    font-weight: 600;
    color: var(--error);
    background: var(--error-surface);
    border-left: 4px solid var(--error);
    padding: 0.5rem 0.75rem;
  }
  #filter-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    padding: 0;
    margin: 0.5rem 0;
    list-style: none;
  }
  #filter-chips li {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem;
    background: var(--surface-secondary);
    border: 1px solid var(--divider);
    border-radius: 999px;
    padding: 0.15rem 0.5rem;
  }
  .chip-remove {
    padding: 0.2rem 0.6rem;
    font: inherit;
    color: var(--accent);
    background: transparent;
    border: 1px solid var(--outline);
    border-radius: 999px;
    cursor: pointer;
  }
  .panel {
    background: var(--surface);
    border: 1px solid var(--divider);
    border-radius: 0.5rem;
    padding: 1rem;
    margin-bottom: 1rem;
    min-width: 0;
  }
  .panel h2 {
    margin-top: 0;
  }
  #overview-sections-bar {
    position: sticky;
    top: 0;
    z-index: 20;
    display: flex;
    flex-wrap: nowrap;
    align-items: stretch;
    margin: 0 0 0.75rem;
    background: var(--surface);
    border-bottom: 1px solid var(--divider);
  }
  #overview-sections {
    position: sticky;
    top: 0;
    flex: 1 1 auto;
    min-width: 0;
    display: flex;
    flex-wrap: nowrap;
    gap: 0.25rem;
    align-items: stretch;
    padding: 0.25rem 0;
  }
  #section-scroll-cue {
    display: none;
  }
  #overview-sections a {
    flex: 0 0 auto;
    margin: 0;
    padding: 0.4rem 0.6rem;
    white-space: nowrap;
    font-size: 0.85rem;
    font-weight: 600;
    color: var(--accent);
    text-decoration: none;
  }
  #overview-sections a:hover {
    text-decoration: underline;
  }
  #overview-sections a:focus,
  #overview-active-filters:focus,
  .panel h2:focus,
  #overview-unavailable:focus,
  #invalid-filters:focus {
    outline: 2px solid var(--accent);
    outline-offset: 3px;
  }
  .panel h2,
  #observations-heading,
  #overview-active-filters,
  #overview-unavailable,
  #invalid-filters {
    scroll-margin-top: 4.5rem;
  }
  #overview-active-filters {
    background: var(--surface);
    border: 1px solid var(--divider);
    border-radius: 0.5rem;
    padding: 0.5rem 0.75rem;
    margin: 0 0 0.75rem;
  }
  #overview-active-filters h3 {
    margin: 0 0 0.25rem;
    font-size: 0.95rem;
  }
  #no-active-filters {
    margin: 0;
    color: var(--text-secondary);
  }
  .filter-submit {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem;
  }
  .filters-pending-change {
    margin: 0;
    color: var(--text-secondary);
    font-weight: 600;
  }
  #phone-filters > summary {
    cursor: pointer;
  }
  @media (min-width: 768px) {
    #phone-filters > summary {
      display: none;
    }
  }
  @media (max-width: 767px) {
    #overview-sections-bar {
      margin-bottom: 0.5rem;
    }
    #overview-sections {
      overflow-x: auto;
      overscroll-behavior-x: contain;
      -webkit-overflow-scrolling: touch;
      /* Inline padding and scroll padding keep the 2px focus outline (3px
         offset) inside the scrollport at either end of the row. */
      padding-inline: 6px;
      scroll-padding-inline: 6px;
    }
    #overview-rule {
      margin-bottom: 0.75rem;
    }
    #overview-sections a {
      display: inline-flex;
      align-items: center;
      min-height: 44px;
      padding: 0.5rem 0.75rem;
      scroll-margin-inline: 6px;
    }
    #phone-filters > summary {
      display: flex;
      align-items: center;
      justify-content: space-between;
      min-height: 44px;
      padding: 0 0.75rem;
      font-weight: 600;
      background: var(--surface);
      border: 1px solid var(--divider);
      border-radius: 0.5rem;
      margin-bottom: 0.75rem;
    }
    #phone-filters[open] > summary {
      margin-bottom: 0;
      border-bottom-left-radius: 0;
      border-bottom-right-radius: 0;
    }
    #phone-filters[open] > form {
      margin-top: 0;
      border-top-left-radius: 0;
      border-top-right-radius: 0;
    }
  }
  .tier {
    font-size: 0.8rem;
    letter-spacing: 0.02em;
    text-transform: uppercase;
    color: var(--text-secondary);
  }
  .caveat {
    color: var(--text-secondary);
    background: var(--surface-secondary);
    border-left: 4px solid var(--divider);
    padding: 0.5rem;
    border-radius: 0.35rem;
  }
  .sparse-note {
    color: var(--text-secondary);
    font-size: 0.85rem;
  }
  .kpis {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr));
    gap: 0.75rem;
    margin: 0;
  }
  .kpis div {
    background: var(--surface-secondary);
    border-radius: 0.35rem;
    padding: 0.5rem 0.75rem;
  }
  .kpis dt {
    font-size: 0.85rem;
    color: var(--text-secondary);
  }
  .kpis dd {
    margin: 0.15rem 0 0;
    font-family: var(--font-figures);
    font-size: 1.3rem;
  }
  .chart {
    width: 100%;
    height: 260px;
    margin: 0.5rem 0 1rem;
  }
  .chart-overlay-wrap {
    position: relative;
  }
  .chart-overlay-wrap .chart {
    margin-bottom: 1rem;
  }
  .chart-overlay {
    position: absolute;
    left: 0;
    top: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
    overflow: visible;
  }
  .chart-overlay line {
    stroke: var(--rate);
    stroke-width: 2;
  }
  table {
    width: 100%;
    table-layout: fixed;
    border-collapse: collapse;
    margin: 0.5rem 0 1rem;
    font-size: 0.9rem;
  }
  caption {
    text-align: left;
    font-weight: 600;
    padding-bottom: 0.35rem;
  }
  th,
  td {
    border-bottom: 1px solid var(--divider);
    padding: 0.35rem 0.4rem;
    text-align: left;
    overflow-wrap: anywhere;
    word-break: break-word;
    vertical-align: top;
  }
  thead th {
    color: var(--text-secondary);
    font-weight: 600;
  }
  tbody th {
    font-weight: 500;
  }
  tr.small th[scope="row"]::after {
    content: " · small cohort (n < 10)";
    color: var(--text-secondary);
    font-size: 0.8rem;
  }
  .chart-action {
    padding: 0.3rem 0.5rem;
    font: inherit;
    color: var(--accent);
    background: var(--surface);
    border: 1px solid var(--outline);
    border-radius: 0.35rem;
    cursor: pointer;
  }
  /* Rate-distribution lists inside fixed-layout table cells stay narrow and
     wrap instead of forcing the row into horizontal overflow at 390 px. */
  .c3-rate-values ul,
  .c5-rate-values {
    margin: 0;
    padding-left: 1rem;
  }
  #overview table a {
    display: inline-flex;
    align-items: center;
    min-width: 44px;
    max-width: 100%;
    min-height: 44px;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  /* The no-script fallback links live in the Jinja shell but the overview
     stylesheet is still linked there, so they keep a real touch target. */
  :global(#no-script-notice a),
  :global(#no-script-links a) {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
    min-width: 44px;
  }
  .why {
    margin-top: 0.5rem;
  }
  .chart-data {
    margin: 0.25rem 0 0.75rem;
    border-top: 1px solid var(--divider);
  }
  .chart-data > summary,
  .c5-year-details > summary {
    min-height: 44px;
    display: flex;
    align-items: center;
    cursor: pointer;
    color: var(--accent);
    font-weight: 600;
  }
  .chart-data > summary::before,
  .c5-year-details > summary::before {
    content: "▸";
    margin-right: 0.4rem;
    font-size: 0.8em;
  }
  .chart-data[open] > summary::before,
  .c5-year-details[open] > summary::before {
    content: "▾";
  }
  /* Spec 006 R4: the outer C5 data summary shows exactly one state indicator.
     The custom ::before above is it; WebKit still paints its own native
     disclosure marker beside it, so it is suppressed for this summary only. */
  #c5-data > summary {
    list-style: none;
  }
  #c5-data > summary::-webkit-details-marker {
    display: none;
  }
  .chart-data > summary:focus-visible,
  .c5-year-details > summary:focus-visible,
  #observations-page-status:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 3px;
  }
  .detail-scope-status > p,
  .detail-scope-status > div {
    margin: 0.25rem 0 0.5rem;
  }
  .c5-plot-note {
    margin: 0 0 0.25rem;
    color: var(--text-secondary);
    font-size: 0.85rem;
  }
  .c5-year-details {
    margin: 0;
  }
  .c5-year-details > summary {
    font-weight: 500;
    font-size: 0.85rem;
  }
  #c2-fallback {
    margin: 0.25rem 0 0.75rem;
    padding-left: 1rem;
  }
  #observations-page-status {
    margin: 0.25rem 0;
    color: var(--text-secondary);
  }
  #observations-pager {
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem;
    margin: 0.5rem 0;
  }
  #observations-pager button {
    padding: 0.35rem 0.75rem;
    font: inherit;
    color: var(--accent);
    background: var(--surface);
    border: 1px solid var(--outline);
    border-radius: 0.35rem;
    cursor: pointer;
  }
  #observations-pager button:disabled {
    color: var(--text-secondary);
    cursor: default;
  }
  .why summary,
  .group-details > summary {
    min-height: 44px;
    display: flex;
    align-items: center;
    cursor: pointer;
    color: var(--accent);
  }
  .why summary:focus-visible,
  .group-details > summary:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 3px;
  }
  .group-details > summary {
    font-weight: 600;
  }
  #c6-source-rows {
    display: grid;
    gap: 0.35rem;
    margin: 0.5rem 0;
  }
  #c6-source-rows div {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 0.5rem;
    border-bottom: 1px solid var(--divider);
    padding-bottom: 0.25rem;
  }
  #c6-source-rows dt {
    overflow-wrap: anywhere;
  }
  #c6-source-rows dd {
    margin: 0;
    font-family: var(--font-figures);
  }
  .spelling-note {
    background: var(--surface-secondary);
    padding: 0.5rem;
    border-radius: 0.35rem;
  }
  .recovery-links {
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem;
    align-items: center;
  }
  #loading-overview,
  #loading-observations {
    font-weight: 600;
  }
  #overview-unavailable,
  #invalid-filters,
  #dataset-updated,
  #observations-unavailable,
  #detail-dataset-updated {
    background: var(--error-surface);
    border-left: 4px solid var(--error);
    padding: 0.75rem;
    margin-bottom: 1rem;
  }
  .new-tab-icon {
    width: 0.72em;
    height: 0.72em;
    margin-left: 0.25em;
    flex: 0 0 auto;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .chart-key {
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem;
    margin: 0 0 0.75rem;
    font-size: 0.85rem;
    color: var(--text-secondary);
  }
  .chart-key-item {
    display: inline-flex;
    align-items: center;
    gap: 0.35rem;
  }
  .chart-key-item svg {
    width: 0.8rem;
    height: 0.8rem;
    flex: 0 0 auto;
  }
  .key-triangle path {
    fill: var(--rate);
    stroke: var(--rate);
  }
  .key-circle circle {
    fill: var(--rate);
    stroke: var(--rate);
  }
  .key-bar {
    display: inline-block;
    width: 0.55rem;
    height: 0.8rem;
    background: var(--quantity);
    border-radius: 2px;
    flex: 0 0 auto;
  }
  .key-dot {
    display: inline-block;
    width: 0.7rem;
    height: 0.7rem;
    background: var(--rate);
    border-radius: 50%;
    flex: 0 0 auto;
  }
  @media (max-width: 767px) {
    #overview-sections {
      overflow-x: auto;
      scrollbar-width: none;
      -ms-overflow-style: none;
    }
    #overview-sections::-webkit-scrollbar {
      display: none;
    }
    #section-scroll-cue {
      display: none;
      flex: 0 0 auto;
      align-items: center;
      padding: 0 0.4rem 0 0.75rem;
      font-size: 0.8rem;
      font-weight: 600;
      white-space: nowrap;
      color: var(--accent);
      pointer-events: none;
      background: var(--surface);
      border-left: 1px solid var(--divider);
      box-shadow: -6px 0 8px -8px rgb(0 0 0 / 45%);
    }
    #section-scroll-cue.visible {
      display: inline-flex;
    }
    #observations-table {
      display: block;
      table-layout: auto;
    }
    #observations-table thead {
      position: absolute;
      width: 1px;
      height: 1px;
      margin: -1px;
      padding: 0;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
      border: 0;
    }
    #observations-table tbody,
    #observations-table tr {
      display: block;
    }
    #observations-table tr {
      border: 1px solid var(--divider);
      border-radius: 0.4rem;
      padding: 0.35rem 0.5rem;
      margin-bottom: 0.6rem;
    }
    #observations-table th[scope="row"],
    #observations-table td {
      display: block;
      border: 0;
      padding: 0.15rem 0;
    }
    #observations-table th[scope="row"]::before,
    #observations-table td::before {
      content: attr(data-label);
      display: block;
      color: var(--text-secondary);
      font-weight: 600;
    }
    tr.small th[scope="row"]::after {
      content: none;
    }
  }
  @media (max-width: 600px) {
    #overview {
      padding: 0.25rem;
    }
    .panel {
      padding: 0.25rem;
    }
    .chart {
      height: 220px;
    }
    th,
    td {
      padding: 0.2rem 0;
      font-size: 0.72rem;
    }
    table {
      font-size: 0.72rem;
      table-layout: auto;
    }
  }
</style>
