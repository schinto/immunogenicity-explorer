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
  type Observation = {
    source_index: number;
    x: number;
    n: number;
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
    columns: Record<string, (number | boolean | null)[]>;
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
  let startedForVersion: string | null = null;
  let detailController: AbortController | null = null;
  let summaryController: AbortController | null = null;
  let summaryGeneration = 0;
  let observationGeneration = 0;
  let retryPending = false;
  let lastRequestedSearch = "";
  let themeScheme = "light";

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

  const chartNodes = new Map<string, HTMLDivElement>();
  const charts = new Map<string, ReturnType<typeof init>>();
  let chartsDirty = false;
  let themeMedia: MediaQueryList | null = null;

  function chartHost(node: HTMLDivElement) {
    const key = node.id;
    chartNodes.set(key, node);
    chartsDirty = true;
    return {
      destroy() {
        chartNodes.delete(key);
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

  function queryFromUrl(): Record<string, string> {
    const params = new URLSearchParams(window.location.search);
    const result: Record<string, string> = {};
    for (const name of PARAM_ORDER) {
      if (params.has(name)) result[name] = params.get(name) ?? "";
    }
    return result;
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
  }

  function resetSummaryState() {
    summary = null;
    // The detail snapshot belongs to the live dataset version: a filter change
    // reuses the one observation fetch instead of requesting details again
    // (spec 004 AC22). It is only requested when no snapshot exists yet.
    detailsPhase =
      observations && pinnedVersion !== null && startedForVersion === pinnedVersion
        ? "ready"
        : "idle";
    detailsError = "";
  }

  async function loadSummary(search: string, push: boolean) {
    summaryGeneration += 1;
    const generation = summaryGeneration;
    lastRequestedSearch = search;
    summaryController?.abort();
    const controller = new AbortController();
    summaryController = controller;
    resetSummaryState();
    phase = "loading";
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(`/overview/data${search}`, {
        headers: { Accept: API_KIND },
        signal: controller.signal,
        cache: "no-store",
      });
      if (generation !== summaryGeneration) return;
      const body = await response.json().catch(() => null);
      if (generation !== summaryGeneration) return;
      if (response.status === 422) {
        const fields = body && Array.isArray(body.fields) ? body.fields.map(String) : [];
        invalidFields = fields.sort();
        phase = "invalid";
        return;
      }
      if (!response.ok) {
        phase = "unavailable";
        return;
      }
      if (!isSummary(body)) {
        phase = "unavailable";
        return;
      }
      if (pinnedVersion !== null && body.dataset_version !== pinnedVersion) {
        phase = "updated";
        return;
      }
      if (pinnedVersion === null) pinnedVersion = body.dataset_version;
      observationsUrl = body.observations_url;
      observationVersion = body.observation_version;
      summary = body;
      syncForm(body.query);
      phase = body.state === "empty" ? "empty" : "ready";
      const canonical = canonicalSearch(body.query);
      if (push) {
        history.pushState({ overview: canonical }, "", `/overview${canonical}`);
      } else {
        history.replaceState({ overview: canonical }, "", `/overview${canonical}`);
      }
      await tick();
      await firstMeaningfulView();
    } catch (error) {
      if (generation !== summaryGeneration) return;
      phase = "unavailable";
    } finally {
      clearTimeout(timer);
    }
  }

  function isSummary(value: unknown): value is Summary {
    if (!value || typeof value !== "object") return false;
    const candidate = value as Partial<Summary>;
    if (candidate.view_version !== 2) return false;
    if (typeof candidate.dataset_version !== "string" || !candidate.dataset_version) return false;
    if (candidate.observation_version !== 1) return false;
    if (typeof candidate.observations_url !== "string") return false;
    if (candidate.state !== "ready" && candidate.state !== "empty") return false;
    if (!candidate.plot_points || !Array.isArray(candidate.plot_points.ref)) return false;
    if (!candidate.panels || !candidate.panels.c1 || !candidate.panels.c2) return false;
    if (!Array.isArray(candidate.panels.c2.bins)) return false;
    if (!candidate.panels.c3 || !Array.isArray(candidate.panels.c3.facets)) return false;
    if (!candidate.panels.c4 || !candidate.panels.c5 || !candidate.panels.c6) return false;
    return true;
  }

  function nextFrame(): Promise<void> {
    return new Promise((resolve) => requestAnimationFrame(() => resolve()));
  }

  async function firstMeaningfulView() {
    await nextFrame();
    await nextFrame();
    // The mark is recorded only after the visible C1 and C2 content has been
    // updated and two animation frames have passed.
    performance.mark("overview-first-meaningful-view");
    startObservationsIfNeeded();
  }

  function startObservationsIfNeeded(force = false) {
    if (!summary || !pinnedVersion) return;
    if (!force && observations && startedForVersion === pinnedVersion) return;
    startedForVersion = pinnedVersion;
    void loadObservations();
  }

  async function loadObservations() {
    if (!pinnedVersion) return;
    observationGeneration += 1;
    const generation = observationGeneration;
    detailController?.abort();
    const controller = new AbortController();
    detailController = controller;
    detailsPhase = "loading";
    detailsError = "";
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(observationsUrl, {
        headers: { Accept: API_KIND },
        signal: controller.signal,
        cache: "no-store",
      });
      const body = await response.json().catch(() => null);
      if (generation !== observationGeneration) return;
      if (response.status === 409) {
        detailsPhase = "updated";
        observations = null;
        return;
      }
      if (!response.ok) {
        fail("The observation data could not be served.");
        return;
      }
      if (!isObservationPayload(body, observationVersion)) {
        fail("The observation data did not match its contract.");
        return;
      }
      if (body.dataset_version !== pinnedVersion) {
        detailsPhase = "updated";
        observations = null;
        return;
      }
      const decoded = decodeObservations(body);
      if (decoded === null) {
        fail("The observation data did not match its contract.");
        return;
      }
      if (!coversCurrentRefs(decoded)) {
        fail("The observation data did not cover the current view.");
        return;
      }
      observations = decoded;
      detailsPhase = "ready";
    } catch (error) {
      if (generation !== observationGeneration) return;
      if (controller.signal.aborted) {
        fail("The observation request timed out.");
      } else {
        fail("The observation request failed.");
      }
    } finally {
      clearTimeout(timer);
    }
  }

  function isObservationPayload(value: unknown, version: number): value is ObservationPayload {
    if (!value || typeof value !== "object") return false;
    const candidate = value as Partial<ObservationPayload>;
    if (candidate.observation_version !== version) return false;
    if (typeof candidate.dataset_version !== "string" || !candidate.dataset_version) return false;
    if (!Number.isInteger(candidate.rows) || (candidate.rows ?? -1) < 0) return false;
    if (!candidate.columns || !candidate.dictionaries) return false;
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
      const numeric = (name: string): number | null => {
        const cell = payload.columns[name][index];
        return typeof cell === "number" ? cell : null;
      };
      const x = numeric("x");
      const n = numeric("n");
      const rate = numeric("rate_pct");
      const lo = numeric("wilson_lo_pct");
      const hi = numeric("wilson_hi_pct");
      const small = payload.columns.small[index];
      if (x === null || n === null || rate === null || lo === null || hi === null) return null;
      if (!Number.isInteger(x) || !Number.isInteger(n) || n <= 0 || x < 0 || x > n) return null;
      if (typeof small !== "boolean") return null;
      if (texts.exposure !== "exposed" && texts.exposure !== "naive") return null;
      decoded.set(source_index, {
        source_index,
        x,
        n,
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

  function commit(overrides: Record<string, string>, push = true) {
    const params = { ...form, ...overrides };
    const search = canonicalSearch(params);
    syncForm(params);
    void loadSummary(search, push);
  }

  function applyFilters(event: Event) {
    event.preventDefault();
    commit({});
  }

  function onFilterKey(event: KeyboardEvent) {
    if (event.key === "Enter") {
      event.preventDefault();
      commit({});
    }
  }

  function toggleFacet(param: string, value: string) {
    const current = form[param] ?? "";
    commit({ [param]: current === value ? "" : value });
  }

  function removeChip(chip: Chip) {
    if (chip.param === "baseline") commit({ baseline: "0" });
    else if (chip.param === "hide_small") commit({ hide_small: "0" });
    else commit({ [chip.param]: "" });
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
    history.pushState({ overview: "" }, "", "/overview");
    void loadSummary("", false);
  }

  function retrySummary(event?: Event) {
    event?.preventDefault();
    if (retryPending) return;
    retryPending = true;
    void loadSummary(lastRequestedSearch || initialQuery(), false).finally(() => {
      retryPending = false;
    });
  }

  function retryDetails(event: Event) {
    event.preventDefault();
    void loadObservations();
  }

  function reloadPage(event: Event) {
    event.preventDefault();
    window.location.reload();
  }

  function onPopState() {
    const params = queryFromUrl();
    syncForm(params);
    void loadSummary(window.location.search, false);
  }

  function formatNumber(value: number | null): string {
    if (value === null || !Number.isFinite(value)) return "Not available";
    return Number.isInteger(value) ? String(value) : value.toFixed(2);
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

    const c2 = chartFor("c2-chart");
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
              data: summary.panels.c2.bins.map((bin) => (log && bin.cohorts === 0 ? null : bin.cohorts)),
              itemStyle: { color: colors.rate },
            },
          ],
        },
        true,
      );
    }

    for (const facet of summary.panels.c3.facets) {
      const chart = chartFor(`c3-chart-${facet.key}`);
      if (!chart) continue;
      const rows: (number[] | null)[] = [];
      facet.groups.forEach((group, index) => {
        for (const ref of group.observations) {
          const rate = points.get(ref);
          if (rate !== undefined) rows.push([rate, index]);
        }
      });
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
          series: [{ type: "scatter", symbolSize: 6, data: rows, itemStyle: { color: colors.quantity } }],
        },
        true,
      );
    }

    const c4 = chartFor("c4-chart");
    if (c4) {
      const sc = summary.panels.c4.across_studies.sc
        .map((ref) => points.get(ref))
        .filter((value): value is number => value !== undefined);
      const iv = summary.panels.c4.across_studies.iv
        .map((ref) => points.get(ref))
        .filter((value): value is number => value !== undefined);
      c4.setOption(
        {
          animation: false,
          backgroundColor: "transparent",
          textStyle: { color: colors.text },
          grid: { left: 72, right: 16, top: 24, bottom: 32 },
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
            data: ["SC across studies", "IV across studies"],
            axisLabel: { color: colors.secondary },
          },
          series: [
            {
              type: "scatter",
              symbolSize: 5,
              data: sc.map((value) => [value, 1]),
              itemStyle: { color: colors.rate },
            },
            {
              type: "scatter",
              symbolSize: 5,
              data: iv.map((value) => [value, 0]),
              itemStyle: { color: colors.quantity },
            },
          ],
        },
        true,
      );
    }

    const c5 = chartFor("c5-chart");
    if (c5) {
      const years = summary.panels.c5.years.filter((year) => year.year !== "~missing");
      c5.setOption(
        {
          animation: false,
          backgroundColor: "transparent",
          textStyle: { color: colors.text },
          grid: { left: 48, right: 16, top: 24, bottom: 32 },
          tooltip: { trigger: "axis" },
          xAxis: {
            type: "category",
            data: years.map((year) => year.year),
            axisLabel: { color: colors.secondary },
            axisLine: { lineStyle: { color: colors.divider } },
          },
          yAxis: [
            {
              type: "value",
              axisLabel: { color: colors.secondary },
              splitLine: { lineStyle: { color: colors.divider } },
            },
            {
              type: "value",
              min: 0,
              max: 100,
              axisLabel: { color: colors.secondary },
              splitLine: { show: false },
            },
          ],
          series: [
            {
              type: "bar",
              data: years.map((year) => year.cohorts),
              itemStyle: { color: colors.quantity },
            },
            {
              type: "line",
              yAxisIndex: 1,
              connectNulls: false,
              symbolSize: 6,
              data: years.map((year) => year.median_pct),
              itemStyle: { color: colors.rate },
              lineStyle: { color: colors.rate },
            },
          ],
        },
        true,
      );
    }
  }

  function onResize() {
    chartsDirty = true;
    renderCharts();
  }

  onMount(() => {
    themeMedia = window.matchMedia("(prefers-color-scheme: dark)");
    themeScheme = themeMedia.matches ? "dark" : "light";
    themeMedia.addEventListener("change", matchesTheme);
    window.addEventListener("popstate", onPopState);
    window.addEventListener("resize", onResize);
    const initial = queryFromUrl();
    syncForm(initial);
    void loadSummary(initialQuery(), false);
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

<section id="overview" aria-labelledby="overview-title" data-scheme={themeScheme}>
  <div class="overview-heading">
    <h1 id="overview-title">Overview</h1>
    <p id="overview-rule">Highest reported value per cohort (IDC rule). Displayed maximum is count-derived.</p>
  </div>

  {#if phase === "loading"}
    <p id="loading-overview" role="status">Loading overview</p>
  {:else if phase === "unavailable"}
    <div id="overview-unavailable" role="alert">
      <p>Overview unavailable</p>
      <p>The overview could not be loaded. The requested address was kept.</p>
      <p class="recovery-links">
        <button type="button" id="summary-retry" on:click={retrySummary}>Retry</button>
        <a href="/" id="unavailable-cohort-link">Open the cohort table</a>
        <a href="https://codeload.github.com/Immunogenicity-Database-Collaborative/IDC-DB/zip/f5a381206c37585b1fd2f120d9b188c86360534a" id="unavailable-download-link">Pinned IDC archive download</a>
      </p>
    </div>
  {:else if phase === "invalid"}
    <div id="invalid-filters" role="alert">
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
      <p class="recovery-links"><a href={window.location.pathname + window.location.search} id="reload-overview" on:click={reloadPage}>Reload overview</a></p>
    </div>
  {:else if phase === "empty"}
    <p id="overview-empty" role="status">No matching exposed cohorts</p>
    <p><a href="/overview" id="empty-reset" on:click={resetOverview}>Reset filters</a></p>
  {/if}

  {#if summary}
    <form id="overview-filters" aria-label="Overview filters" on:submit={applyFilters}>
      <div class="filter-grid">
        {#each FACETS as facet}
          <label class="filter-field" for={`filter-${facet}`}>
            <span>{PARAM_LABELS[facet]}</span>
            <select id={`filter-${facet}`} bind:value={form[facet]} on:keydown={onFilterKey}>
              <option value="">All</option>
              {#each summary.vocabulary[facet] ?? [] as value}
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
        <button type="submit" id="apply-overview-filters">Apply filters</button>
      </div>
    </form>

    {#if summary.panels.c7.exploratory}
      <p id="exploratory-banner" role="status">Exploratory: many comparisons, not adjusted</p>
    {/if}
    {#if summary.panels.c7.chips.length}
      <ul id="filter-chips" aria-label="Active filters">
        {#each summary.panels.c7.chips as chip}
          <li>
            <span>{chip.label}</span>
            <button type="button" class="chip-remove" aria-label={`Remove ${chip.label}`} on:click={() => removeChip(chip)}>Remove</button>
          </li>
        {/each}
      </ul>
    {/if}
    <p><a href="/overview" id="reset-overview" on:click={resetOverview}>Reset</a></p>

    {#if phase === "ready"}
      <div id="overview-content">
        <section id="panel-c1" class="panel" aria-labelledby="panel-c1-title">
          <h2 id="panel-c1-title">C1. Scope</h2>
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
          <h2 id="panel-c2-title">C2. ADA distribution</h2>
          <p class="tier">descriptive across products</p>
          <p>ADA frequency at a timepoint. Zero-positive cohorts: <span id="c2-zero-positive">{summary.panels.c2.zero_positive}</span></p>
          <div class="chart" id="c2-chart" use:chartHost role="img" aria-label="ADA frequency distribution by class"></div>
          <table id="c2-table">
            <caption>ADA frequency classes, cohort counts and small cohorts</caption>
            <thead><tr><th scope="col">Class</th><th scope="col">Cohorts</th><th scope="col">Small cohorts (n &lt; 10)</th><th scope="col">Filter</th></tr></thead>
            <tbody>
              {#each summary.panels.c2.bins as bin}
                <tr><th scope="row">{bin.key}</th><td>{bin.cohorts}</td><td>{bin.small_cohorts}</td><td><button type="button" class="chart-action" aria-label={`Filter ADA frequency class ${bin.key}`} on:click={() => toggleFacet("ada_bin", bin.key)}>{form.ada_bin === bin.key ? "Clear" : "Filter"}</button></td></tr>
              {/each}
            </tbody>
          </table>
          <details class="why"><summary>Why this view? — C2 ADA distribution</summary><p>{WHY.c2} {#each WHY_REFS.c2 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c3" class="panel" aria-labelledby="panel-c3-title">
          <h2 id="panel-c3-title">C3. Context</h2>
          <p class="tier">descriptive across products</p>
          <p class="caveat">Differences in assay methods preclude meaningful comparisons across products.</p>
          {#each summary.panels.c3.facets as facet}
            <h3 id={`c3-${facet.key}-title`}>{CONTEXT_LABELS[facet.key]}</h3>
            {#if facet.spelling_variants.length}
              <p class="spelling-note">Spelling variants retained as distinct categories: {facet.spelling_variants.map((pair) => pair.join(" / ")).join("; ")}</p>
            {/if}
            <div class="chart" id={`c3-chart-${facet.key}`} use:chartHost role="img" aria-label={`${CONTEXT_LABELS[facet.key]} rate distribution`}></div>
            <table id={`c3-table-${facet.key}`}>
              <caption>{CONTEXT_LABELS[facet.key]} categories and cohort counts</caption>
              <thead><tr><th scope="col">Category</th><th scope="col">Cohorts</th><th scope="col">Filter</th></tr></thead>
              <tbody>
                {#each facet.groups as group}
                  <tr><th scope="row">{groupLabel(facet, group)}</th><td>{group.cohorts}</td><td><button type="button" class="chart-action" aria-label={`Filter ${CONTEXT_LABELS[facet.key]} ${groupLabel(facet, group)}`} on:click={() => toggleFacet(facet.key, group.value)}>{form[facet.key] === group.value ? "Clear" : "Filter"}</button></td></tr>
                {/each}
              </tbody>
            </table>
          {/each}
          <details class="why"><summary>Why this view? — C3 Context</summary><p>{WHY.c3} {#each WHY_REFS.c3 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c4" class="panel" aria-labelledby="panel-c4-title">
          <h2 id="panel-c4-title">C4. Within trial vs across studies</h2>
          <p class="tier">within-trial contrast · descriptive across products</p>
          <p class="caveat">Differences in assay methods preclude meaningful comparisons across products. Arms can differ in dose and schedule.</p>
          <p id="c4-totals">{summary.panels.c4.matched_trials} matching trials, {summary.panels.c4.matched_inns} matching INNs, {summary.panels.c4.excluded_conflicting_arms} excluded conflicting arms.</p>
          <div class="chart" id="c4-chart" use:chartHost role="img" aria-label="SC and IV rates across studies"></div>
          {#if summary.panels.c4.contrasts.length}
            <table id="c4-contrasts-table">
              <caption>Within-trial SC minus IV median differences in percentage points</caption>
              <thead><tr><th scope="col">Trial</th><th scope="col">INN</th><th scope="col">ADA target</th><th scope="col">SC refs</th><th scope="col">IV refs</th><th scope="col">SC median</th><th scope="col">IV median</th><th scope="col">Difference (pp)</th></tr></thead>
              <tbody>
                {#each summary.panels.c4.contrasts as contrast}
                  <tr><th scope="row">{contrast.trial_id}</th><td>{contrast.inn}</td><td>{contrast.ada_target}</td><td>{contrast.sc.join(", ")}</td><td>{contrast.iv.join(", ")}</td><td>{formatPct(contrast.sc_median_pct)}</td><td>{formatPct(contrast.iv_median_pct)}</td><td>{formatNumber(contrast.difference_pp)}</td></tr>
                {/each}
              </tbody>
            </table>
          {:else}
            <p id="c4-no-contrasts">No eligible within-trial contrasts</p>
          {/if}
          <details class="why"><summary>Why this view? — C4 Within trial vs across studies</summary><p>{WHY.c4} {#each WHY_REFS.c4 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c5" class="panel" aria-labelledby="panel-c5-title">
          <h2 id="panel-c5-title">C5. Trial start year</h2>
          <p class="tier">descriptive across products</p>
          <p class="caveat">Newer drug-tolerant assays can detect more ADA; changes over calendar time may reflect measurement changes, not a clinical trend.</p>
          <div class="chart" id="c5-chart" use:chartHost role="img" aria-label="Cohort counts and median rates by trial start year"></div>
          <table id="c5-table">
            <caption>Cohort counts and median ADA frequency by trial start year</caption>
            <thead><tr><th scope="col">Trial start year</th><th scope="col">Cohorts</th><th scope="col">Median ADA frequency</th><th scope="col">Note</th></tr></thead>
            <tbody>
              {#each summary.panels.c5.years as year}
                <tr><th scope="row">{yearLabel(year.year)}</th><td>{year.cohorts}</td><td>{medianGap(year) ? "Not available" : formatPct(year.median_pct)}</td><td>{medianGap(year) && year.year !== "~missing" ? "zu wenige Kohorten" : ""}</td></tr>
              {/each}
            </tbody>
          </table>
          <details class="why"><summary>Why this view? — C5 Trial start year</summary><p>{WHY.c5} {#each WHY_REFS.c5 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c6" class="panel" aria-labelledby="panel-c6-title">
          <h2 id="panel-c6-title">C6. Data gaps</h2>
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
          <details class="why"><summary>Why this view? — C6 Data gaps</summary><p>{WHY.c6} {#each WHY_REFS.c6 as n}<a href={`/about/methods#ref-${n}`}>[{n}]</a>{/each}</p></details>
        </section>

        <section id="panel-c7" class="panel" aria-labelledby="panel-c7-title">
          <h2 id="panel-c7-title">C7. Linked filtering</h2>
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
            <table id="baseline-table">
              <caption>Therapeutic-naive baseline observations</caption>
              <thead><tr><th scope="col">Cohort</th><th scope="col">x/n</th><th scope="col">ADA frequency</th><th scope="col">95% Wilson interval</th><th scope="col">Source</th></tr></thead>
              <tbody>
                {#each observationsFor(summary.panels.c7.baseline.observations) as observation}
                  <tr><th scope="row">{observationLabel(observation)}</th><td>{observation.x}/{observation.n}</td><td>{formatPct(observation.rate_pct)}</td><td>{formatPct(observation.wilson_lo_pct)} – {formatPct(observation.wilson_hi_pct)}</td><td>{#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer" title="Opens in a new tab">{sourceText(observation)}</a>{:else}{sourceText(observation)}{/if}</td></tr>
                {/each}
              </tbody>
            </table>
          {/if}

          {#if detailsPhase === "ready"}
            <h3>Exposed cohort details</h3>
            <table id="observations-table">
              <caption>Selected exposed observations for the current view</caption>
              <thead><tr><th scope="col">Cohort</th><th scope="col">x/n</th><th scope="col">ADA frequency</th><th scope="col">95% Wilson interval</th><th scope="col">Source-reported ADA frequency</th><th scope="col">Small cohort</th><th scope="col">Source</th></tr></thead>
              <tbody>
                {#each observationsFor(summary.plot_points.ref) as observation}
                  <tr class:small={observation.small}>
                    <th scope="row">{observationLabel(observation)}</th>
                    <td>{observation.x}/{observation.n}</td>
                    <td>{formatPct(observation.rate_pct)}</td>
                    <td>{formatPct(observation.wilson_lo_pct)} – {formatPct(observation.wilson_hi_pct)}</td>
                    <td>{observation.source_rate_pct === null ? "·" : formatPct(observation.source_rate_pct)}{#if observation.discrepancy_pp !== null} ({formatNumber(observation.discrepancy_pp)} pp){/if}</td>
                    <td>{observation.small ? "Small cohort (n < 10)" : "·"}</td>
                    <td>{#if observation.source_href}<a href={observation.source_href} target="_blank" rel="noopener noreferrer" title="Opens in a new tab">{sourceText(observation)}</a>{:else}{sourceText(observation)}{/if}</td>
                  </tr>
                {/each}
              </tbody>
            </table>
          {/if}
        </section>
      </div>
    {:else if phase === "empty"}
      <section id="empty-panels" aria-label="Empty view diagnostics">
        <p>No matching exposed cohorts. Applicable diagnostics and any baseline remain visible.</p>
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
  .tier {
    font-size: 0.8rem;
    letter-spacing: 0.02em;
    text-transform: uppercase;
    color: var(--status-muted);
  }
  .caveat {
    color: var(--error);
    background: var(--error-surface);
    padding: 0.5rem;
    border-radius: 0.35rem;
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
    color: var(--status-muted);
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
  #overview table a,
  #c6-source-rows a {
    min-width: 0;
    min-height: 0;
    display: inline;
  }
  .why {
    margin-top: 0.5rem;
  }
  .why summary {
    min-height: 44px;
    display: flex;
    align-items: center;
    cursor: pointer;
    color: var(--accent);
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
  @media (max-width: 600px) {
    #overview {
      padding: 0.5rem;
    }
    .chart {
      height: 220px;
    }
    th,
    td {
      padding: 0.3rem 0.25rem;
      font-size: 0.82rem;
    }
  }
</style>
