// The single progressive-enhancement switch for the detail page (spec 005
// AC7–AC9). The server-rendered page and its native forms remain the complete
// fallback; this module only adds behaviour when it can load the same-origin
// data contract once.
//
// Linked focus is transient: it highlights matching rows/keys and never edits
// the address bar, the ordered rows, the totals or the canonical query. Filter
// history is left to real navigation, except that an unchanged Apply is a
// no-op: it adds no history entry, so Back reaches the preceding destination.
// A committed change navigates once and Back/Forward re-request that state.
//
// Enhanced source text stays literal: charts use the SVG renderer's text and
// rich-text tooltips, so controlled source strings are never parsed as markup.

import type { ECharts } from "echarts/core";

import { init } from "./charts";

export const FOCUS_MATCH_ATTRIBUTE = "data-therapeutics-focus-match";
export const ENHANCED_ATTRIBUTE = "data-therapeutics-enhanced";

export function markEnhanced(root: HTMLElement): void {
  root.setAttribute(ENHANCED_ATTRIBUTE, "true");
}

const FILTER_PARAMS = [
  "product",
  "indication",
  "route",
  "baseline",
  "hide_small",
  "year_from",
  "year_to",
  "comparison",
] as const;

interface Observation {
  source_index: number;
  cohort_key: string[] | null;
  exposure: "exposed" | "naive" | null;
  rate_pct: number | null;
  x: number | null;
  n: number | null;
  wilson95_pct: [number, number] | null;
  product_id: string | null;
  trade_name: string | null;
  indication: string | null;
  route: string | null;
  start_year: string | null;
  timepoint_text: string | null;
  horizon_days: number | null;
  small: boolean | null;
  source: { type: string | null; identifier: string | null; href: string | null } | null;
  assay_state: string;
  nab: { state: string; x: number | null; n: number | null };
  ada_titer: { state: string; n: number | null };
  nab_titer: { state: string; n: number | null };
  hypersensitivity: { state: string };
  pk_impact: { state: string; source_text: string | null };
  efficacy_impact: { state: string; source_text: string | null };
}

interface FocusEntry {
  kind: string;
  value: string;
  observations: number[];
}

interface TherapeuticData {
  view_version: number;
  dataset_version: string;
  slug: string;
  query: Record<string, string>;
  state: "ready" | "empty";
  observations: Observation[];
  panels: {
    kpi: {
      trials: number;
      exposed_cohorts: number;
      patients_analyzed: number;
      naive_cohorts: number | null;
      exposed: number[];
      naive: number[];
    };
    e1: {
      inn: string;
      inn_labels: string[];
      products: {
        product_id: string;
        trade_names: string[];
        related: { product_id: string; role: string; href: string | null }[];
      }[];
      case_variants: { field: string; values: string[] }[];
    };
    e2: {
      tier: string;
      trials: {
        trial_id: string;
        cohorts: { selected: number; timepoints: number[] }[];
      }[];
    };
    e3: {
      baseline_enabled: boolean;
      exposed: { cohorts: number; observations: number[] };
      naive: { cohorts: number; observations: number[] };
      pre_existing_observed: boolean;
    };
    e4: {
      mode: string;
      head_to_head: {
        trial_id: string;
        year: string;
        ada_target: string;
        biosimilar_id: string;
        reference_id: string;
        biosimilar: number;
        reference: number;
        difference_pp: number;
      }[];
      originator_only: number[];
    } | null;
    e5: {
      tier: string;
      categories: { key: string; label: string; observations: number[]; cohorts: number }[];
    } | null;
    e6: {
      tier: string;
      contrasts: {
        trial_id: string;
        inn: string;
        ada_target: string;
        sc: number[];
        iv: number[];
        sc_median_pct: number;
        iv_median_pct: number;
        difference_pp: number;
        all_arms_small: boolean;
      }[];
    } | null;
    e7: { cohorts: number[] };
    e8: {
      state: "ready" | "unavailable";
      diagnostics: Record<string, number> | null;
      groups: {
        level: string;
        group_id: string;
        exposure: string;
        percent: number | null;
        n: number | null;
      }[];
    };
    controls: {
      exploratory: boolean;
      facets: { key: string; options: { value: string; label: string }[] }[];
      chips: { key: string; label: string; remove_href: string }[];
      reset_href: string;
    };
  };
  focus: { entries: FocusEntry[]; selected: { kind: string; value: string } | null };
}

let current: TherapeuticData | null = null;
let charts: ECharts[] = [];
let selectedFocus: { kind: string; value: string } | null = null;
let focusSelection = new Set<number>();
let retried = false;
let loadSequence = 0;
let staleVersion: string | null = null;
type ChartSeries = { values: (number | number[] | null)[]; refs: number[] };
const chartSources = new WeakMap<ECharts, ChartSeries[]>();

//: Enhanced data requests give up after this many milliseconds (AC8).
const LOAD_TIMEOUT_MS = 5_000;

//: The frozen focus kinds and comparison vocabulary of the detail page.
const FOCUS_KINDS = ["trial", "product", "indication", "route", "year"];
const COMPARISON_MODES = ["head-to-head", "originator-only", "both"];

function element<T extends HTMLElement>(id: string): T | null {
  return document.getElementById(id) as T | null;
}

function announce(message: string): void {
  const status = element("charts-status");
  if (status) status.textContent = message;
}

function dataUrl(): string {
  const base = document.querySelector<HTMLElement>("[data-therapeutics-detail]");
  const slug = base?.dataset.slug ?? window.location.pathname.replace(/\/$/, "").split("/").pop();
  return `/therapeutics/${encodeURIComponent(slug ?? "")}/data${window.location.search}`;
}

// --- Linked focus ----------------------------------------------------------

function yearRange(value: string): [number, number] | null {
  const match = /^([0-9]{4})\.\.([0-9]{4})$/.exec(value);
  if (!match) return null;
  return [Number(match[1]), Number(match[2])];
}

