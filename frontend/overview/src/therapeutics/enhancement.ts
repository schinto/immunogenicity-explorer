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
  rate_pct: number | null;
  x: number | null;
  n: number | null;
  product_id: string | null;
  trade_name: string | null;
  indication: string | null;
  start_year: string | null;
  small: boolean | null;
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
    e3: { exposed: { observations: number[] }; naive: { observations: number[] } };
    e5: { categories: { key: string; label: string; observations: number[] }[] } | null;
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
          itemStyle: {
            opacity: selection && !selection.has(source.refs[index]) ? 0.25 : 1,
          },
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

function renderChartSelectors(data: TherapeuticData): void {
  const list = element("chart-selectors");
  if (!list) return;
  list.replaceChildren();
  const seen = new Set<string>();
  const add = (kind: string, value: string, label: string): void => {
    const key = `${kind}:${value}`;
    if (seen.has(key)) return;
    seen.add(key);
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("data-focus-selector", "true");
    button.dataset.focusKind = kind;
    button.dataset.focusValue = value;
    button.setAttribute("aria-pressed", "false");
    button.textContent = label;
    button.addEventListener("click", () => applyFocus(kind, value));
    item.append(button);
    list.append(item);
  };
  for (const category of data.panels.e5?.categories ?? []) {
    add("indication", category.key, `Focus indication ${category.label}`);
  }
  // Every dimension represented in the current view gets a named control next
  // to the charts; a year range is offered as an explicit token so dragging is
  // never required.
  const represented = new Set<string>();
  for (const observation of data.observations) {
    represented.add(String(observation.source_index));
  }
  const representedYears: string[] = [];
  for (const entry of data.focus.entries) {
    if (!entry.observations.some((ref) => represented.has(String(ref)))) continue;
    if (entry.kind === "indication") continue;
    if (entry.kind === "year") {
      if (!representedYears.includes(entry.value)) representedYears.push(entry.value);
      add("year", `${entry.value}..${entry.value}`, `Focus year ${entry.value}`);
      continue;
    }
    add(entry.kind, entry.value, `Focus ${entry.kind} ${entry.value}`);
  }
  // A real multi-year range is a named control too, so no drag or typing is
  // required to focus an interval.
  representedYears.sort();
  for (let start = 0; start < representedYears.length; start += 1) {
    for (let end = start + 1; end < representedYears.length; end += 1) {
      const low = representedYears[start];
      const high = representedYears[end];
      add("year", `${low}..${high}`, `Focus years ${low}\u2013${high}`);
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

function validObservation(value: unknown): boolean {
  if (!isRecord(value)) return false;
  if (!isFiniteNumber(value.source_index)) return false;
  for (const key of [
    "rate_pct",
    "x",
    "n",
    "source_rate_pct",
    "discrepancy_pp",
    "horizon_days",
  ]) {
    if (!isNullableNumber(value[key])) return false;
  }
  for (const key of ["product_id", "trade_name", "indication", "start_year"]) {
    if (!isNullableString(value[key])) return false;
  }
  return value.small === null || typeof value.small === "boolean";
}

function validPanels(panels: unknown, known: Set<number>): boolean {
  if (!isRecord(panels)) return false;
  const kpi = panels.kpi;
  if (!isRecord(kpi) || !isNumberArray(kpi.exposed) || !isNumberArray(kpi.naive)) return false;
  if (!refsClosed(kpi.exposed, known) || !refsClosed(kpi.naive, known)) return false;

  const e2 = panels.e2;
  if (!isRecord(e2) || !Array.isArray(e2.trials)) return false;
  for (const trial of e2.trials) {
    if (!isRecord(trial) || !Array.isArray(trial.cohorts)) return false;
    for (const cohort of trial.cohorts) {
      if (!isRecord(cohort) || !isFiniteNumber(cohort.selected)) return false;
      if (!isNumberArray(cohort.timepoints)) return false;
      if (!known.has(cohort.selected) || !refsClosed(cohort.timepoints, known)) return false;
    }
  }

  const e3 = panels.e3;
  if (!isRecord(e3) || !isRecord(e3.exposed) || !isRecord(e3.naive)) return false;
  if (!isNumberArray(e3.exposed.observations) || !isNumberArray(e3.naive.observations)) {
    return false;
  }
  if (!refsClosed(e3.exposed.observations, known) || !refsClosed(e3.naive.observations, known)) {
    return false;
  }

  const e4 = panels.e4;
  if (e4 !== null) {
    if (!isRecord(e4) || !Array.isArray(e4.head_to_head)) return false;
    if (!isNumberArray(e4.originator_only) || !refsClosed(e4.originator_only, known)) {
      return false;
    }
    for (const pair of e4.head_to_head) {
      if (!isRecord(pair) || !isFiniteNumber(pair.biosimilar) || !isFiniteNumber(pair.reference)) {
        return false;
      }
      if (!known.has(pair.biosimilar) || !known.has(pair.reference)) return false;
    }
  }

  const e5 = panels.e5;
  if (e5 !== null) {
    if (!isRecord(e5) || !Array.isArray(e5.categories)) return false;
    for (const category of e5.categories) {
      if (!isRecord(category) || typeof category.key !== "string") return false;
      if (!isNumberArray(category.observations)) return false;
      if (!refsClosed(category.observations, known)) return false;
    }
  }

  const e6 = panels.e6;
  if (e6 !== null) {
    if (!isRecord(e6) || !Array.isArray(e6.contrasts)) return false;
    for (const contrast of e6.contrasts) {
      if (!isRecord(contrast) || !isNumberArray(contrast.sc) || !isNumberArray(contrast.iv)) {
        return false;
      }
      if (!refsClosed([...contrast.sc, ...contrast.iv], known)) return false;
    }
  }

  const e7 = panels.e7;
  if (!isRecord(e7) || !isNumberArray(e7.cohorts) || !refsClosed(e7.cohorts, known)) return false;
  if (!isRecord(panels.e8) || !isRecord(panels.controls)) return false;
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
    if (typeof value !== "string" || value === "") return false;
    if (key === "comparison" && !COMPARISON_MODES.includes(value)) return false;
    pairs.push([key, value]);
  }
  // The payload must describe exactly the canonical state of this page.
  return canonicalForm(pairs) === canonicalForm(new URLSearchParams(window.location.search));
}

function validPayload(data: TherapeuticData, slug: string): boolean {
  if (data.view_version !== 1) return false;
  if (data.slug !== slug) return false;
  if (data.state !== "ready" && data.state !== "empty") return false;
  if (typeof data.dataset_version !== "string" || data.dataset_version === "") return false;
  if (!Array.isArray(data.observations) || !data.observations.every(validObservation)) return false;
  const known = new Set(data.observations.map((observation) => observation.source_index));
  if (!validQuery(data.query)) return false;
  if (!validPanels(data.panels, known)) return false;
  if (!validFocus(data.focus, known)) return false;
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

export function start(): void {
  markEnhanced(document.documentElement);
  bindFocusForms();
  bindHistoryForms();
  bindRetry();
  void load();
}

if (typeof document !== "undefined") start();

// Exposed for the packaging checks and browser evidence.
export { charts, load };
export type { TherapeuticData };
