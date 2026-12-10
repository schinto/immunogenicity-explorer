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
let latchedVersion: string | null = null;
let staleVersion: string | null = null;
type ChartSeries = { values: (number | number[] | null)[]; refs: number[] };
const chartSources = new WeakMap<ECharts, ChartSeries[]>();

//: Enhanced data requests give up after this many milliseconds.
const LOAD_TIMEOUT_MS = 10_000;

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
  if (current) return new URLSearchParams(current.query).toString();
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
  for (const entry of data.focus.entries) {
    if (!entry.observations.some((ref) => represented.has(String(ref)))) continue;
    if (entry.kind === "indication") continue;
    if (entry.kind === "year") {
      add("year", `${entry.value}..${entry.value}`, `Focus year ${entry.value}`);
      continue;
    }
    add(entry.kind, entry.value, `Focus ${entry.kind} ${entry.value}`);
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

function validPayload(data: TherapeuticData, slug: string): boolean {
  if (data.view_version !== 1) return false;
  if (data.slug !== slug) return false;
  if (data.state !== "ready" && data.state !== "empty") return false;
  if (typeof data.dataset_version !== "string" || data.dataset_version === "") return false;
  if (!Array.isArray(data.observations)) return false;
  if (!data.panels || typeof data.panels !== "object") return false;
  if (!data.focus || !Array.isArray(data.focus.entries)) return false;
  if (typeof data.query !== "object" || data.query === null) return false;
  return true;
}

function pageSlug(): string {
  const base = document.querySelector<HTMLElement>("[data-therapeutics-detail]");
  return base?.dataset.slug ?? window.location.pathname.replace(/\/$/, "").split("/").pop() ?? "";
}

async function load(): Promise<void> {
  if (staleVersion !== null) {
    // A latched dataset change is only cleared by a real reload.
    showRecovery(
      `This page was built from dataset ${latchedVersion ?? "unknown"}, but the served dataset is now ${staleVersion}. Reload the page to see current evidence.`,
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
    if (latchedVersion === null) {
      latchedVersion = data.dataset_version;
    } else if (data.dataset_version !== latchedVersion) {
      staleVersion = data.dataset_version;
      current = null;
      showRecovery(
        `This page was built from dataset ${latchedVersion}, but the served dataset is now ${data.dataset_version}. Reload the page to see current evidence.`,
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