function focusRefs(kind: string, value: string): number[] {
  if (!current) return [];
  const range = kind === "year" ? yearRange(value) : null;
  const refs = new Set<number>();
  for (const entry of current.focus.entries) {
    if (entry.kind !== kind) continue;
    if (range) {
      const year = Number(entry.value);
      if (year < range[0] || year > range[1]) continue;
    } else if (entry.value !== value) {
      continue;
    }
    for (const ref of entry.observations) refs.add(ref);
  }
  return [...refs].sort((left, right) => left - right);
}

const FOCUS_MARK_SELECTOR = "[data-focus-refs]";

function clearFocusMarks(): void {
  for (const marked of document.querySelectorAll(`[${FOCUS_MATCH_ATTRIBUTE}]`)) {
    marked.removeAttribute(FOCUS_MATCH_ATTRIBUTE);
  }
  for (const pressed of document.querySelectorAll("[data-focus-selector][aria-pressed='true']")) {
    pressed.setAttribute("aria-pressed", "false");
  }
  focusCharts(null);
}

function markRefs(target: Element, refs: number[]): void {
  const hits = refs.filter((ref) => focusSelection.has(ref)).length;
  const state = hits === refs.length ? "true" : hits === 0 ? "none" : "partial";
  target.setAttribute(FOCUS_MATCH_ATTRIBUTE, state);
}

export function applyFocus(kind: string, value: string): void {
  // Reactivating the active token clears it.
  if (selectedFocus?.kind === kind && selectedFocus.value === value) {
    clearFocus();
    return;
  }
  clearFocusMarks();
  selectedFocus = { kind, value };
  const refs = focusRefs(kind, value);
  focusSelection = new Set(refs);

  // Every mark is judged by its own constituent references: a row that holds
  // several cohorts can be full, partial or none.
  for (const mark of document.querySelectorAll(FOCUS_MARK_SELECTOR)) {
    const constituent = (mark.getAttribute("data-focus-refs") ?? "")
      .split(",")
      .filter((part) => part !== "")
      .map(Number);
    if (constituent.length) markRefs(mark, constituent);
  }
  focusCharts(focusSelection);

  for (const selector of document.querySelectorAll<HTMLElement>("[data-focus-selector]")) {
    const matches =
      selector.dataset.focusKind === kind && selector.dataset.focusValue === value;
    selector.setAttribute("aria-pressed", matches ? "true" : "false");
  }
  const status = element("linked-focus-status");
  if (status) {
    status.textContent = `Focus: ${kind} = ${value} (${refs.length} selected ${
      refs.length === 1 ? "row" : "rows"
    }).`;
  }
  announce(`Focus: ${kind} = ${value}. ${refs.length} selected rows are highlighted.`);
}

function clearFocus(): void {
  clearFocusMarks();
  selectedFocus = null;
  const status = element("linked-focus-status");
  if (status) status.textContent = "No focus selected.";
  announce("Focus cleared. Filters and totals are unchanged.");
}

function bindFocusForms(): void {
  for (const form of document.querySelectorAll<HTMLFormElement>(".focus-form")) {
    form.addEventListener("submit", (event) => {
      // Until a validated enhanced view exists (initial loading, failure,
      // retry or a latched dataset change) the native form is the complete
      // fallback and submits exactly as it does without scripting.
      if (current === null) return;
      event.preventDefault();
      const kind = form.querySelector<HTMLInputElement>("input[name='focus_kind']")?.value;
      const value = form.querySelector<HTMLSelectElement>("select[name='focus_value']")?.value;
      if (kind && value) applyFocus(kind, value);
    });
  }
  element("linked-focus-clear")?.addEventListener("click", (event) => {
    event.preventDefault();
    clearFocus();
  });
}

// --- Filter history --------------------------------------------------------

function canonicalForm(pairs: Iterable<[string, string]>): string {
  const kept: [string, string][] = [];
  for (const [key, value] of pairs) {
    if (!(FILTER_PARAMS as readonly string[]).includes(key)) continue;
    if (value === "") continue;
    if (key === "comparison" && value === "both") continue;
    kept.push([key, value]);
  }
  kept.sort((left, right) => left[0].localeCompare(right[0]));
  return new URLSearchParams(kept).toString();
}

function currentCanonical(): string {
  if (current) return canonicalForm(Object.entries(current.query));
  return canonicalForm(new URLSearchParams(window.location.search));
}

function bindHistoryForms(): void {
  for (const id of ["therapeutic-filters", "e4-mode-form"]) {
    const form = element<HTMLFormElement>(id);
    if (!form) continue;
    form.addEventListener("submit", (event) => {
      const pairs: [string, string][] = [];
      new FormData(form).forEach((value, key) => pairs.push([key, String(value)]));
      const submitted = canonicalForm(pairs);
      if (submitted === currentCanonical()) {
        // Unchanged Apply: no navigation, no history entry.
        event.preventDefault();
        announce("No filter change; the current state and history are unchanged.");
        return;
      }
      // A committed change navigates once. The server canonicalises it, so
      // Back/Forward re-request exactly the visited state.
      announce("Applying filters.");
    });
  }
}

// --- Charts ----------------------------------------------------------------

function literalObservation(observation: Observation): string {
  const label = observation.trade_name ?? observation.product_id ?? "Cohort";
  const rate = observation.rate_pct === null ? "not reported" : `${observation.rate_pct.toFixed(2)}%`;
  return `${label}: ${observation.x ?? "?"}/${observation.n ?? "?"} (${rate})`;
}

function observationByRef(data: TherapeuticData): Map<number, Observation> {
  return new Map(data.observations.map((observation) => [observation.source_index, observation]));
}

function focusCharts(selection: Set<number> | null): void {
  for (const chart of charts) {
    const sources = chartSources.get(chart);
    if (!sources) continue;
    chart.setOption({
      series: sources.map((source) => ({
        data: source.values.map((value, index) => ({
          value,
          itemStyle:
            selection && !selection.has(source.refs[index])
              ? // A nonmatch stays visible: the neutral mark colour reaches the
                // non-text contrast floor in both themes instead of fading.
                { color: "#8a8a8a", opacity: 1 }
              : { opacity: 1 },
        })),
      })),
    });
  }
}

function renderCharts(data: TherapeuticData): void {
  const byRef = observationByRef(data);
  const e3 = element("chart-e3");
  if (e3 && data.panels.e3.exposed.observations.length) {
    const refs = data.panels.e3.exposed.observations;
    const rows = refs.map((ref) => byRef.get(ref)).filter((item): item is Observation => !!item);
    const chart = init(e3, null, { renderer: "svg" }) as ECharts;
    chart.setOption({
      animation: false,
      tooltip: {
        renderMode: "richText",
        confine: true,
        trigger: "item",
        formatter: (params: unknown) =>
          literalObservation(rows[(params as { dataIndex: number }).dataIndex]),
      },
      grid: { left: 0, right: 0, top: 4, bottom: 4, containLabel: false },
      xAxis: {
        type: "category",
        data: rows.map((_, index) => `#${index + 1}`),
        axisLabel: { show: false },
      },
      yAxis: { type: "value", max: 100, axisLabel: { show: false } },
      series: [
        {
          type: "bar",
          data: rows.map((row) => row.rate_pct),
        },
      ],
    });
    chartSources.set(chart, [
      { values: rows.map((row) => row.rate_pct), refs: rows.map((row) => row.source_index) },
    ]);
    chart.on("click", (params: { dataIndex: number }) => {
      const observation = rows[params.dataIndex];
      const entry = data.focus.entries.find(
        (item) => item.kind === "trial" && item.observations.includes(observation.source_index),
      );
      if (entry) applyFocus("trial", entry.value);
      else if (observation.product_id) applyFocus("product", observation.product_id);
    });
    charts.push(chart);
  }
  const e5 = element("chart-e5");
  if (e5 && data.panels.e5) {
    const categories = data.panels.e5.categories;
    const chart = init(e5, null, { renderer: "svg" }) as ECharts;
    const seriesData = categories.map((category) => {
      const observed = category.observations
        .map((ref) => byRef.get(ref))
        .filter(
          (item): item is Observation =>
            !!item && item.n !== null && item.rate_pct !== null,
        );
      return {
        category,
        observed,
        values: observed.map(
          (observation) => [observation.n as number, observation.rate_pct as number],
        ),
      };
    });
    chart.setOption({
      animation: false,
      tooltip: { renderMode: "richText", confine: true, trigger: "item" },
      legend: { show: false },
      grid: { left: 0, right: 0, top: 4, bottom: 4, containLabel: false },
      xAxis: { type: "value", axisLabel: { show: false } },
      yAxis: { type: "value", max: 100, axisLabel: { show: false } },
      series: seriesData.map(({ category, values }) => ({
        type: "scatter",
        name: category.label,
        data: values,
      })),
    });
    chartSources.set(
      chart,
      seriesData.map(({ observed, values }) => ({
        values,
        refs: observed.map((observation) => observation.source_index),
      })),
    );
    chart.on("click", (params: { seriesName?: string }) => {
      const category = categories.find((item) => item.label === params.seriesName);
      if (category) applyFocus("indication", category.key);
    });
    charts.push(chart);
  }
  renderChartSelectors(data);
}

function trialByRef(data: TherapeuticData): Map<number, string> {
  const trials = new Map<number, string>();
  for (const trial of data.panels.e2.trials) {
    for (const cohort of trial.cohorts) {
      for (const ref of [cohort.selected, ...cohort.timepoints]) trials.set(ref, trial.trial_id);
    }
  }
  return trials;
}

function detailPairs(data: TherapeuticData, observation: Observation): [string, string][] {
  const trial = trialByRef(data).get(observation.source_index) ?? "Not reported";
  const arm = observation.cohort_key?.[1] ?? "Not reported";
  const target = observation.cohort_key?.[2] ?? "Not reported";
  const bounds = observation.wilson95_pct;
  return [
    ["Trial", trial],
    ["Arm", arm],
    ["ADA target", target],
    ["Partition", observation.exposure === "naive" ? "Therapeutic-naive baseline" : "Therapeutic exposed"],
    ["Selected timepoint", observation.timepoint_text ?? "Not reported"],
    ["ADA x / n", `${observation.x ?? "unavailable"} / ${observation.n ?? "unavailable"}`],
    [
      "ADA frequency at a timepoint",
      observation.rate_pct === null ? "unavailable" : `${observation.rate_pct.toFixed(2)}%`,
    ],
    [
      "Wilson 95%",
      bounds === null ? "unavailable" : `${bounds[0].toFixed(2)}%–${bounds[1].toFixed(2)}%`,
    ],
    ["Assay reporting", observation.assay_state],
    [
      "NAb evidence",
      `${observation.nab.state}: ${observation.nab.x ?? "unavailable"} / ${observation.nab.n ?? "unavailable"}`,
    ],
    ["ADA titer reporting", observation.ada_titer.state],
    ["NAb titer reporting", observation.nab_titer.state],
    ["Hypersensitivity reporting", observation.hypersensitivity.state],
    ["PK impact", observation.pk_impact.source_text ?? observation.pk_impact.state],
    ["Efficacy impact", observation.efficacy_impact.source_text ?? observation.efficacy_impact.state],
    ["Source", observation.source?.identifier ?? "Not reported"],
  ];
}

function showChartDetail(data: TherapeuticData, observation: Observation): void {
  const region = element("chart-detail");
  if (!region) return;
  const title = element("chart-detail-heading");
  const body = element("chart-detail-body");
  const source = element<HTMLAnchorElement>("chart-detail-source");
  if (title) {
    title.textContent = `Cohort details for source row ${observation.source_index}`;
  }
  if (body) {
    body.replaceChildren();
    for (const [label, value] of detailPairs(data, observation)) {
      const term = document.createElement("dt");
      term.textContent = label;
      const description = document.createElement("dd");
      // Source text stays literal text, never markup.
      description.textContent = value;
      body.append(term, description);
    }
  }
  if (source) {
    const href = observation.source?.href ?? null;
    source.hidden = href === null;
    if (href !== null) source.setAttribute("href", href);
  }
  region.hidden = false;
  element<HTMLButtonElement>("chart-detail-close")?.focus();
}

function renderChartSelectors(data: TherapeuticData): void {
  const list = element("chart-selectors");
  if (!list) return;
  list.replaceChildren();
  const seen = new Set<string>();
  const add = (kind: string, value: string, label: string, item: HTMLElement): void => {
    const key = `${kind}:${value}`;
    if (seen.has(key)) return;
    seen.add(key);
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("data-focus-selector", "true");
    button.dataset.focusKind = kind;
    button.dataset.focusValue = value;
    button.setAttribute("aria-pressed", "false");
    button.textContent = label;
    button.addEventListener("click", () => applyFocus(kind, value));
    item.append(button);
  };
  const addDetails = (item: Element | null, observation: Observation, label: string): void => {
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("data-chart-details", String(observation.source_index));
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-controls", "chart-detail");
    button.textContent = label;
    button.addEventListener("click", () => {
      for (const open of document.querySelectorAll("[data-chart-details][aria-expanded='true']")) {
        open.setAttribute("aria-expanded", "false");
      }
      button.setAttribute("aria-expanded", "true");
      showChartDetail(data, observation);
    });
    (item ?? list).append(button);
  };
  const byRef = observationByRef(data);
  const represented = new Set(data.observations.map((observation) => observation.source_index));
  for (const category of data.panels.e5?.categories ?? []) {
    const item = document.createElement("li");
    add("indication", category.key, `Focus indication ${category.label}`, item);
    // A composite category mark lists every contributing cohort so details on
    // a composite stay selectable with keyboard or touch.
    for (const ref of category.observations) {
      const observation = byRef.get(ref);
      if (observation) {
        addDetails(item, observation, `Details cohort ${observation.source_index} in ${category.label}`);
      }
    }
    if (item.childElementCount) list.append(item);
  }
  // Every dimension represented in the current view gets a named control next
  // to the charts; a year range is offered as an explicit token so dragging is
  // never required.
  const representedYears: string[] = [];
  for (const entry of data.focus.entries) {
    if (!entry.observations.some((ref) => represented.has(ref))) continue;
    if (entry.kind === "indication") continue;
    const item = document.createElement("li");
    if (entry.kind === "year") {
      if (!representedYears.includes(entry.value)) representedYears.push(entry.value);
      add("year", `${entry.value}..${entry.value}`, `Focus year ${entry.value}`, item);
      if (item.childElementCount) list.append(item);
      continue;
    }
    add(entry.kind, entry.value, `Focus ${entry.kind} ${entry.value}`, item);
    for (const ref of entry.observations) {
      if (!represented.has(ref)) continue;
      const observation = byRef.get(ref);
      if (observation) addDetails(item, observation, `Details cohort ${ref}`);
    }
    if (item.childElementCount) list.append(item);
  }
  // A real multi-year range is a named control too, so no drag or typing is
  // required to focus an interval.
  representedYears.sort();
  for (let start = 0; start < representedYears.length; start += 1) {
    for (let end = start + 1; end < representedYears.length; end += 1) {
      const low = representedYears[start];
      const high = representedYears[end];
      const rangeItem = document.createElement("li");
      add("year", `${low}..${high}`, `Focus years ${low}\u2013${high}`, rangeItem);
      if (rangeItem.childElementCount) list.append(rangeItem);
    }
  }
}

// --- Load, recovery and wiring --------------------------------------------

function showRecovery(message: string): void {
  const region = element("therapeutic-recovery");
  const text = element("therapeutic-recovery-message");
  if (text) text.textContent = message;
  if (region) region.hidden = false;
}

function hideRecovery(): void {
  const region = element("therapeutic-recovery");
  if (region) region.hidden = true;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isNumberArray(value: unknown): value is number[] {
  return Array.isArray(value) && value.every(isFiniteNumber);
}

function isNullableNumber(value: unknown): boolean {
  return value === null || isFiniteNumber(value);
}

function isNullableString(value: unknown): boolean {
  return value === null || typeof value === "string";
}

function refsClosed(refs: number[], known: Set<number>): boolean {
  return refs.every((ref) => known.has(ref));
}

//: The exact frozen wire keys of one Observation (view_version 1).
const OBSERVATION_KEYS = [
  "source_index",
  "cohort_key",
  "exposure",
  "product_id",
  "trade_name",
  "trial_start_date",
  "arm_description",
  "timepoint_text",
  "start_year",
  "horizon_days",
  "indication",
  "route",
  "indication_description",
  "population",
  "dose_text",
  "schedule_text",
  "co_medication",
  "assay_description",
  "assay_sensitivity",
  "x",
  "n",
  "rate_pct",
  "source_rate_pct",
  "discrepancy_pp",
  "small",
  "source",
  "assay_state",
  "nab",
  "ada_titer",
  "nab_titer",
  "hypersensitivity",
  "pk_impact",
  "efficacy_impact",
  "wilson95_pct",
] as const;

const OBSERVATION_STRING_KEYS = [
  "product_id",
  "trade_name",
  "trial_start_date",
  "arm_description",
  "timepoint_text",
  "start_year",
  "indication",
  "route",
  "indication_description",
  "population",
  "dose_text",
  "schedule_text",
  "co_medication",
  "assay_description",
  "assay_sensitivity",
] as const;

function hasExactKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  const actual = Object.keys(value);
  return actual.length === keys.length && keys.every((key) => key in value);
}

function isNonNegativeInteger(value: unknown): boolean {
  return Number.isInteger(value) && (value as number) >= 0;
}

function inPct(value: unknown): boolean {
  return isFiniteNumber(value) && value >= 0 && value <= 100;
}

function validSource(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["type", "identifier", "href"])) return false;
  if (!isNullableString(value.type) || !isNullableString(value.identifier)) return false;
  if (!isNullableString(value.href)) return false;
  return value.href === null || String(value.href).startsWith("https://");
}

function validTiter(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["state", "n", "average_text"])) return false;
  if (!["reported", "not_tested", "not_reported"].includes(String(value.state))) return false;
  if (value.n !== null && !isNonNegativeInteger(value.n)) return false;
  return isNullableString(value.average_text);
}

function validImpact(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["state", "source_text"])) return false;
  if (!["documented", "investigated_without_effect", "inconclusive", "not_reported"].includes(String(value.state))) {
    return false;
  }
  return isNullableString(value.source_text);
}

function validObservation(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, OBSERVATION_KEYS)) return false;
  if (!isNonNegativeInteger(value.source_index)) return false;
  for (const key of OBSERVATION_STRING_KEYS) {
    if (!isNullableString(value[key])) return false;
  }
  if (!Array.isArray(value.cohort_key) || value.cohort_key.length === 0) return false;
  if (!value.cohort_key.every((part) => typeof part === "string")) return false;
  if (value.exposure !== "exposed" && value.exposure !== "naive") return false;
  for (const key of ["x", "n"]) {
    if (value[key] !== null && !isNonNegativeInteger(value[key])) return false;
  }
  if (isNonNegativeInteger(value.x) && isNonNegativeInteger(value.n)) {
    if ((value.x as number) > (value.n as number)) return false;
  }
  if (value.rate_pct !== null) {
    if (!inPct(value.rate_pct)) return false;
    if (!isNonNegativeInteger(value.x) || !isNonNegativeInteger(value.n)) return false;
    if ((value.n as number) > 0) {
      const expected = (100 * (value.x as number)) / (value.n as number);
      if (Math.abs(expected - (value.rate_pct as number)) > 0.05) return false;
    }
  }
  if (value.source_rate_pct !== null && !inPct(value.source_rate_pct)) return false;
  if (value.discrepancy_pp !== null && !isFiniteNumber(value.discrepancy_pp)) return false;
  if (value.horizon_days !== null && !isNonNegativeInteger(value.horizon_days)) return false;
  if (value.small !== null && typeof value.small !== "boolean") return false;
  if (!validSource(value.source)) return false;
  if (typeof value.assay_state !== "string" || value.assay_state === "") return false;

  if (!isRecord(value.nab) || !hasExactKeys(value.nab, ["state", "x", "n", "source_pct", "detection_text"])) {
    return false;
  }
  if (typeof value.nab.state !== "string" || value.nab.state === "") return false;
  for (const key of ["x", "n"]) {
    if (value.nab[key] !== null && !isNonNegativeInteger(value.nab[key])) return false;
  }
  if (value.nab.source_pct !== null && !inPct(value.nab.source_pct)) return false;
  if (!isNullableString(value.nab.detection_text)) return false;
  if (!validTiter(value.ada_titer) || !validTiter(value.nab_titer)) return false;
  if (!isRecord(value.hypersensitivity) || !hasExactKeys(value.hypersensitivity, ["state", "source_pct"])) {
    return false;
  }
  if (typeof value.hypersensitivity.state !== "string" || value.hypersensitivity.state === "") {
    return false;
  }
  if (value.hypersensitivity.source_pct !== null && !inPct(value.hypersensitivity.source_pct)) {
    return false;
  }
  if (!validImpact(value.pk_impact) || !validImpact(value.efficacy_impact)) return false;
  if (value.wilson95_pct !== null) {
    const bounds = value.wilson95_pct;
    if (!Array.isArray(bounds) || bounds.length !== 2) return false;
    if (!inPct(bounds[0]) || !inPct(bounds[1])) return false;
    if ((bounds[0] as number) > (bounds[1] as number)) return false;
    if (value.rate_pct !== null) {
      const rate = value.rate_pct as number;
      if (rate < (bounds[0] as number) - 0.05 || rate > (bounds[1] as number) + 0.05) return false;
    }
  }
  return true;
}

function sameRefSet(left: number[], right: number[]): boolean {
  const a = new Set(left);
  const b = new Set(right);
  if (a.size !== b.size) return false;
  for (const ref of a) if (!b.has(ref)) return false;
  return true;
}

function validE1(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["inn", "inn_labels", "products", "case_variants"])) {
    return false;
  }
  if (typeof value.inn !== "string" || value.inn === "") return false;
  if (!Array.isArray(value.inn_labels) || !value.inn_labels.every((label) => typeof label === "string")) {
    return false;
  }
  if (!Array.isArray(value.products)) return false;
  const ids = new Set<string>();
  for (const product of value.products) {
    if (!isRecord(product) || typeof product.product_id !== "string" || product.product_id === "") {
      return false;
    }
    // Product attributes are the fixed E1 field set; each is present and is
    // either a string or null.
    for (const [key, item] of Object.entries(product)) {
      if (key === "trade_names" || key === "related" || key === "product_id") continue;
      if (!isNullableString(item)) return false;
    }
    if (ids.has(product.product_id)) return false;
    ids.add(product.product_id);
    if (!Array.isArray(product.trade_names)) return false;
    if (!product.trade_names.every((name) => typeof name === "string")) return false;
    if (!Array.isArray(product.related)) return false;
    for (const relation of product.related) {
      if (!isRecord(relation) || typeof relation.product_id !== "string") return false;
      if (typeof relation.role !== "string" || !isNullableString(relation.href)) return false;
      if (typeof relation.href === "string" && !relation.href.startsWith("/")) return false;
    }
  }
  if (!Array.isArray(value.case_variants)) return false;
  let previous = "";
  for (const variant of value.case_variants) {
    if (!isRecord(variant) || typeof variant.field !== "string") return false;
    // The frozen wire orders case variants by field key.
    if (variant.field < previous) return false;
    previous = variant.field;
    if (!Array.isArray(variant.values)) return false;
    if (!variant.values.every((item) => typeof item === "string")) return false;
  }
  return true;
}

function validE8(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["state", "diagnostics", "groups"])) return false;
  if (value.state !== "ready" && value.state !== "unavailable") return false;
  if (value.diagnostics !== null) {
    if (!isRecord(value.diagnostics)) return false;
    if (!Object.values(value.diagnostics).every(isNonNegativeInteger)) return false;
  }
  if (value.state === "unavailable" && (value.diagnostics !== null || (value.groups as unknown[]).length)) {
    return false;
  }
  if (value.state === "ready" && value.diagnostics === null) return false;
  if (!Array.isArray(value.groups)) return false;
  const seen = new Set<string>();
  for (const group of value.groups) {
    if (!isRecord(group)) return false;
    if (!hasExactKeys(group, ["level", "group_id", "exposure", "percent", "n"])) return false;
    if (typeof group.level !== "string" || typeof group.group_id !== "string") return false;
    if (group.exposure !== "exposed" && group.exposure !== "naive") return false;
    if (group.percent !== null && !inPct(group.percent)) return false;
    if (group.n !== null && !isNonNegativeInteger(group.n)) return false;
    if (seen.has(group.group_id)) return false;
    seen.add(group.group_id);
  }
  return true;
}

function validControls(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["exploratory", "facets", "chips", "reset_href"])) {
    return false;
  }
  if (typeof value.exploratory !== "boolean") return false;
  if (typeof value.reset_href !== "string" || !value.reset_href.startsWith("/")) return false;
  if (!Array.isArray(value.facets)) return false;
  for (const facet of value.facets) {
    if (!isRecord(facet) || !hasExactKeys(facet, ["key", "options"])) return false;
    if (typeof facet.key !== "string" || !Array.isArray(facet.options)) return false;
    for (const option of facet.options) {
      if (!isRecord(option) || !hasExactKeys(option, ["value", "label"])) return false;
      if (typeof option.value !== "string" || typeof option.label !== "string") return false;
    }
  }
  if (!Array.isArray(value.chips)) return false;
  for (const chip of value.chips) {
    if (!isRecord(chip) || !hasExactKeys(chip, ["key", "label", "remove_href"])) return false;
    if (typeof chip.key !== "string" || typeof chip.label !== "string") return false;
    if (typeof chip.remove_href !== "string" || !chip.remove_href.startsWith("/")) return false;
  }
  return true;
}

function validPanels(panels: unknown, known: Set<number>, observations: Observation[]): boolean {
  if (!isRecord(panels)) return false;
  if (!hasExactKeys(panels, ["kpi", "e1", "e2", "e3", "e4", "e5", "e6", "e7", "e8", "controls"])) {
    return false;
  }
  if (!validE1(panels.e1) || !validE8(panels.e8) || !validControls(panels.controls)) return false;

  const kpi = panels.kpi;
  if (
    !isRecord(kpi) ||
    !hasExactKeys(kpi, [
      "trials",
      "exposed_cohorts",
      "patients_analyzed",
      "naive_cohorts",
      "exposed",
      "naive",
    ])
  ) {
    return false;
  }
  for (const key of ["trials", "exposed_cohorts", "patients_analyzed"]) {
    if (!isNonNegativeInteger(kpi[key])) return false;
  }
  if (kpi.naive_cohorts !== null && !isNonNegativeInteger(kpi.naive_cohorts)) return false;
  if (!isNumberArray(kpi.exposed) || !isNumberArray(kpi.naive)) return false;
  if (!refsClosed(kpi.exposed, known) || !refsClosed(kpi.naive, known)) return false;
  if (kpi.exposed.length !== kpi.exposed_cohorts) return false;
  if (kpi.naive.length !== (kpi.naive_cohorts ?? 0)) return false;

  const e2 = panels.e2;
  if (!isRecord(e2) || !hasExactKeys(e2, ["tier", "trials"]) || !Array.isArray(e2.trials)) return false;
  const selected = new Set<number>();
  for (const trial of e2.trials) {
    if (!isRecord(trial) || typeof trial.trial_id !== "string" || !Array.isArray(trial.cohorts)) {
      return false;
    }
    for (const cohort of trial.cohorts) {
      if (!isRecord(cohort) || !hasExactKeys(cohort, ["selected", "timepoints"])) return false;
      if (!isFiniteNumber(cohort.selected) || !isNonNegativeInteger(cohort.selected)) return false;
      if (!isNumberArray(cohort.timepoints)) return false;
      if (!known.has(cohort.selected) || !refsClosed(cohort.timepoints, known)) return false;
      if (selected.has(cohort.selected)) return false;
      selected.add(cohort.selected);
      if (!cohort.timepoints.includes(cohort.selected)) return false;
    }
  }

  const e3 = panels.e3;
  if (
    !isRecord(e3) ||
    !hasExactKeys(e3, ["baseline_enabled", "exposed", "naive", "pre_existing_observed", "tier"])
  ) {
    return false;
  }
  if (typeof e3.baseline_enabled !== "boolean" || typeof e3.pre_existing_observed !== "boolean") {
    return false;
  }
  for (const partition of [e3.exposed, e3.naive]) {
    if (!isRecord(partition) || !hasExactKeys(partition, ["cohorts", "observations"])) return false;
    if (!isNonNegativeInteger(partition.cohorts) || !isNumberArray(partition.observations)) return false;
    if (!refsClosed(partition.observations, known)) return false;
    if (partition.observations.length !== partition.cohorts) return false;
  }
  const exposed = (e3.exposed as Record<string, unknown>).observations as number[];
  const naive = (e3.naive as Record<string, unknown>).observations as number[];
  if (!sameRefSet(exposed, kpi.exposed) || !sameRefSet(naive, kpi.naive)) return false;
  if (new Set([...exposed, ...naive]).size !== exposed.length + naive.length) return false;
  if (!e3.baseline_enabled && (naive.length !== 0 || kpi.naive_cohorts !== null)) return false;
  // The KPI totals are exactly the selected exposed cohort denominators.
  const byRef = new Map(observations.map((observation) => [observation.source_index, observation]));
  const patients = exposed.reduce((total, ref) => total + (byRef.get(ref)?.n ?? 0), 0);
  if (patients !== kpi.patients_analyzed) return false;
  const trials = new Set(exposed.map((ref) => byRef.get(ref)?.cohort_key?.[0] ?? String(ref)));
  if (Number(kpi.trials) > trials.size) return false;

  const e4 = panels.e4;
  if (e4 !== null) {
    if (
      !isRecord(e4) ||
      !hasExactKeys(e4, ["mode", "head_to_head_tier", "originator_only_tier", "head_to_head", "originator_only"])
    ) {
      return false;
    }
    if (!COMPARISON_MODES.includes(String(e4.mode))) return false;
    if (!isNumberArray(e4.originator_only) || !refsClosed(e4.originator_only, known)) return false;
    if (!Array.isArray(e4.head_to_head)) return false;
    for (const pair of e4.head_to_head) {
      if (
        !isRecord(pair) ||
        !hasExactKeys(pair, [
          "trial_id",
          "year",
          "ada_target",
          "biosimilar_id",
          "reference_id",
          "biosimilar",
          "reference",
          "difference_pp",
        ])
      ) {
        return false;
      }
      if (typeof pair.trial_id !== "string" || typeof pair.ada_target !== "string") return false;
      if (!isNonNegativeInteger(pair.biosimilar) || !isNonNegativeInteger(pair.reference)) return false;
      if (pair.biosimilar === pair.reference) return false;
      if (!known.has(pair.biosimilar) || !known.has(pair.reference)) return false;
      if (!isFiniteNumber(pair.difference_pp)) return false;
      const bio = byRef.get(pair.biosimilar as number)?.rate_pct;
      const ref = byRef.get(pair.reference as number)?.rate_pct;
      // The difference is exactly biosimilar minus reference whenever both
      // plotted rates exist; a missing rate is never treated as zero.
      if (typeof bio === "number" && typeof ref === "number") {
        if (Math.abs(bio - ref - (pair.difference_pp as number)) > 0.05) return false;
      }
    }
  }

  const e5 = panels.e5;
  if (e5 !== null) {
    if (!isRecord(e5) || !hasExactKeys(e5, ["tier", "categories"]) || !Array.isArray(e5.categories)) {
      return false;
    }
    const keys = new Set<string>();
    for (const category of e5.categories) {
      if (!isRecord(category) || !hasExactKeys(category, ["key", "label", "observations", "cohorts"])) {
        return false;
      }
      if (typeof category.key !== "string" || typeof category.label !== "string") return false;
      if (keys.has(category.key)) return false;
      keys.add(category.key);
      if (!isNumberArray(category.observations) || !refsClosed(category.observations, known)) {
        return false;
      }
      if (category.observations.length !== category.cohorts) return false;
      if (!category.observations.length) return false;
      // A category is an exposed partition grouping only.
      if (!category.observations.every((ref) => byRef.get(ref)?.exposure === "exposed")) return false;
    }
  }

  const e6 = panels.e6;
  if (e6 !== null) {
    if (
      !isRecord(e6) ||
      !hasExactKeys(e6, ["tier", "matched_trials", "contrasts"]) ||
      !isNonNegativeInteger(e6.matched_trials) ||
      !Array.isArray(e6.contrasts)
    ) {
      return false;
    }
    for (const contrast of e6.contrasts) {
      if (
        !isRecord(contrast) ||
        !hasExactKeys(contrast, [
          "trial_id",
          "inn",
          "ada_target",
          "sc",
          "iv",
          "sc_median_pct",
          "iv_median_pct",
          "difference_pp",
          "all_arms_small",
        ])
      ) {
        return false;
      }
      if (!isNumberArray(contrast.sc) || !isNumberArray(contrast.iv)) return false;
      if (!contrast.sc.length || !contrast.iv.length) return false;
      if (!refsClosed([...contrast.sc, ...contrast.iv], known)) return false;
      if (typeof contrast.all_arms_small !== "boolean") return false;
      if (!inPct(contrast.sc_median_pct) || !inPct(contrast.iv_median_pct)) return false;
      if (
        Math.abs(
          Number(contrast.sc_median_pct) -
            Number(contrast.iv_median_pct) -
            Number(contrast.difference_pp),
        ) > 0.05
      ) {
        return false;
      }
    }
  }

  const e7 = panels.e7;
  if (!isRecord(e7) || !hasExactKeys(e7, ["cohorts"]) || !isNumberArray(e7.cohorts)) return false;
  if (!refsClosed(e7.cohorts, known)) return false;
  if (!sameRefSet(e7.cohorts, [...exposed, ...naive])) return false;
  if (e7.cohorts.length !== exposed.length + naive.length) return false;
  return true;
}

function validFocus(focus: unknown, known: Set<number>): boolean {
  if (!isRecord(focus) || !Array.isArray(focus.entries)) return false;
  for (const entry of focus.entries) {
    if (!isRecord(entry) || !FOCUS_KINDS.includes(String(entry.kind))) return false;
    if (typeof entry.value !== "string" || entry.value === "") return false;
    if (!isNumberArray(entry.observations) || !refsClosed(entry.observations, known)) return false;
  }
  const selected = focus.selected;
  if (selected !== null) {
    if (!isRecord(selected) || !FOCUS_KINDS.includes(String(selected.kind))) return false;
    if (typeof selected.value !== "string" || selected.value === "") return false;
  }
  return true;
}

function validQuery(query: unknown): boolean {
  if (!isRecord(query)) return false;
  const pairs: [string, string][] = [];
  for (const [key, value] of Object.entries(query)) {
    if (!(FILTER_PARAMS as readonly string[]).includes(key)) return false;
    // Every query value is a string on the frozen wire.
    if (typeof value !== "string" || value === "") return false;
    if (key === "comparison") {
      if (!COMPARISON_MODES.includes(value)) return false;
      // `comparison=both` is the default and is omitted by the canonical form;
      // an explicit default is not the canonical state and is rejected.
      if (value === "both") return false;
    }
    pairs.push([key, value]);
  }
  // The payload must describe exactly the canonical state of this page, in the
  // same order and with the same canonical omissions.
  return canonicalForm(pairs) === canonicalForm(new URLSearchParams(window.location.search));
}

function validPayload(data: TherapeuticData, slug: string): boolean {
  if (!isRecord(data)) return false;
  if (!hasExactKeys(data, ["view_version", "dataset_version", "slug", "query", "state", "observations", "panels", "focus"])) {
    return false;
  }
  if (data.view_version !== 1) return false;
  if (data.slug !== slug) return false;
  if (data.state !== "ready" && data.state !== "empty") return false;
  if (typeof data.dataset_version !== "string" || data.dataset_version === "") return false;
  if (!Array.isArray(data.observations) || !data.observations.every(validObservation)) return false;
  const observations = data.observations as Observation[];
  const known = new Set<number>();
  let previous = -1;
  for (const observation of observations) {
    // References are unique and ordered by source row.
    if (known.has(observation.source_index) || observation.source_index <= previous) return false;
    previous = observation.source_index;
    known.add(observation.source_index);
  }
  if (!validQuery(data.query)) return false;
  if (!validPanels(data.panels, known, observations)) return false;
  if (!validFocus(data.focus, known)) return false;
  // The state is genuinely empty exactly when the view selects no cohort and
  // carries no observation at all; it is ready when it selects at least one.
  const panels = data.panels as unknown as { e3: { exposed: { observations: number[] } } };
  const selected = panels.e3.exposed.observations.length;
  if (data.state === "empty" && (selected !== 0 || observations.length !== 0)) return false;
  if (data.state === "ready" && selected === 0) return false;
  return true;
}

function pageSlug(): string {
  const base = document.querySelector<HTMLElement>("[data-therapeutics-detail]");
  return base?.dataset.slug ?? window.location.pathname.replace(/\/$/, "").split("/").pop() ?? "";
}

function pageDatasetVersion(): string | null {
  const base = document.querySelector<HTMLElement>("[data-therapeutics-detail]");
  const version = base?.dataset.datasetVersion;
  return version ? version : null;
}

function hideCharts(): void {
  const section = element("therapeutic-charts");
  if (section) section.hidden = true;
}

async function load(): Promise<void> {
  const pageVersion = pageDatasetVersion();
  if (staleVersion !== null) {
    // A latched dataset change is only cleared by a real reload.
    hideCharts();
    showRecovery(
      `This page was built from dataset ${pageVersion ?? "unknown"}, but the served dataset is now ${staleVersion}. Reload the page to see current evidence.`,
    );
    return;
  }
  if (pageVersion === null) {
    hideCharts();
    showRecovery(
      "This page does not declare the dataset version it was built from, so enhanced charts stay off. Reload the page to see current evidence.",
    );
    return;
  }
  const sequence = ++loadSequence;
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, LOAD_TIMEOUT_MS);
  try {
    const response = await fetch(dataUrl(), {
      credentials: "same-origin",
      headers: { accept: "application/json" },
      signal: controller.signal,
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = (await response.json()) as TherapeuticData;
    // A superseded response never replaces a newer one.
    if (sequence !== loadSequence) return;
    if (!validPayload(data, pageSlug())) throw new Error("invalid response");
    // The latch is the server-rendered page version, never the first response,
    // so a changed dataset cannot leak stale enhanced results — even when the
    // new response selects no cohort.
    if (data.dataset_version !== pageVersion) {
      staleVersion = data.dataset_version;
      current = null;
      clearFocusMarks();
      hideCharts();
      showRecovery(
        `This page was built from dataset ${pageVersion}, but the served dataset is now ${data.dataset_version}. Reload the page to see current evidence.`,
      );
      announce("The dataset version changed; reload the page before using these charts.");
      return;
    }
    current = data;
    hideRecovery();
    const section = element("therapeutic-charts");
    if (section) section.hidden = false;
    renderCharts(data);
    const selected = data.focus.selected;
    if (selected) applyFocus(selected.kind, selected.value);
    announce(
      data.state === "empty"
        ? "Enhanced charts are ready. This view selects no cohort."
        : `Enhanced charts are ready. ${data.observations.length} referenced source rows are documented.`,
    );
  } catch (error) {
    if (sequence !== loadSequence) return;
    const message = timedOut
      ? "The data request timed out."
      : error instanceof Error
        ? error.message
        : String(error);
    showRecovery(`The enhanced view could not load its data (${message}).`);
    // No stale enhanced result may survive a failed load or retry.
    hideCharts();
    announce("The enhanced charts are unavailable; the native page above is complete.");
  } finally {
    clearTimeout(timer);
    if (sequence !== loadSequence) return;
    // One retry per activation, and the recovery control stays usable after a
    // failed retry.
    retried = false;
    const retry = element("therapeutic-retry");
    if (retry) retry.removeAttribute("aria-disabled");
  }
}

function bindRetry(): void {
  element("therapeutic-retry")?.addEventListener("click", () => {
    if (retried) return;
    retried = true;
    void load();
  });
}

function bindChartDetail(): void {
  element("chart-detail-close")?.addEventListener("click", () => {
    const region = element("chart-detail");
    if (region) region.hidden = true;
    document
      .querySelector<HTMLButtonElement>("[data-chart-details][aria-expanded='true']")
      ?.focus();
  });
}

export function start(): void {
  markEnhanced(document.documentElement);
  bindChartDetail();
  bindFocusForms();
  bindHistoryForms();
  bindRetry();
  void load();
}

if (typeof document !== "undefined") start();

// Exposed for the packaging checks and browser evidence.
export { charts, load };
export type { TherapeuticData };
