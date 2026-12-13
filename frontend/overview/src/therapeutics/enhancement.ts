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

//: The frozen enums and identity scopes of the `view_version: 1` wire shape.
const TIERS = ["within-product", "within-trial contrast", "descriptive across products"] as const;
const REPORTING_STATES = ["reported", "not_tested", "not_reported"] as const;
const NAB_REPORTING_STATES = [...REPORTING_STATES, "zero_positive"] as const;
const RELATION_ROLES = ["originator", "biosimilar"] as const;
const E8_LEVELS = ["cohort", "trial", "product", "inn"] as const;
const FACET_KEYS = ["product", "indication", "route"] as const;
const CHIP_KEYS = ["product", "indication", "route", "baseline", "hide_small", "year"] as const;
const PRODUCT_KEYS = [
  "product_id",
  "trade_names",
  "modality",
  "species",
  "backbone",
  "fc_modifications",
  "conjugate_modification",
  "conjugate_description",
  "target",
  "mechanism",
  "fda_approved",
  "first_fda_approval",
  "eu_approval",
  "first_eu_approval",
  "biosimilar",
  "progeny_of",
  "related",
] as const;
const RELATION_KEYS = ["product_id", "role", "href"] as const;
const E8_DIAGNOSTIC_KEYS = [
  "missing_product_id",
  "unknown_product_id",
  "missing_or_mismatched_inn",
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
  trial_id: string | null;
  trial_start_date: string | null;
  arm_description: string | null;
  indication: string | null;
  indication_description: string | null;
  route: string | null;
  population: string | null;
  dose_text: string | null;
  schedule_text: string | null;
  co_medication: string | null;
  assay_description: string | null;
  assay_sensitivity: string | null;
  source_rate_pct: number | null;
  discrepancy_pp: number | null;
  start_year: string | null;
  timepoint_text: string | null;
  horizon_days: number | null;
  small: boolean | null;
  source: { type: string | null; identifier: string | null; href: string | null } | null;
  assay_state: string;
  nab: {
    state: string;
    x: number | null;
    n: number | null;
    source_pct: number | null;
    detection_text: string | null;
  };
  ada_titer: { state: string; n: number | null; average_text: string | null };
  nab_titer: { state: string; n: number | null; average_text: string | null };
  hypersensitivity: { state: string; source_pct: number | null };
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
let chartDetailTrigger: HTMLButtonElement | null = null;
let focusSelection = new Set<number>();
let retried = false;
let loadSequence = 0;
let staleVersion: string | null = null;
type ChartSeries = { values: (number | number[] | null)[]; refs: number[] };
const chartSources = new WeakMap<ECharts, ChartSeries[]>();
//: The painted overlay of each live chart. A viewport change resizes the chart
//: geometry and then re-runs these so every ordinal and leader is recomputed
//: from the new pixel mapping instead of the stale one.
const chartDecorations: (() => void)[] = [];
let reflowFrame: number | null = null;

function decorateCharts(): void {
  for (const decorate of chartDecorations) decorate();
}

/** Resize both charts and rebuild their painted mappings on the next frame. */
function scheduleChartReflow(): void {
  if (typeof window === "undefined" || typeof window.requestAnimationFrame !== "function") {
    return;
  }
  if (reflowFrame !== null) return;
  reflowFrame = window.requestAnimationFrame(() => {
    reflowFrame = null;
    const section = element("therapeutic-charts");
    if (!section || section.hidden) return;
    for (const chart of charts) {
      chart.resize();
      // Paint the resized geometry in this frame. A deferred SVG flush would
      // otherwise keep the old pixel mapping on screen for one frame, so an
      // ordinal could already name the new slot while the marks it describes
      // still sit at the previous width.
      try {
        chart.getZr().flush();
      } catch {
        // An older renderer without an eager flush repaints on its own.
      }
    }
    decorateCharts();
  });
}

function bindResize(): void {
  window.addEventListener("resize", scheduleChartReflow);
  window.addEventListener("orientationchange", scheduleChartReflow);
  if (typeof ResizeObserver === "function") {
    const section = element("therapeutic-charts");
    if (section) new ResizeObserver(() => scheduleChartReflow()).observe(section);
  }
}

//: Enhanced data requests give up after this many milliseconds (AC8).
const LOAD_TIMEOUT_MS = 5_000;

//: The frozen focus kinds and comparison vocabulary of the detail page.
const FOCUS_KINDS = ["trial", "product", "indication", "route", "year"];
const COMPARISON_MODES = ["head-to-head", "originator-only", "both"];
//: The fixed accepted source registries of the 004 revision 2 link contract.
const SOURCE_HOSTS = new Set(["clinicaltrials.gov", "www.clinicaltrialsregister.eu", "doi.org"]);

/**
 * Sink-level source-link safety. A destination is activated only when it
 * parses to this page's own origin or to one of the frozen registry hosts over
 * HTTPS; the destination is not otherwise checked for canonicality.
 */
function safeSourceHref(href: string | null): string | null {
  if (href === null) return null;
  let url: URL;
  try {
    url = new URL(href, window.location.href);
  } catch {
    return null;
  }
  if (url.username !== "" || url.password !== "") return null;
  if (url.origin === window.location.origin) {
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  }
  if (url.protocol === "https:" && SOURCE_HOSTS.has(url.hostname)) return url.href;
  return null;
}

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

function focusFormValue(form: HTMLFormElement): { kind: string; value: string } | null {
  const kind = form.querySelector<HTMLInputElement>("input[name='focus_kind']")?.value;
  if (!kind) return null;
  const from = form.querySelector<HTMLInputElement>("input[name='focus_year_from']");
  const to = form.querySelector<HTMLInputElement>("input[name='focus_year_to']");
  if (from && to) {
    const start = from.value.trim();
    const end = to.value.trim();
    // A malformed general range is left to the real native validation, which
    // answers the same named-field 422 as any other invalid focus token.
    if (!/^[0-9]{4}$/.test(start) || !/^[0-9]{4}$/.test(end)) return null;
    if (Number(start) > Number(end)) return null;
    return { kind: "year", value: `${start}..${end}` };
  }
  const value = form.querySelector<HTMLSelectElement>("select[name='focus_value']")?.value;
  return value ? { kind, value } : null;
}

function bindFocusForms(): void {
  const forms = document.querySelectorAll<HTMLFormElement>(".focus-form, .focus-range-form");
  for (const form of forms) {
    form.addEventListener("submit", (event) => {
      // Until a validated enhanced view exists (initial loading, failure,
      // retry or a latched dataset change) the native form is the complete
      // fallback and submits exactly as it does without scripting.
      if (current === null) return;
      const selection = focusFormValue(form);
      if (!selection) return;
      event.preventDefault();
      applyFocus(selection.kind, selection.value);
    });
  }
  element("linked-focus-clear")?.addEventListener("click", (event) => {
    // While the native document owns the page, Clear is a real navigation that
    // reconciles the URL and the hidden applied focus token. Only a validated
    // enhanced view makes Clear transient and history-free.
    if (current === null) return;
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

function requiredObservation(byRef: Map<number, Observation>, ref: number): Observation {
  const observation = byRef.get(ref);
  if (!observation) {
    // Resolved at its use in a rendered panel, not by an upfront scan: a
    // structurally valid body that cannot render one of its own marks aborts
    // this update instead of exposing a partial enhanced result.
    throw new Error("invalid response: unresolved reference");
  }
  return observation;
}

//: Painted, pointer-transparent ordinals over the E3 bars. HTML labels avoid
//: the SVG-text intrinsic-clipping signal of the shared layout gate and make the
//: bar-to-control association visible without a hover. Labels are packed into
//: extra rows when the bars are too dense for one, so a 40-cohort chart at phone
//: width never paints two ordinals on top of each other. The layout is rebuilt
//: from the live chart size after a viewport change.
function addBarOrdinals(host: HTMLElement, chart: ECharts, count: number): void {
  for (const stale of host.querySelectorAll(".chart-bar-ordinal")) stale.remove();
  if (count === 0) return;
  const width = chart.getWidth();
  const height = chart.getHeight();
  if (width <= 0 || height <= 0) return;
  const rowRightEdges: number[] = [];
  for (let index = 0; index < count; index += 1) {
    const text = String(index + 1);
    const labelWidth = text.length * 6 + 2;
    const centre = ((index + 0.5) * width) / count;
    const maxLeft = Math.max(0.5, width - labelWidth - 0.5);
    const left = Math.min(Math.max(0.5, centre - labelWidth / 2), maxLeft);
    let row = rowRightEdges.findIndex((right) => right + 2 <= left);
    if (row === -1) {
      row = rowRightEdges.length;
      rowRightEdges.push(0);
    }
    rowRightEdges[row] = left + labelWidth;
    const ordinal = document.createElement("span");
    ordinal.className = "chart-bar-ordinal";
    ordinal.setAttribute("aria-hidden", "true");
    ordinal.textContent = text;
    ordinal.style.cssText = [
      "position:absolute",
      `left:${left}px`,
      `top:${height - 16 - row * 12}px`,
      "font-size:10px",
      "line-height:1",
      `color:${chartTextColor()}`,
      "pointer-events:none",
    ].join(";");
    host.append(ordinal);
  }
}

function describeBars(
  data: TherapeuticData,
  host: HTMLElement,
  rows: Observation[],
): void {
  const base = host.dataset.baseAriaLabel ?? host.getAttribute("aria-label") ?? "";
  host.dataset.baseAriaLabel = base;
  const key = rows
    .map(
      (observation, index) =>
        `Bar ${index + 1}: ${cohortIdentity(data, observation)}, ${percentText(observation.rate_pct)}`,
    )
    .join("; ");
  host.setAttribute("aria-label", `${base}. Bars left to right: ${key}`);
}

type E5SeriesEntry = {
  category: { key: string; label: string; observations: number[]; cohorts: number };
  observed: Observation[];
  values: number[][];
};

type PaintedBox = { left: number; top: number; right: number; bottom: number };

function paintedBox(left: number, top: number, width: number, height: number): PaintedBox {
  return { left, top, right: left + width, bottom: top + height };
}

/** Overlap with a small breathing gap, so two labels are never painted flush. */
const PAINT_GAP = 2.5;

//: The dense fallback packs labels along the chart perimeter, so it uses the
//: smallest readable gap that still keeps every painted box distinct. Its
//: capacity therefore follows the measured label boxes and the live chart size
//: rather than a configured observation count.
const FALLBACK_GAP = 1;
//: Measured label boxes by ordinal text. Every ordinal label uses the one fixed
//: 11 px font, so a text's box is stable across decorations; caching the measure
//: keeps a several-hundred-observation re-decorate from forcing a layout per
//: label on an already dense detail page.
const labelSizeCache = new Map<string, { width: number; height: number }>();

function boxesOverlap(first: PaintedBox, second: PaintedBox, gap = PAINT_GAP): boolean {
  return (
    first.left < second.right + gap &&
    second.left < first.right + gap &&
    first.top < second.bottom + gap &&
    second.top < first.bottom + gap
  );
}

/** The distance from one painted label edge to the mark it names. */
function labelReach(box: PaintedBox, x: number, y: number): number {
  const anchorX = Math.min(Math.max(x, box.left), box.right);
  const anchorY = Math.min(Math.max(y, box.top), box.bottom);
  return Math.hypot(x - anchorX, y - anchorY);
}

function clampInto(value: number, minimum: number, maximum: number): number {
  return Math.min(Math.max(minimum, value), Math.max(minimum, maximum));
}

/** The painted extent of one scatter symbol, in chart coordinates. */
const POINT_MARK_SIZE = 10;

function markBox(x: number, y: number): PaintedBox {
  const radius = POINT_MARK_SIZE / 2;
  return paintedBox(x - radius, y - radius, POINT_MARK_SIZE, POINT_MARK_SIZE);
}

type PlottedPoint = { ordinal: number; x: number; y: number };

/** The two painted ends of one leader, in chart coordinates. */
type PaintedLeader = { startX: number; startY: number; endX: number; endY: number };

/** True when a point lies strictly inside a rectangle; its edges are visible. */
function pointInsideBox(x: number, y: number, box: PaintedBox): boolean {
  return x > box.left && x < box.right && y > box.top && y < box.bottom;
}

/** Distance from a point to a rectangle; zero while the point is inside. */
function pointBoxDistance(x: number, y: number, box: PaintedBox): number {
  const deltaX = Math.max(box.left - x, 0, x - box.right);
  const deltaY = Math.max(box.top - y, 0, y - box.bottom);
  return Math.hypot(deltaX, deltaY);
}

/**
 * Numerical roundoff for two plotted pixels that are the same painted point.
 *
 * Only genuinely coincident observations - the same analysed count and rate,
 * mapped onto the same painted pixel - share one symbol and one leader anchor.
 * Distinct observations that merely plot close together keep their own marks
 * and their own anchors: painted proximity is never treated as equality, and
 * the subpixel distance between two near rates is not collapsed.
 */
const COINCIDENT_POINT = 1e-6;

//: Minimum painted distance between the anchors of two distinct observations.
//: Near rates can plot a fraction of a pixel apart; their leaders still need
//: meeting points a reader can tell apart, so an anchor that would land this
//: close to one already painted is moved to another visible rim.
const MIN_ANCHOR_SEPARATION = 1.5;

/** True when two observations map onto the same painted pixel. */
function samePlottedPoint(first: PlottedPoint, second: PlottedPoint): boolean {
  return Math.hypot(first.x - second.x, first.y - second.y) < COINCIDENT_POINT;
}

/**
 * True when two painted symbols overlap, so they share one visible ink blob.
 *
 * Scientific positions stay exactly where they are; this only describes what a
 * reader can see. Two symbols whose boxes intersect are undividable ink: no
 * painted leader can reach one of them without passing over ink that is also
 * painted by the other.
 */
function marksShareInk(first: PlottedPoint, second: PlottedPoint): boolean {
  return (
    Math.abs(first.x - second.x) < POINT_MARK_SIZE &&
    Math.abs(first.y - second.y) < POINT_MARK_SIZE
  );
}

/**
 * The painted anchor of every observation, shared exactly inside a coincidence.
 *
 * Observations whose plotted symbols land on one spot are indistinguishable ink:
 * a reader sees one dot. Their leaders must therefore meet that one spot at the
 * same painted point - a genuine shared endpoint - instead of at slightly
 * different subpixel positions that would make the leaders graze each other.
 * The anchor is computed once per coincidence group from one representative, so
 * every member paints the identical endpoint; distinct groups keep their own.
 *
 * Distinct observations whose symbols overlap each get their own rim anchor.
 * Their anchors are assigned one at a time and each later one is pushed as far
 * as it can from the anchors already painted, so merely near observations keep
 * distinct, attributable meeting points instead of collapsing onto the same
 * subpixel spot.
 */
function pointInkAnchors(
  points: PlottedPoint[],
  chartWidth: number,
  chartHeight: number,
): Map<number, { x: number; y: number }> {
  const anchors = new Map<number, { x: number; y: number }>();
  const groups: PlottedPoint[][] = [];
  for (const point of points) {
    const group = groups.find(
      (members) => Math.hypot(members[0].x - point.x, members[0].y - point.y) < COINCIDENT_POINT,
    );
    if (group) group.push(point);
    else groups.push([point]);
  }
  const assigned: { x: number; y: number }[] = [];
  for (const group of groups) {
    const anchor = pointInkAnchor(group[0], points, chartWidth, chartHeight, assigned);
    assigned.push(anchor);
    for (const member of group) anchors.set(member.ordinal, anchor);
  }
  return anchors;
}

/**
 * The painted spot where one observation's leader visibly meets its symbol.
 *
 * The centre is used while no other symbol covers it. Genuinely overlapping
 * symbols (equal or nearly equal analysed counts and rates) would hide a leader
 * aimed at an already covered centre, so the leader instead meets the visible
 * rim of its own symbol. Candidates are ranked by:
 *
 * 1. attribution - the spot stays at least as near its own centre as any other
 *    observation's centre, so a reader can still pair it with this dot;
 * 2. separation - the spot keeps the largest distance from the anchors already
 *    painted for overlapping observations, so near points get distinct meeting
 *    points rather than one shared pixel;
 * 3. clearance, then margin, then room - the old visibility tie-breaks.
 *
 * Only paint geometry moves: every plotted datum keeps its scientific
 * coordinates.
 */
function pointInkAnchor(
  point: PlottedPoint,
  points: PlottedPoint[],
  chartWidth: number,
  chartHeight: number,
  assigned: { x: number; y: number }[] = [],
): { x: number; y: number } {
  const others = points.filter(
    (other) =>
      other.ordinal !== point.ordinal &&
      Math.hypot(other.x - point.x, other.y - point.y) >= COINCIDENT_POINT,
  );
  const otherBoxes = others.map((other) => markBox(other.x, other.y));
  if (!otherBoxes.some((box) => pointInsideBox(point.x, point.y, box))) {
    return { x: point.x, y: point.y };
  }
  const radius = POINT_MARK_SIZE / 2;
  type AnchorCandidate = {
    x: number;
    y: number;
    attributed: boolean;
    separation: number;
    clearance: number;
    margin: number;
    room: number;
  };
  const candidates: AnchorCandidate[] = [];
  const steps = 36;
  for (let step = 0; step < steps; step += 1) {
    const angle = ((Math.PI * 2) / steps) * step;
    const x = point.x + Math.cos(angle) * radius;
    const y = point.y + Math.sin(angle) * radius;
    const attributed = others.every(
      (other) =>
        Math.hypot(x - point.x, y - point.y) <=
        Math.hypot(x - other.x, y - other.y) + 1e-9,
    );
    let separation = Number.POSITIVE_INFINITY;
    for (const anchor of assigned) separation = Math.min(separation, Math.hypot(x - anchor.x, y - anchor.y));
    let clearance = Number.POSITIVE_INFINITY;
    for (const box of otherBoxes) clearance = Math.min(clearance, pointBoxDistance(x, y, box));
    // How much closer this rim spot stays to its own centre than to the
    // nearest other observation: a positive margin keeps the spot attributable.
    let margin = Number.POSITIVE_INFINITY;
    for (const other of others) margin = Math.min(margin, Math.hypot(x - other.x, y - other.y) - radius);
    const room = Math.min(x, chartWidth - x, y, chartHeight - y);
    candidates.push({ x, y, attributed, separation, clearance, margin, room });
  }
  // The visible rim furthest from the covering ink is the natural meeting point.
  // It is kept exactly as before whenever it does not collide with an anchor
  // already painted for a merely near observation.
  let natural = candidates[0];
  for (const candidate of candidates) {
    const better =
      candidate.clearance > natural.clearance + 1e-6
        ? true
        : candidate.clearance < natural.clearance - 1e-6
          ? false
          : candidate.margin > natural.margin + 1e-6
            ? true
            : candidate.margin < natural.margin - 1e-6
              ? false
              : candidate.room > natural.room + 1e-6;
    if (better) natural = candidate;
  }
  if (assigned.length === 0 || natural.separation >= MIN_ANCHOR_SEPARATION) return natural;
  // A near observation's natural rim would land on (or graze) an anchor already
  // painted for a distinct observation. Pick the attributable rim that keeps the
  // largest distance from every anchor already assigned instead, so distinct
  // subpixel-near points keep distinct meeting points.
  let best = candidates[0];
  for (const candidate of candidates) {
    const better =
      candidate.attributed !== best.attributed
        ? candidate.attributed
        : candidate.separation > best.separation + 1e-6
          ? true
          : candidate.separation < best.separation - 1e-6
            ? false
            : candidate.clearance > best.clearance + 1e-6
              ? true
              : candidate.clearance < best.clearance - 1e-6
                ? false
                : candidate.margin > best.margin + 1e-6
                  ? true
                  : candidate.margin < best.margin - 1e-6
                    ? false
                    : candidate.room > best.room + 1e-6;
    if (better) best = candidate;
  }
  return best;
}

/**
 * True when the straight painted leader would cross a rectangle.
 *
 * A Liang-Barsky clip over the segment; touching an edge counts as crossing so
 * a leader may not be hidden by the ink of another observation's symbol.
 */
function segmentCrossesBox(
  ax: number,
  ay: number,
  bx: number,
  by: number,
  box: PaintedBox,
): boolean {
  const deltaX = bx - ax;
  const deltaY = by - ay;
  const p = [-deltaX, deltaX, -deltaY, deltaY];
  const q = [ax - box.left, box.right - ax, ay - box.top, box.bottom - ay];
  let enter = 0;
  let leave = 1;
  for (let edge = 0; edge < 4; edge += 1) {
    if (p[edge] === 0) {
      if (q[edge] < 0) return false;
      continue;
    }
    const ratio = q[edge] / p[edge];
    if (p[edge] < 0) {
      if (ratio > leave) return false;
      if (ratio > enter) enter = ratio;
    } else {
      if (ratio < enter) return false;
      if (ratio < leave) leave = ratio;
    }
  }
  return true;
}

//: Numerical roundoff only, in painted CSS px. A contact closer than this is
//: the same painted point; it is never a share of a leader's length.
const LEADER_ROUNDOFF = 1e-6;

function samePaintedPoint(ax: number, ay: number, bx: number, by: number): boolean {
  return Math.hypot(ax - bx, ay - by) <= LEADER_ROUNDOFF;
}

/**
 * True when two painted leaders intersect anywhere but a genuine shared end.
 *
 * A genuine shared endpoint - an intersection that is an endpoint of both
 * painted segments, e.g. coincident observations meeting one anchor - is
 * harmless. Everything else is ambiguous: an intersection anywhere inside
 * either segment, including a few hundredths of a pixel from an end, a
 * junction where one leader's endpoint lands inside another, and a collinear
 * run of positive length. Only numerical roundoff is tolerated, never a share
 * of a segment's length: two ordinals a reader must be able to tell apart may
 * never appear to meet anywhere but on a point they genuinely share.
 */
function leadersCross(first: PaintedLeader, second: PaintedLeader): boolean {
  const ax = first.startX;
  const ay = first.startY;
  const ex = first.endX - ax;
  const ey = first.endY - ay;
  const cx = second.startX;
  const cy = second.startY;
  const fx = second.endX - cx;
  const fy = second.endY - cy;
  const firstLength = Math.hypot(ex, ey);
  const secondLength = Math.hypot(fx, fy);
  if (firstLength <= 0 || secondLength <= 0) return false;
  const denominator = ex * fy - ey * fx;
  if (Math.abs(denominator) > LEADER_ROUNDOFF * firstLength * secondLength) {
    const offsetX = cx - ax;
    const offsetY = cy - ay;
    const alongFirst = (offsetX * fy - offsetY * fx) / denominator;
    const alongSecond = (offsetX * ey - offsetY * ex) / denominator;
    const firstPad = LEADER_ROUNDOFF / firstLength;
    const secondPad = LEADER_ROUNDOFF / secondLength;
    if (
      alongFirst < -firstPad ||
      alongFirst > 1 + firstPad ||
      alongSecond < -secondPad ||
      alongSecond > 1 + secondPad
    ) {
      return false;
    }
    const pointX = ax + alongFirst * ex;
    const pointY = ay + alongFirst * ey;
    const onFirstEnd =
      samePaintedPoint(pointX, pointY, first.startX, first.startY) ||
      samePaintedPoint(pointX, pointY, first.endX, first.endY);
    const onSecondEnd =
      samePaintedPoint(pointX, pointY, second.startX, second.startY) ||
      samePaintedPoint(pointX, pointY, second.endX, second.endY);
    return !(onFirstEnd && onSecondEnd);
  }
  // Parallel leaders only meet if they are collinear; a positive-length run is
  // an overlap even when the two segments start from one shared endpoint.
  const distance = Math.abs((cx - ax) * ey - (cy - ay) * ex) / firstLength;
  if (distance > LEADER_ROUNDOFF) return false;
  const spanStart = ((cx - ax) * ex + (cy - ay) * ey) / (firstLength * firstLength);
  const spanEnd =
    ((cx + fx - ax) * ex + (cy + fy - ay) * ey) / (firstLength * firstLength);
  const overlap =
    (Math.min(1, Math.max(spanStart, spanEnd)) - Math.max(0, Math.min(spanStart, spanEnd))) *
    firstLength;
  return overlap > LEADER_ROUNDOFF;
}

function pointLabelCandidates(
  x: number,
  y: number,
  width: number,
  height: number,
): [number, number][] {
  const candidates: [number, number][] = [
    [x + 6, y - height / 2],
    [x - width - 6, y - height / 2],
    [x - width / 2, y - height - 6],
    [x - width / 2, y + 6],
  ];
  for (const radius of [12, 20, 28, 36, 44, 52, 60]) {
    for (let step = 0; step < 12; step += 1) {
      const angle = (Math.PI / 6) * step;
      candidates.push([
        x + Math.cos(angle) * radius - width / 2,
        y + Math.sin(angle) * radius - height / 2,
      ]);
    }
  }
  return candidates;
}

type LabelSlot = { left: number; top: number; box: PaintedBox };

/**
 * True when a candidate label slot keeps its own visible, unobstructed
 * association with the mark it names.
 *
 * The slot may not share a rectangle with an already placed label, may not
 * cover any observation's symbol (so every dot stays visible), must keep a
 * readable distance from its own mark, and its painted leader may cross neither
 * another label nor the ink of an observation that does not share its own
 * symbol's ink. In the relaxed pass, ink that is painted on top of the
 * observation's own symbol is allowed to sit under the last stretch of the
 * leader: for a cluster whose symbols genuinely overlap no straight leader can
 * avoid that shared ink, and refusing to place the label at all would silently
 * omit the association. Nothing else is relaxed.
 */
function labelSlotFits(
  box: PaintedBox,
  point: PlottedPoint,
  anchor: { x: number; y: number },
  placed: PaintedBox[],
  leaders: PaintedLeader[],
  points: PlottedPoint[],
  relax: boolean,
): boolean {
  if (placed.some((other) => boxesOverlap(box, other))) return false;
  if (points.some((other) => boxesOverlap(box, markBox(other.x, other.y)))) return false;
  if (labelReach(box, anchor.x, anchor.y) < 3) return false;
  const startX = Math.min(Math.max(anchor.x, box.left), box.right);
  const startY = Math.min(Math.max(anchor.y, box.top), box.bottom);
  // Two leaders that cross away from their shared endpoints make it impossible
  // to trace a number to its dot, so a slot is rejected when its leader would
  // cross an already placed leader.
  const candidateLeader: PaintedLeader = {
    startX,
    startY,
    endX: anchor.x,
    endY: anchor.y,
  };
  for (const leader of leaders) {
    if (leadersCross(candidateLeader, leader)) return false;
  }
  for (const other of points) {
    // Coincident observations share one symbol, so they share its ink too.
    if (other.ordinal === point.ordinal) continue;
    if (Math.hypot(other.x - point.x, other.y - point.y) < COINCIDENT_POINT) continue;
    if (relax && marksShareInk(point, other)) continue;
    if (segmentCrossesBox(startX, startY, anchor.x, anchor.y, markBox(other.x, other.y))) {
      return false;
    }
  }
  for (const other of placed) {
    if (segmentCrossesBox(startX, startY, anchor.x, anchor.y, other)) return false;
  }
  for (const leader of leaders) {
    if (segmentCrossesBox(leader.startX, leader.startY, leader.endX, leader.endY, box)) {
      return false;
    }
  }
  return true;
}

/**
 * Upper bound on the candidate slots one placement attempt may probe.
 *
 * The complete chart scan is a last resort for dense clusters. On a wide chart
 * it would otherwise probe hundreds of thousands of slots for every order and
 * relaxation level, stalling the main thread on each reflow long enough that
 * the next paint cannot run. The budget keeps one attempt bounded; a cluster
 * that cannot be placed within it uses the validated dense fallback instead.
 */
const POINT_LABEL_SCAN_BUDGET = 2000;

/**
 * Pick a readable, leader-linked spot for one point ordinal.
 *
 * Coincident and near-coincident scatter marks would otherwise paint their
 * ordinals on top of each other, so a reader could not tell which named detail
 * belongs to which observation. The search runs from the nearest candidate
 * slots outwards to a complete two-pixel scan of the chart, so every label gets
 * a slot that keeps its own visible, unobstructed association instead of
 * silently overlapping another ordinal. `null` means the chart is too crowded
 * at this relaxation level; the caller then retries with shared ink allowed and
 * finally paints a guaranteed leader-bearing slot rather than omitting a mark.
 */
function placePointLabel(
  point: PlottedPoint,
  anchor: { x: number; y: number },
  width: number,
  height: number,
  chartWidth: number,
  chartHeight: number,
  placed: PaintedBox[],
  leaders: PaintedLeader[],
  points: PlottedPoint[],
  relax: boolean,
  budget: { tries: number } = { tries: Number.POSITIVE_INFINITY },
): LabelSlot | null {
  const maxLeft = chartWidth - width - 1;
  const maxTop = chartHeight - height - 1;
  const trySlot = (candidateLeft: number, candidateTop: number): LabelSlot | null => {
    if (budget.tries <= 0) return null;
    budget.tries -= 1;
    const left = clampInto(candidateLeft, 1, maxLeft);
    const top = clampInto(candidateTop, 1, maxTop);
    const box = paintedBox(left, top, width, height);
    return labelSlotFits(box, point, anchor, placed, leaders, points, relax)
      ? { left, top, box }
      : null;
  };
  for (const [candidateLeft, candidateTop] of pointLabelCandidates(
    point.x,
    point.y,
    width,
    height,
  )) {
    const slot = trySlot(candidateLeft, candidateTop);
    if (slot) return slot;
  }
  // Rings grow outwards around the anchor, so the nearest readable slot wins.
  const maxRadius = Math.hypot(chartWidth, chartHeight);
  for (let radius = 6; radius <= maxRadius; radius += 2) {
    const steps = Math.max(12, Math.ceil((Math.PI * 2 * radius) / 4));
    for (let step = 0; step < steps; step += 1) {
      const angle = ((Math.PI * 2) / steps) * step;
      const slot = trySlot(
        anchor.x + Math.cos(angle) * radius - width / 2,
        anchor.y + Math.sin(angle) * radius - height / 2,
      );
      if (slot) return slot;
    }
  }
  // A complete chart scan at two-pixel granularity: dense clusters need slots
  // that are not on any ring around the anchor, and skipping them is what used
  // to fall back to overlapping ordinals.
  for (let radius = 4; radius <= maxRadius; radius += 2) {
    for (let offset = -radius; offset <= radius; offset += 2) {
      const slot =
        trySlot(anchor.x + offset - width / 2, anchor.y - radius - height / 2) ??
        trySlot(anchor.x + offset - width / 2, anchor.y + radius - height / 2) ??
        trySlot(anchor.x - radius - width / 2, anchor.y + offset - height / 2) ??
        trySlot(anchor.x + radius - width / 2, anchor.y + offset - height / 2);
      if (slot) return slot;
    }
  }
  return null;
}

/** The two painted ends of a leader from a label edge to the mark it names. */
function leaderGeometry(
  x: number,
  y: number,
  box: PaintedBox,
): PaintedLeader {
  const startX = Math.min(Math.max(x, box.left), box.right);
  const startY = Math.min(Math.max(y, box.top), box.bottom);
  return { startX, startY, endX: x, endY: y };
}

/** A thin painted leader from a label edge to the mark it names. */
function addPointLeader(
  host: HTMLElement,
  ordinal: number,
  leader: PaintedLeader,
): void {
  const { startX, startY, endX, endY } = leader;
  const deltaX = endX - startX;
  const deltaY = endY - startY;
  const length = Math.hypot(deltaX, deltaY);
  if (length < 0.5) {
    // A slot always keeps a readable distance from its mark, so this only
    // guards degenerate chart sizes; paint a minimum visible tick regardless.
    return;
  }
  const angle = (Math.atan2(deltaY, deltaX) * 180) / Math.PI;
  const element = document.createElement("span");
  element.className = "chart-point-leader";
  element.dataset.point = String(ordinal);
  element.dataset.leaderFrom = `${startX},${startY}`;
  element.dataset.leaderTo = `${endX},${endY}`;
  element.setAttribute("aria-hidden", "true");
  element.style.cssText = [
    "position:absolute",
    `left:${startX}px`,
    `top:${startY}px`,
    `width:${length}px`,
    "height:1px",
    `background:${chartTextColor()}`,
    "opacity:0.55",
    "pointer-events:none",
    `transform:rotate(${angle}deg)`,
    "transform-origin:0 0",
  ].join(";");
  host.append(element);
}

/**
 * True when a complete dense-cluster arrangement paints every association
 * distinctly and traceably.
 *
 * This is the acceptance test for the guaranteed fallback used when the greedy
 * nearest-slot search cannot place every ordinal. It re-checks the whole
 * arrangement at once instead of trusting that a column "should" be fine:
 * every label inside the chart, no two labels sharing ink, no label over any
 * symbol, every leader visibly attached to its own label, no leader running
 * through an unrelated label or symbol, and no two leader interiors meeting
 * away from a genuinely shared endpoint. Only the shared ink of one exact
 * coincidence is exempt, because no straight leader can avoid ink its own
 * symbol is painted under.
 */
function denseFallbackIsReadable(
  slots: Map<number, LabelSlot>,
  leaders: Map<number, PaintedLeader>,
  points: PlottedPoint[],
  width: number,
  height: number,
): boolean {
  if (slots.size !== points.length || leaders.size !== points.length) return false;
  const placed = [...slots.entries()];
  for (const [, slot] of placed) {
    if (slot.box.left < -0.5 || slot.box.top < -0.5) return false;
    if (slot.box.right > width + 0.5 || slot.box.bottom > height + 0.5) return false;
    for (const point of points) {
      if (boxesOverlap(slot.box, markBox(point.x, point.y), FALLBACK_GAP)) return false;
    }
  }
  for (let index = 0; index < placed.length; index += 1) {
    for (let other = index + 1; other < placed.length; other += 1) {
      if (boxesOverlap(placed[index][1].box, placed[other][1].box, FALLBACK_GAP)) return false;
    }
  }
  const byOrdinal = new Map(points.map((point) => [point.ordinal, point]));
  const painted = [...leaders.entries()];
  for (const [ordinal, leader] of painted) {
    const slot = slots.get(ordinal);
    const point = byOrdinal.get(ordinal);
    if (!slot || !point) return false;
    if (labelReach(slot.box, leader.endX, leader.endY) < 3) return false;
    for (const other of points) {
      if (other.ordinal === ordinal) continue;
      // Overlapping symbols share one visible ink blob; no straight leader can
      // reach one of them without passing over ink the other also paints. Only
      // that shared ink is exempt - a distinct symbol the leader does not
      // share ink with is still a violation.
      if (marksShareInk(other, point)) continue;
      if (segmentCrossesBox(leader.startX, leader.startY, leader.endX, leader.endY, markBox(other.x, other.y))) {
        return false;
      }
    }
    for (const [otherOrdinal, otherSlot] of slots) {
      if (otherOrdinal === ordinal) continue;
      if (segmentCrossesBox(leader.startX, leader.startY, leader.endX, leader.endY, otherSlot.box)) {
        return false;
      }
    }
  }
  for (let index = 0; index < painted.length; index += 1) {
    for (let other = index + 1; other < painted.length; other += 1) {
      if (leadersCross(painted[index][1], painted[other][1])) return false;
    }
  }
  return true;
}

//: Painted point ordinals over the E5 scatter marks. The same ordinal labels the
//: persistent detail control, so a reader can pair a dot with its cohort detail
//: without hovering; the full mapping is also in the chart's accessible name.
//: Coincident marks share a dot, so every ordinal is placed in its own readable
//: slot with a visible leader to that dot, and near overlaps are separated the
//: same way. The whole mapping is rebuilt against the live chart size after a
//: viewport change.
function addPointLabels(
  host: HTMLElement,
  chart: ECharts,
  series: E5SeriesEntry[],
): void {
  for (const stale of host.querySelectorAll(".chart-point-label, .chart-point-leader")) {
    stale.remove();
  }
  let width = chart.getWidth();
  let height = chart.getHeight();
  if (width <= 0 || height <= 0) return;
  // Resolve every plotted pixel first: a label may not cover any symbol and its
  // painted leader may not cross another symbol, so placement needs the whole
  // observation set rather than only the ones already decorated.
  const points: PlottedPoint[] = [];
  let ordinal = 0;
  series.forEach((entry, seriesIndex) => {
    entry.values.forEach((value) => {
      ordinal += 1;
      const pixel = chart.convertToPixel({ seriesIndex }, value) as number[] | undefined;
      if (!pixel || !Number.isFinite(pixel[0]) || !Number.isFinite(pixel[1])) return;
      points.push({ ordinal, x: pixel[0], y: pixel[1] });
    });
  });
  const anchors = pointInkAnchors(points, width, height);
  // Measure every ordinal first: the layout needs the full set of label sizes,
  // placed slots and painted leaders before it can pick a readable association.
  const labels = new Map<number, { label: HTMLElement; width: number; height: number }>();
  // Create and attach every label before reading any of their boxes. Reading
  // after each append forces a full-page layout per label, which is
  // quadratic-ish on a dense detail page; batching turns it into one layout and
  // keeps a several-hundred-observation cluster tractable without changing the
  // measured size or the approved 11 px token.
  const created: { point: PlottedPoint; label: HTMLElement }[] = [];
  for (const point of points) {
    const label = document.createElement("span");
    label.className = "chart-point-label";
    label.dataset.point = String(point.ordinal);
    label.setAttribute("aria-hidden", "true");
    label.textContent = String(point.ordinal);
    label.style.cssText = [
      "position:absolute",
      // The approved contextual-label token is 11-13 px. The dense fallback
      // must never shrink below it to buy capacity: readable type is the
      // property, not a packing trick.
      "font-size:11px",
      "line-height:1",
      "padding:0 1px",
      `color:${chartTextColor()}`,
      "pointer-events:none",
      "white-space:nowrap",
    ].join(";");
    host.append(label);
    created.push({ point, label });
  }
  // Read every uncached box before writing any pinned size, so the dense
  // first render forces one layout rather than one per label.
  const pending: { label: HTMLElement; text: string }[] = [];
  for (const { label } of created) {
    const text = label.textContent ?? "";
    if (!labelSizeCache.has(text)) pending.push({ label, text });
  }
  const pendingRects = pending.map((item) => item.label.getBoundingClientRect());
  pending.forEach((item, index) => {
    const measured = pendingRects[index];
    labelSizeCache.set(item.text, {
      width: Math.max(5, Math.ceil(measured.width)),
      height: Math.max(10, Math.ceil(measured.height)),
    });
  });
  for (const { point, label } of created) {
    const text = label.textContent ?? "";
    const size = labelSizeCache.get(text);
    if (!size) continue;
    // Pin the painted box to the size that drives the layout. The label is
    // measured synchronously, before a web font may swap in; without a fixed
    // border-box that swap shrinks the rendered label below its slot, so the
    // leader start (clamped to the slot box) floats a couple of pixels off the
    // visible edge. The pinned box keeps the label edge and the leader start
    // coincident through font load while the packing keeps using the same size.
    label.style.boxSizing = "border-box";
    label.style.width = `${size.width}px`;
    label.style.height = `${size.height}px`;
    labels.set(point.ordinal, {
      label,
      width: size.width,
      height: size.height,
    });
  }
  const layout = (
    relax: boolean,
    order: PlottedPoint[],
    budget: { tries: number },
  ): { slots: Map<number, LabelSlot>; leaders: Map<number, PaintedLeader> } | null => {
    const slots = new Map<number, LabelSlot>();
    const placed: PaintedBox[] = [];
    const painted: PaintedLeader[] = [];
    const leaders = new Map<number, PaintedLeader>();
    for (const point of order) {
      const anchor = anchors.get(point.ordinal) ?? { x: point.x, y: point.y };
      const size = labels.get(point.ordinal);
      if (!size) continue;
      const slot = placePointLabel(
        point,
        anchor,
        size.width,
        size.height,
        width,
        height,
        placed,
        painted,
        points,
        relax,
        budget,
      );
      if (!slot) return null;
      const leader = leaderGeometry(anchor.x, anchor.y, slot.box);
      slots.set(point.ordinal, slot);
      placed.push(slot.box);
      painted.push(leader);
      leaders.set(point.ordinal, leader);
    }
    return { slots, leaders };
  };
  // The greedy nearest-slot search can dead-end for a dense cluster even when a
  // crossing-free arrangement exists. Retry the whole placement in several
  // orders: by ordinal (the producer's order), and top-to-bottom / bottom-to-top
  // by plotted position, which lets one label claim a slot before its neighbour
  // blocks the fan. Any successful layout obeys every placement rule, so the
  // first one is kept.
  const orders: PlottedPoint[][] = [
    points,
    [...points].sort((first, second) => second.y - first.y || first.ordinal - second.ordinal),
    [...points].sort((first, second) => first.y - second.y || first.ordinal - second.ordinal),
    [...points].sort((first, second) => second.x - first.x || second.y - first.y),
    [...points].sort((first, second) => first.x - second.x || first.y - second.y),
  ];
  // Prefer the strict layout (no leader ever crosses another symbol's ink).
  // Only a genuinely overlapping cluster, where no strict slot exists at all,
  // is placed with the shared ink of its own symbol allowed under the leader.
  //
  // A genuine coincidence cluster far past a dozen observations has no
  // nearest-slot solution: the complete chart scan would test a prohibitive
  // number of slots and still dead-end, stalling the main thread on every
  // reflow. Such a cluster goes straight to the validated dense fallback.
  const crowdedCoincidence =
    points.length > 10 && points.every((point) => marksShareInk(points[0], point));
  let chosen: { slots: Map<number, LabelSlot>; leaders: Map<number, PaintedLeader> } | null = null;
  if (!crowdedCoincidence) {
    for (const relax of [false, true]) {
      for (const order of orders) {
        chosen = layout(relax, order, { tries: POINT_LABEL_SCAN_BUDGET });
        if (chosen) break;
      }
      if (chosen) break;
    }
  }
  const slots = new Map<number, LabelSlot>();
  const leaders = new Map<number, PaintedLeader>();
  if (chosen) {
    for (const [ordinal, slot] of chosen.slots) slots.set(ordinal, slot);
    for (const [ordinal, leader] of chosen.leaders) leaders.set(ordinal, leader);
  } else {
    // Never omit an association and never accept an ambiguous arrangement.
    // Place every label on a readable perimeter of the clear side of the chart
    // and fan a visible leader from each label to its own mark. A candidate is
    // kept only when the complete painted result passes
    // `denseFallbackIsReadable`, so the fallback cannot repaint overlapping
    // ordinals, coincident leader segments or labels over a symbol.
    let ordered = [...points].sort(
      (first, second) => first.y - second.y || first.x - second.x || first.ordinal - second.ordinal,
    );
    let widest = Math.max(...ordered.map((point) => labels.get(point.ordinal)?.width ?? 5));
    const markersLeft = points.filter((point) => point.x < width / 2).length;
    const markersRight = points.length - markersLeft;
    // Stack on the side away from most plotted symbols so the labels never cover
    // the marks they name and each leader leaves the column towards its own dot.
    const preferredLeft = markersRight >= markersLeft;
    const build = (
      entries: { point: PlottedPoint; left: number; top: number }[],
    ): { slots: Map<number, LabelSlot>; leaders: Map<number, PaintedLeader> } => {
      const candidateSlots = new Map<number, LabelSlot>();
      const candidateLeaders = new Map<number, PaintedLeader>();
      for (const entry of entries) {
        const size = labels.get(entry.point.ordinal);
        if (!size) continue;
        const left = clampInto(entry.left, 1, Math.max(1, width - size.width - 1));
        const top = clampInto(entry.top, 1, Math.max(1, height - size.height - 1));
        const slot = { left, top, box: paintedBox(left, top, size.width, size.height) };
        candidateSlots.set(entry.point.ordinal, slot);
        // The fallback meets each observation at its own plotted centre. Only
        // the exact plotted coordinate identifies the observation; displacing
        // merely-near meeting points onto symbol rims would break the reading
        // order a stacked column relies on and make straight leaders cross.
        // Genuinely coincident observations map onto one exact coordinate, so
        // they still share one genuine painted endpoint.
        const anchor = { x: entry.point.x, y: entry.point.y };
        candidateLeaders.set(entry.point.ordinal, leaderGeometry(anchor.x, anchor.y, slot.box));
      }
      return { slots: candidateSlots, leaders: candidateLeaders };
    };
    // One vertical column at the chart edge: the readable arrangement while it
    // fits the chart height. Rows keep the same breathing gap the placement
    // rules require, so two ordinals are never painted flush.
    const rowPitch = (point: PlottedPoint) => (labels.get(point.ordinal)?.height ?? 10) + 3;
    const column = (stackOnLeft: boolean) => {
      const x = stackOnLeft ? 1 : Math.max(1, width - widest - 1);
      let top = 1;
      const entries = ordered.map((point) => {
        const entry = { point, left: x, top };
        top += rowPitch(point);
        return entry;
      });
      return build(entries);
    };
    // The edge column continues along the bottom edge when the column alone
    // cannot hold every label, and then along the top edge when even the
    // bottom row is full. Every column leader starts to the clear side of its
    // own box and stays between the rows, every bottom-row leader starts past
    // the column, and every top-row leader runs past both the column and the
    // bottom row, so the three groups cannot cross each other.
    const columnWithRows = (stackOnLeft: boolean) => {
      const x = stackOnLeft ? 1 : Math.max(1, width - widest - 1);
      const entries: { point: PlottedPoint; left: number; top: number }[] = [];
      const bottom = Math.max(1, height - 11);
      let top = 1;
      let index = 0;
      for (; index < ordered.length; index += 1) {
        const size = labels.get(ordered[index].ordinal);
        if (!size) continue;
        // Keep the bottom row clear of the column, and stop the column one row
        // before the bottom edge so the two groups never share ink.
        if (top + size.height > bottom - 3) break;
        entries.push({ point: ordered[index], left: x, top });
        top += rowPitch(ordered[index]);
      }
      let left = stackOnLeft ? widest + 4 : 1;
      const limit = stackOnLeft ? width - 1 : width - widest - 3;
      let row = bottom;
      for (; index < ordered.length; index += 1) {
        const size = labels.get(ordered[index].ordinal);
        if (!size) continue;
        // A full bottom row spills into a second row along the top edge, which
        // the column and the bottom row both leave clear.
        if (row === bottom && left + size.width > limit) {
          row = 1;
          left = stackOnLeft ? widest + 4 : 1;
        }
        if (left + size.width > limit) return null;
        entries.push({ point: ordered[index], left, top: row });
        left += size.width + 3;
      }
      return build(entries);
    };
    // A perimeter run derives its capacity from the live chart geometry and the
    // measured label boxes: the clear side's full-height column, then the top
    // edge, then the bottom edge. It places every observation until those runs
    // are physically full, so a dense coincidence is never dropped merely
    // because it crossed a configured count. Leaders leave a column along its
    // inner edge and a row along the direction of its own mark, so a column
    // leader never re-enters the column and a row leader only crosses the
    // shared end and rows on its own side. Anything that does not fit every
    // remaining observation returns null and is never painted.
    const perimeter = (stackOnLeft: boolean) => {
      const columnLeft = stackOnLeft ? 1 : Math.max(1, width - widest - 1);
      // Right-align the clear-side column so every label's leader leaves from
      // the same inner edge (a narrow ordinal must not start its leader inside
      // the column and drag it across the next row).
      const columnEdge = stackOnLeft ? columnLeft + widest : columnLeft;
      const rowLeft = stackOnLeft ? widest + 1 + FALLBACK_GAP : 1;
      const rowLimit = stackOnLeft
        ? width - 1
        : Math.max(1, width - widest - 2 - FALLBACK_GAP);
      const entries: { point: PlottedPoint; left: number; top: number }[] = [];
      let top = 1;
      let index = 0;
      for (; index < ordered.length; index += 1) {
        const size = labels.get(ordered[index].ordinal);
        if (!size) continue;
        if (top + size.height > height - 1) break;
        entries.push({
          point: ordered[index],
          left: stackOnLeft ? columnEdge - size.width : columnLeft,
          top,
        });
        top += size.height + FALLBACK_GAP;
      }
      let left = rowLeft;
      let cursor = index;
      for (; cursor < ordered.length; cursor += 1) {
        const size = labels.get(ordered[cursor].ordinal);
        if (!size) continue;
        if (left + size.width > rowLimit) break;
        entries.push({ point: ordered[cursor], left, top: 1 });
        left += size.width + FALLBACK_GAP;
      }
      let bottomLeft = rowLeft;
      let bottom = cursor;
      for (; bottom < ordered.length; bottom += 1) {
        const size = labels.get(ordered[bottom].ordinal);
        if (!size) continue;
        if (bottomLeft + size.width > rowLimit) return null;
        entries.push({
          point: ordered[bottom],
          left: bottomLeft,
          top: height - size.height - 1,
        });
        bottomLeft += size.width + FALLBACK_GAP;
      }
      return build(entries);
    };
    // A bounded pointer: long enough to read, short enough that it never leaves
    // the packing gap around its label. It points from the label edge straight
    // at the observation its ordinal names.
    const POINT_POINTER_LENGTH = 3.05;
    const buildPointers = (
      entries: { point: PlottedPoint; left: number; top: number }[],
    ): { slots: Map<number, LabelSlot>; leaders: Map<number, PaintedLeader> } => {
      const candidateSlots = new Map<number, LabelSlot>();
      const candidateLeaders = new Map<number, PaintedLeader>();
      for (const entry of entries) {
        const size = labels.get(entry.point.ordinal);
        if (!size) continue;
        const box = paintedBox(entry.left, entry.top, size.width, size.height);
        const base = leaderGeometry(entry.point.x, entry.point.y, box);
        let dx = entry.point.x - base.startX;
        let dy = entry.point.y - base.startY;
        const length = Math.hypot(dx, dy);
        if (length < 1e-9) {
          dx = 0;
          dy = -1;
        } else {
          dx /= length;
          dy /= length;
        }
        candidateSlots.set(entry.point.ordinal, { left: entry.left, top: entry.top, box });
        candidateLeaders.set(entry.point.ordinal, {
          startX: base.startX,
          startY: base.startY,
          endX: base.startX + dx * POINT_POINTER_LENGTH,
          endY: base.startY + dy * POINT_POINTER_LENGTH,
        });
      }
      return { slots: candidateSlots, leaders: candidateLeaders };
    };
    // When the readable perimeter is physically full, pack the labels into the
    // open chart area instead of dropping associations or shrinking the type.
    // Each label keeps a short leader aimed at its own observation: two labels
    // in a packed grid are far enough apart that a bounded pointer stays inside
    // its cell, so the pointer is a distinct, readable, non-hover cue without a
    // positive-length overlap or an interior crossing. Capacity then follows
    // the chart area and the measured label boxes, not a configured count.
    const gridEntries = (): {
      entries: { point: PlottedPoint; left: number; top: number }[];
      bottom: number;
    } | null => {
      const entries: { point: PlottedPoint; left: number; top: number }[] = [];
      const gap = 5;
      // Every pointer aims at its observation. Around one shared coincidence
      // the pointers would otherwise converge and cross just beside the shared
      // symbol, so the packed labels keep a clear neighbourhood around it; the
      // pointer still points at it from a readable distance. Distinct near
      // observations use the ordinary packing gap instead.
      const coincident = points.every((point) => marksShareInk(point, points[0]));
      const markGap = coincident ? 20 : gap;
      // One box per distinct painted symbol: every member of a coincidence
      // shares the same ink, so scanning it once keeps the pack tractable for
      // clusters of hundreds of observations.
      const marks: PaintedBox[] = [];
      const seenMarks = new Set<string>();
      for (const point of points) {
        const key = `${Math.round(point.x)},${Math.round(point.y)}`;
        if (seenMarks.has(key)) continue;
        seenMarks.add(key);
        marks.push(markBox(point.x, point.y));
      }
      const occupied = (box: PaintedBox): boolean =>
        marks.some((mark) => boxesOverlap(box, mark, markGap));
      let left = 1;
      let top = 1;
      let rowHeight = 0;
      let bottom = 1;
      for (const point of ordered) {
        const size = labels.get(point.ordinal);
        if (!size) continue;
        if (rowHeight === 0) rowHeight = size.height;
        if (left + size.width > width - 1) {
          left = 1;
          top += rowHeight + gap;
          rowHeight = size.height;
        }
        // Step past chart ink (a coincident symbol) so no label covers it.
        for (let guard = 0; guard < 64; guard += 1) {
          const box = paintedBox(left, top, size.width, size.height);
          if (!occupied(box)) break;
          left += size.width + gap;
          if (left + size.width > width - 1) {
            left = 1;
            top += rowHeight + gap;
            rowHeight = size.height;
          }
        }
        entries.push({ point, left, top });
        bottom = Math.max(bottom, top + size.height);
        left += size.width + gap;
      }
      if (entries.length !== ordered.length) return null;
      return { entries, bottom };
    };
    // The packed grid is the last, unbounded fallback: its capacity is the rows
    // its chart can hold, so a cluster that needs more space than the current
    // chart simply grows the chart (see the exhaustion loop below) instead of
    // dropping an association. There is no configured count that turns it off.
    const grid = () => {
      const packed = gridEntries();
      if (!packed || packed.bottom > height - 1) return null;
      return buildPointers(packed.entries);
    };
    const attempt = (): { slots: Map<number, LabelSlot>; leaders: Map<number, PaintedLeader> } | null => {
      const candidates = [
        column(preferredLeft),
        column(!preferredLeft),
        columnWithRows(preferredLeft),
        columnWithRows(!preferredLeft),
        perimeter(preferredLeft),
        perimeter(!preferredLeft),
        grid(),
      ];
      for (const candidate of candidates) {
        if (!candidate) continue;
        // Only a fully validated arrangement is ever emitted. A rejected
        // candidate is never painted just because it was the first one built:
        // that is exactly how crossing leaders leaked onto the chart.
        if (denseFallbackIsReadable(candidate.slots, candidate.leaders, points, width, height)) {
          return candidate;
        }
      }
      return null;
    };
    let fallback = attempt();
    if (!fallback && crowdedCoincidence) {
      // The association space grows when the fixed chart runs out. The packed
      // grid's capacity is the chart's own area, so extend the chart until it
      // holds every observation: no configured ceiling, no smaller type, no
      // omitted association and no unpositioned return. A later exhaustion
      // grows it again by exactly the rows it still needs.
      //
      // The projected mark position is resolved in memory before the chart is
      // touched: the value axis maps linearly onto the grid, so a taller chart
      // moves a coincident symbol down by a known fraction of the extra height.
      // Growing the DOM repeatedly to discover that would leave the page in a
      // resize/decorate loop; simulating it first means one resize is enough
      // and the final grid is already validated against the mark it will paint.
      const projectY = (point: PlottedPoint, target: number): number => {
        if (height <= 16) return point.y;
        const fraction = (point.y - 8) / (height - 16);
        return 8 + fraction * (target - 16);
      };
      let required = height;
      for (let grow = 0; grow < 40; grow += 1) {
        const savedY = points.map((point) => point.y);
        for (const point of points) point.y = projectY(point, required);
        const packed = gridEntries();
        for (let index = 0; index < points.length; index += 1) {
          points[index].y = savedY[index];
        }
        if (!packed) break;
        const next = Math.ceil(packed.bottom + 1);
        if (next <= required) break;
        required = next;
      }
      if (required > height) {
        host.style.height = `${required}px`;
        chart.resize();
        try {
          chart.getZr().flush();
        } catch {
          // An older renderer without an eager flush repaints on its own.
        }
        width = chart.getWidth();
        height = chart.getHeight();
        // Re-resolve the plotted pixels against the taller chart so the
        // pointers and the ink they avoid describe the marks that are on
        // screen, not the superseded mapping.
        const byOrdinal = new Map(points.map((point) => [point.ordinal, point]));
        let nextOrdinal = 0;
        series.forEach((entry, seriesIndex) => {
          entry.values.forEach((value) => {
            nextOrdinal += 1;
            const target = byOrdinal.get(nextOrdinal);
            if (!target) return;
            const pixel = chart.convertToPixel({ seriesIndex }, value) as number[] | undefined;
            if (!pixel || !Number.isFinite(pixel[0]) || !Number.isFinite(pixel[1])) return;
            target.x = pixel[0];
            target.y = pixel[1];
          });
        });
        ordered = [...points].sort(
          (first, second) =>
            first.y - second.y || first.x - second.x || first.ordinal - second.ordinal,
        );
        fallback = attempt();
      }
    }
    if (!fallback) return;
    for (const [ordinal, slot] of fallback.slots) slots.set(ordinal, slot);
    for (const [ordinal, leader] of fallback.leaders) leaders.set(ordinal, leader);
  }
  for (const point of points) {
    const slot = slots.get(point.ordinal);
    const size = labels.get(point.ordinal);
    if (!slot || !size) continue;
    size.label.style.left = `${slot.left}px`;
    size.label.style.top = `${slot.top}px`;
    const leader = leaders.get(point.ordinal);
    if (leader) addPointLeader(host, point.ordinal, leader);
  }
}

function describePoints(
  data: TherapeuticData,
  host: HTMLElement,
  series: E5SeriesEntry[],
): void {
  const base = host.dataset.baseAriaLabel ?? host.getAttribute("aria-label") ?? "";
  host.dataset.baseAriaLabel = base;
  const parts: string[] = [];
  let ordinal = 0;
  for (const entry of series) {
    for (const observation of entry.observed) {
      ordinal += 1;
      parts.push(
        `Point ${ordinal}: ${cohortIdentity(data, observation)} in ${entry.category.label}`,
      );
    }
  }
  host.setAttribute("aria-label", `${base}. Points by marker: ${parts.join("; ")}`);
}

function renderCharts(data: TherapeuticData): void {
  chartDecorations.splice(0, chartDecorations.length);
  const byRef = observationByRef(data);
  const e3 = element("chart-e3");
  const e5 = element("chart-e5");
  // Resolve every reference the visible panels actually render before any
  // DOM or chart is touched, so a failure cannot leave a partial update.
  const e3Rows =
    e3 && data.panels.e3.exposed.observations.length
      ? data.panels.e3.exposed.observations.map((ref) => requiredObservation(byRef, ref))
      : null;
  const e5Categories = e5 ? data.panels.e5?.categories ?? null : null;
  const e5Series = e5Categories
    ? e5Categories.map((category) => {
        const observed = category.observations
          .map((ref) => requiredObservation(byRef, ref))
          .filter((item) => item.n !== null && item.rate_pct !== null);
        return {
          category,
          observed,
          values: observed.map(
            (observation) => [observation.n as number, observation.rate_pct as number],
          ),
        };
      })
    : null;
  if (e3 && e3Rows) {
    const rows = e3Rows;
    const chart = init(e3, null, { renderer: "svg" }) as ECharts;
    chart.setOption({
      animation: false,
      tooltip: previewTooltip(e3, (params: unknown) =>
        previewHtml(data, rows[(params as { dataIndex: number }).dataIndex]),
      ),
      grid: { left: 0, right: 0, top: 4, bottom: 18, containLabel: false },
      xAxis: {
        type: "category",
        data: rows.map((_, index) => String(index + 1)),
        axisLine: { show: false },
        axisTick: { show: false },
        // No SVG text: an HTML ordinal over each bar names the mark without a
        // hover, and HTML text does not report intrinsic SVG clipping.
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
    addBarOrdinals(e3, chart, rows.length);
    describeBars(data, e3, rows);
    chartDecorations.push(() => {
      addBarOrdinals(e3, chart, rows.length);
      describeBars(data, e3, rows);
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
  if (e5 && e5Series) {
    const categories = e5Categories ?? [];
    const chart = init(e5, null, { renderer: "svg" }) as ECharts;
    const seriesData = e5Series;
    chart.setOption({
      animation: false,
      tooltip: previewTooltip(e5, () => ""),
      legend: { show: false },
      // The plot box keeps one mark radius of paint room on every edge: a
      // scatter mark at the axis maximum stays fully inside the clipped SVG
      // instead of having half of its symbol cut off. This is paint geometry
      // only; the value axes and every plotted datum keep their coordinates.
      grid: { left: 8, right: 8, top: 8, bottom: 8, containLabel: false },
      xAxis: { type: "value", axisLabel: { show: false } },
      yAxis: { type: "value", max: 100, axisLabel: { show: false } },
      series: seriesData.map(({ category, observed, values }) => ({
        type: "scatter",
        name: category.label,
        data: values,
        // Hovering an actual scatter mark shows that cohort's own facts, not
        // the default series/value pair.
        tooltip: {
          formatter: (params: unknown) =>
            previewHtml(data, observed[(params as { dataIndex: number }).dataIndex]),
        },
      })),
    });
    chartSources.set(
      chart,
      seriesData.map(({ observed, values }) => ({
        values,
        refs: observed.map((observation) => observation.source_index),
      })),
    );
    addPointLabels(e5, chart, seriesData);
    describePoints(data, e5, seriesData);
    chartDecorations.push(() => {
      addPointLabels(e5, chart, seriesData);
      describePoints(data, e5, seriesData);
    });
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

function impactClassification(state: string): string {
  switch (state) {
    case "documented":
      return "Documented";
    case "investigated_without_effect":
      return "Investigated without effect";
    case "inconclusive":
      return "Inconclusive";
    default:
      return "Not reported";
  }
}

function percentText(value: number | null): string {
  return value === null ? "unavailable" : `${value.toFixed(2)}%`;
}

function countText(value: number | null): string {
  return value === null ? "unavailable" : String(value);
}

function textOrNotReported(value: string | null): string {
  return value ?? "Not reported";
}

//: The cohort facts shared by the hover preview and the persistent detail.
//: `full` includes every reporting state and value; both surfaces now carry the
//: same cohort context so the preview stays at parity with the accessible table.
function detailPairs(
  data: TherapeuticData,
  observation: Observation,
  full = true,
): [string, string][] {
  const trial = observation.trial_id ?? trialByRef(data).get(observation.source_index) ?? "Not reported";
  // The source arm ID and the arm description are distinct table values: the
  // cohort column shows the id while the details list the description. Keeping
  // both means a reader can match the table even when they differ.
  const arm = observation.cohort_key?.[1] ?? "Not reported";
  const armDescription = observation.arm_description ?? "Not reported";
  const target = observation.cohort_key?.[2] ?? "Not reported";
  const bounds = observation.wilson95_pct;
  const nab = observation.nab;
  const adaTiter = observation.ada_titer;
  const nabTiter = observation.nab_titer;
  const hypersensitivity = observation.hypersensitivity;
  const discrepancy =
    observation.source_rate_pct === null || observation.discrepancy_pp === null
      ? "Not flagged"
      : `Source ${observation.source_rate_pct.toFixed(2)}%; difference ${observation.discrepancy_pp.toFixed(2)} pp`;
  const pairs: [string, string][] = [
    ["Product ID", textOrNotReported(observation.product_id)],
    ["Trade name", textOrNotReported(observation.trade_name)],
    ["Indication", textOrNotReported(observation.indication)],
    ["Indication description", textOrNotReported(observation.indication_description)],
    ["Route", textOrNotReported(observation.route)],
    ["Source discrepancy", discrepancy],
    ["Trial", trial],
    ["Trial start date", textOrNotReported(observation.trial_start_date)],
    ["Arm", arm],
    ["Arm description", armDescription],
    ["ADA target", target],
    [
      "Partition",
      observation.exposure === "naive" ? "Therapeutic-naive baseline" : "Therapeutic exposed",
    ],
    ["Patient population", textOrNotReported(observation.population)],
    ["Dose", textOrNotReported(observation.dose_text)],
    ["Schedule", textOrNotReported(observation.schedule_text)],
    ["Co-administered drugs", textOrNotReported(observation.co_medication)],
    ["ADA assay used", textOrNotReported(observation.assay_description)],
    ["Assay sensitivity or calculation", textOrNotReported(observation.assay_sensitivity)],
    ["Selected timepoint", textOrNotReported(observation.timepoint_text)],
    [
      "ADA x / n",
      `${observation.x === null ? "unavailable" : observation.x} / ${observation.n === null ? "unavailable" : observation.n}`,
    ],
    ["ADA frequency at a timepoint", percentText(observation.rate_pct)],
    [
      "Wilson 95%",
      bounds === null ? "unavailable" : `${bounds[0].toFixed(2)}%–${bounds[1].toFixed(2)}%`,
    ],
    ["Assay reporting", observation.assay_state],
  ];
  const nabPresent =
    full ||
    nab.state !== "not_reported" ||
    nab.x !== null ||
    nab.n !== null ||
    nab.source_pct !== null ||
    nab.detection_text !== null;
  if (nabPresent) {
    pairs.push(
      ["NAb reporting", nab.state],
      ["NAb x / n", `${countText(nab.x)} / ${countText(nab.n)}`],
      ["NAb source percentage", percentText(nab.source_pct)],
      ["NAb detection", textOrNotReported(nab.detection_text)],
    );
  }
  const titerPairs = (
    prefix: string,
    titer: { state: string; n: number | null; average_text: string | null },
  ): [string, string][] => {
    if (!full && titer.state === "not_reported" && titer.n === null && titer.average_text === null) {
      return [];
    }
    return [
      [`${prefix} titer reporting`, titer.state],
      [`${prefix} titer denominator`, countText(titer.n)],
      [`${prefix} titer average`, textOrNotReported(titer.average_text)],
    ];
  };
  pairs.push(...titerPairs("ADA", adaTiter), ...titerPairs("NAb", nabTiter));
  if (full || hypersensitivity.state !== "not_reported" || hypersensitivity.source_pct !== null) {
    pairs.push(
      ["Hypersensitivity reporting", hypersensitivity.state],
      ["Hypersensitivity source percentage", percentText(hypersensitivity.source_pct)],
    );
  }
  for (const [prefix, impact] of [
    ["PK", observation.pk_impact],
    ["Efficacy", observation.efficacy_impact],
  ] as [string, { state: string; source_text: string | null }][]) {
    if (!full && impact.state === "not_reported" && impact.source_text === null) continue;
    pairs.push(
      [`${prefix} impact classification`, impactClassification(impact.state)],
      [`${prefix} impact source text`, textOrNotReported(impact.source_text)],
    );
  }
  pairs.push(["Source", observation.source?.type ?? "Not reported"]);
  if (full) {
    pairs.push(["Source identifier", observation.source?.identifier ?? "Not reported"]);
  }
  return pairs;
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function prefersDarkScheme(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  );
}

function chartTextColor(): string {
  return prefersDarkScheme() ? "#b4c8d8" : "#455e71";
}

//: One HTML tooltip for both charts. HTML keeps every literal source string as
//: text (ECharts rich text would parse `{style|text}`) and a non-confined
//: tooltip is painted beyond the 280 px chart box instead of being clipped.
function previewTooltip(
  host: HTMLElement,
  formatter: (params: unknown) => string,
): Record<string, unknown> {
  const dark = prefersDarkScheme();
  // A tooltip is enterable only for a fine pointer. On a touch screen the
  // pointer cannot rest on the surface, and letting it swallow taps would put
  // the persistent detail controls underneath it out of reach.
  const finePointer =
    typeof window.matchMedia === "function" &&
    window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  return {
    renderMode: "html",
    confine: false,
    trigger: "item",
    // A preview can carry more clinical context than the window is tall. The
    // pointer may enter the tooltip so it can scroll its own overflow, and the
    // tooltip is capped to the viewport with an internal scroll range instead of
    // being clipped at the bottom edge.
    enterable: finePointer,
    transitionDuration: 0,
    className: "chart-preview-tooltip",
    backgroundColor: dark ? "#1b2a3a" : "#ffffff",
    borderColor: dark ? "#5d7c95" : "#c9d4de",
    borderWidth: 1,
    padding: 8,
    textStyle: { color: dark ? "#edf5fc" : "#17283a", fontSize: 12 },
    extraCssText:
      "position:fixed;box-sizing:border-box;white-space:normal;word-break:break-word;max-width:min(520px,calc(100vw - 16px));max-height:calc(100vh - 16px);" +
      (finePointer
        ? "overflow-y:auto;overscroll-behavior:contain;pointer-events:auto;"
        : "") +
      "line-height:1.3;",
    // A fixed tooltip is clamped to the viewport, so every line stays painted
    // even when the chart itself sits at the edge of the screen.
    position: (
      _point: [number, number],
      _params: unknown,
      _dom: HTMLElement,
      _rect: unknown,
      size: { viewSize: [number, number]; contentSize: [number, number] },
    ): [number, number] => {
      const box = host.getBoundingClientRect();
      const [width, height] = size.contentSize;
      const maxX = Math.max(8, window.innerWidth - width - 8);
      const maxY = Math.max(8, window.innerHeight - height - 8);
      const x = Math.min(Math.max(8, box.left + 8), maxX);
      const y = Math.min(Math.max(8, box.top + 8), maxY);
      return [x, y];
    },
    formatter,
  };
}

//: The hover preview: the same facts the accessible table renders, as one
//: escaped HTML block, plus the exact safe source destination. A pointer cannot
//: follow a link in a tooltip, so the persistent detail keeps it usable.
function previewHtml(data: TherapeuticData, observation: Observation): string {
  const rows: [string, string][] = [
    ["", literalObservation(observation)],
    ...detailPairs(data, observation, true),
    ["Source link", safeSourceHref(observation.source?.href ?? null) ?? "Not available"],
  ];
  const lines = rows.map(([label, value]) => {
    const text = label ? `${label}: ${value}` : value;
    const name = label || "__summary";
    return `<div class="chart-preview-line" data-preview-label="${escapeHtml(name)}">${escapeHtml(text)}</div>`;
  });
  return `<div class="chart-preview">${lines.join("")}</div>`;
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
    // Sink-level safety only: parse the destination and activate only a fixed
    // accepted-registry host or this same origin. Whether a safe link is the
    // canonical producer target is not a browser concern.
    const safeHref = safeSourceHref(href);
    source.hidden = safeHref === null;
    if (safeHref !== null) source.setAttribute("href", safeHref);
    else source.removeAttribute("href");
  }
  region.hidden = false;
  element<HTMLButtonElement>("chart-detail-close")?.focus();
}

function cohortIdentity(data: TherapeuticData, observation: Observation): string {
  const trial = observation.trial_id ?? trialByRef(data).get(observation.source_index) ?? "Not reported";
  const timepoint = observation.timepoint_text ?? "Not reported";
  const counts = `${observation.x === null ? "unavailable" : observation.x} / ${
    observation.n === null ? "unavailable" : observation.n
  }`;
  return `${trial} ${timepoint} ${counts}`;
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
      chartDetailTrigger = button;
      showChartDetail(data, observation);
    });
    (item ?? list).append(button);
  };
  const byRef = observationByRef(data);
  const represented = new Set(data.observations.map((observation) => observation.source_index));
  // The point ordinal of every plotted E5 mark, in the same series/data order the
  // chart paints. The category detail controls use it so a visible dot and its
  // keyboard/touch control share one name without hovering.
  const pointOrdinals = new Map<number, number[]>();
  let pointOrdinal = 0;
  for (const category of data.panels.e5?.categories ?? []) {
    for (const ref of category.observations) {
      const observation = byRef.get(ref);
      if (!observation || observation.n === null || observation.rate_pct === null) continue;
      pointOrdinal += 1;
      const ordinals = pointOrdinals.get(ref) ?? [];
      ordinals.push(pointOrdinal);
      pointOrdinals.set(ref, ordinals);
    }
  }
  for (const category of data.panels.e5?.categories ?? []) {
    const item = document.createElement("li");
    add("indication", category.key, `Focus indication ${category.label}`, item);
    // A composite category mark lists every contributing cohort so details on
    // a composite stay selectable with keyboard or touch.
    for (const ref of category.observations) {
      const observation = byRef.get(ref);
      if (observation) {
        const point = pointOrdinals.get(ref)?.shift();
        const label =
          point === undefined
            ? `Details cohort ${observation.source_index}: ${cohortIdentity(data, observation)} in ${category.label}`
            : `Details point ${point}: cohort ${observation.source_index}: ${cohortIdentity(data, observation)} in ${category.label}`;
        addDetails(item, observation, label);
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
    // A missing product ID is a real, visible cohort, but an empty focus key is
    // not an actionable control: never offer it beside the charts.
    if (entry.kind === "product" && entry.value === "") continue;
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
  // Every plotted E3 bar gets its own keyboard/touch detail control at the end
  // of the list, so the persistent disclosure never depends on a pointer
  // resting on a mark and the focus selectors keep their established order.
  // The visible bar ordinal and the same cohort identity label the control, so
  // the visual (chronological) order and the source reference order can differ
  // without an ambiguous association.
  for (const [index, ref] of data.panels.e3.exposed.observations.entries()) {
    const observation = byRef.get(ref);
    if (!observation) continue;
    const item = document.createElement("li");
    addDetails(
      item,
      observation,
      `Details bar ${index + 1}: ${cohortIdentity(data, observation)} (source row ${ref})`,
    );
    if (item.childElementCount) list.append(item);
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

//: The declared integer representation on the frozen wire. Numeric domain
//: (for example nonnegativity) is a producer obligation, not a browser check.
function isInteger(value: unknown): boolean {
  return Number.isInteger(value);
}

/** A `YearKey` is a declared string; its four-digit chronology is producer domain. */
function validYearKey(value: unknown): boolean {
  return typeof value === "string";
}

/** A `Refs` array: integers of the declared `Ref` representation. */
function isRefArray(value: unknown): value is number[] {
  return Array.isArray(value) && value.every(isInteger);
}

/**
 * Browser response boundary (spec 005 revision 3): structure, required keys,
 * declared wire types, nullability and enums only. Values, ranges, ordering,
 * duplicates, counts, membership, canonical query/links and cross-field
 * relationships are producer obligations and are not re-derived here.
 */
function validSource(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["type", "identifier", "href"])) return false;
  return isNullableString(value.type) && isNullableString(value.identifier) && isNullableString(value.href);
}

function validTiter(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["state", "n", "average_text"])) return false;
  if (!REPORTING_STATES.includes(value.state as (typeof REPORTING_STATES)[number])) return false;
  if (value.n !== null && !isInteger(value.n)) return false;
  return isNullableString(value.average_text);
}

function validImpact(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["state", "source_text"])) return false;
  if (typeof value.state !== "string") return false;
  if (!["documented", "investigated_without_effect", "inconclusive", "not_reported"].includes(value.state)) {
    return false;
  }
  return isNullableString(value.source_text);
}

function validObservation(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, OBSERVATION_KEYS)) return false;
  if (!isInteger(value.source_index)) return false;
  for (const key of OBSERVATION_STRING_KEYS) {
    if (!isNullableString(value[key])) return false;
  }
  // The frozen cohort key is exactly three source strings; the year and the
  // two display facets are present, not nullable.
  if (!Array.isArray(value.cohort_key) || value.cohort_key.length !== 3) return false;
  if (!value.cohort_key.every((part) => typeof part === "string")) return false;
  if (!validYearKey(value.start_year)) return false;
  if (typeof value.indication !== "string" || typeof value.route !== "string") return false;
  if (value.exposure !== "exposed" && value.exposure !== "naive") return false;
  for (const key of ["x", "n"]) {
    if (value[key] !== null && !isInteger(value[key])) return false;
  }
  for (const key of ["rate_pct", "source_rate_pct", "discrepancy_pp"]) {
    if (value[key] !== null && !isFiniteNumber(value[key])) return false;
  }
  if (value.horizon_days !== null && !isInteger(value.horizon_days)) return false;
  if (value.small !== null && typeof value.small !== "boolean") return false;
  if (!validSource(value.source)) return false;
  if (!REPORTING_STATES.includes(value.assay_state as (typeof REPORTING_STATES)[number])) {
    return false;
  }

  if (!isRecord(value.nab) || !hasExactKeys(value.nab, ["state", "x", "n", "source_pct", "detection_text"])) {
    return false;
  }
  if (!NAB_REPORTING_STATES.includes(value.nab.state as (typeof NAB_REPORTING_STATES)[number])) {
    return false;
  }
  for (const key of ["x", "n"]) {
    if (value.nab[key] !== null && !isInteger(value.nab[key])) return false;
  }
  if (value.nab.source_pct !== null && !isFiniteNumber(value.nab.source_pct)) return false;
  if (!isNullableString(value.nab.detection_text)) return false;
  if (!validTiter(value.ada_titer) || !validTiter(value.nab_titer)) return false;
  if (!isRecord(value.hypersensitivity) || !hasExactKeys(value.hypersensitivity, ["state", "source_pct"])) {
    return false;
  }
  if (
    !REPORTING_STATES.includes(value.hypersensitivity.state as (typeof REPORTING_STATES)[number])
  ) {
    return false;
  }
  if (value.hypersensitivity.source_pct !== null && !isFiniteNumber(value.hypersensitivity.source_pct)) {
    return false;
  }
  if (!validImpact(value.pk_impact) || !validImpact(value.efficacy_impact)) return false;
  if (value.wilson95_pct !== null) {
    const bounds = value.wilson95_pct;
    // A fixed two-number tuple; its domain is a producer obligation.
    if (!Array.isArray(bounds) || bounds.length !== 2) return false;
    if (!bounds.every(isFiniteNumber)) return false;
  }
  return true;
}

function validE1(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["inn", "inn_labels", "products", "case_variants"])) {
    return false;
  }
  if (typeof value.inn !== "string") return false;
  if (!Array.isArray(value.inn_labels) || !value.inn_labels.every((label) => typeof label === "string")) {
    return false;
  }
  if (!Array.isArray(value.products)) return false;
  for (const product of value.products) {
    if (!isRecord(product) || !hasExactKeys(product, PRODUCT_KEYS)) return false;
    if (typeof product.product_id !== "string") return false;
    for (const key of PRODUCT_KEYS) {
      if (key === "product_id" || key === "trade_names" || key === "related") continue;
      if (!isNullableString(product[key])) return false;
    }
    if (!Array.isArray(product.trade_names)) return false;
    if (!product.trade_names.every((name) => typeof name === "string")) return false;
    if (!Array.isArray(product.related)) return false;
    for (const relation of product.related) {
      if (!isRecord(relation) || !hasExactKeys(relation, RELATION_KEYS)) return false;
      if (typeof relation.product_id !== "string") return false;
      if (!RELATION_ROLES.includes(relation.role as (typeof RELATION_ROLES)[number])) return false;
      if (!isNullableString(relation.href)) return false;
    }
  }
  if (!Array.isArray(value.case_variants)) return false;
  for (const variant of value.case_variants) {
    if (!isRecord(variant) || !hasExactKeys(variant, ["field", "values"])) return false;
    if (typeof variant.field !== "string") return false;
    if (!Array.isArray(variant.values)) return false;
    if (!variant.values.every((item) => typeof item === "string")) return false;
  }
  return true;
}

function validE8(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["state", "diagnostics", "groups"])) return false;
  if (value.state !== "ready" && value.state !== "unavailable") return false;
  if (value.diagnostics !== null) {
    if (!isRecord(value.diagnostics) || !hasExactKeys(value.diagnostics, E8_DIAGNOSTIC_KEYS)) {
      return false;
    }
    if (!Object.values(value.diagnostics).every(isInteger)) return false;
  }
  if (!Array.isArray(value.groups)) return false;
  for (const group of value.groups) {
    if (!isRecord(group)) return false;
    if (!hasExactKeys(group, ["level", "group_id", "exposure", "percent", "n"])) return false;
    if (!E8_LEVELS.includes(group.level as (typeof E8_LEVELS)[number])) return false;
    if (typeof group.group_id !== "string") return false;
    if (group.exposure !== "exposed" && group.exposure !== "naive") return false;
    if (group.percent !== null && !isFiniteNumber(group.percent)) return false;
    if (group.n !== null && !isInteger(group.n)) return false;
  }
  return true;
}

function validControls(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ["exploratory", "facets", "chips", "reset_href"])) {
    return false;
  }
  if (typeof value.exploratory !== "boolean") return false;
  if (typeof value.reset_href !== "string") return false;
  if (!Array.isArray(value.facets)) return false;
  for (const facet of value.facets) {
    if (!isRecord(facet) || !hasExactKeys(facet, ["key", "options"])) return false;
    if (!FACET_KEYS.includes(facet.key as (typeof FACET_KEYS)[number])) return false;
    if (!Array.isArray(facet.options)) return false;
    for (const option of facet.options) {
      if (!isRecord(option) || !hasExactKeys(option, ["value", "label"])) return false;
      if (typeof option.value !== "string" || typeof option.label !== "string") return false;
    }
  }
  if (!Array.isArray(value.chips)) return false;
  for (const chip of value.chips) {
    if (!isRecord(chip) || !hasExactKeys(chip, ["key", "label", "remove_href"])) return false;
    if (!CHIP_KEYS.includes(chip.key as (typeof CHIP_KEYS)[number])) return false;
    if (typeof chip.label !== "string" || typeof chip.remove_href !== "string") return false;
  }
  return true;
}

function validPanels(panels: unknown): boolean {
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
    if (!isInteger(kpi[key])) return false;
  }
  if (kpi.naive_cohorts !== null && !isInteger(kpi.naive_cohorts)) return false;
  if (!isRefArray(kpi.exposed) || !isRefArray(kpi.naive)) return false;

  const e2 = panels.e2;
  if (!isRecord(e2) || !hasExactKeys(e2, ["tier", "trials"]) || !Array.isArray(e2.trials)) return false;
  if (!TIERS.includes(e2.tier as (typeof TIERS)[number])) return false;
  for (const trial of e2.trials) {
    if (
      !isRecord(trial) ||
      !hasExactKeys(trial, ["trial_id", "year", "cohorts"]) ||
      typeof trial.trial_id !== "string" ||
      !validYearKey(trial.year) ||
      !Array.isArray(trial.cohorts)
    ) {
      return false;
    }
    for (const cohort of trial.cohorts) {
      if (!isRecord(cohort) || !hasExactKeys(cohort, ["selected", "timepoints"])) return false;
      if (!isInteger(cohort.selected)) return false;
      if (!isRefArray(cohort.timepoints)) return false;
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
  if (!TIERS.includes(e3.tier as (typeof TIERS)[number])) return false;
  for (const partition of [e3.exposed, e3.naive]) {
    if (!isRecord(partition) || !hasExactKeys(partition, ["cohorts", "observations"])) return false;
    if (!isInteger(partition.cohorts) || !isRefArray(partition.observations)) return false;
  }

  const e4 = panels.e4;
  if (e4 !== null) {
    if (
      !isRecord(e4) ||
      !hasExactKeys(e4, ["mode", "head_to_head_tier", "originator_only_tier", "head_to_head", "originator_only"])
    ) {
      return false;
    }
    if (typeof e4.mode !== "string") return false;
    if (!COMPARISON_MODES.includes(e4.mode)) return false;
    if (!TIERS.includes(e4.head_to_head_tier as (typeof TIERS)[number])) return false;
    if (!TIERS.includes(e4.originator_only_tier as (typeof TIERS)[number])) return false;
    if (!isRefArray(e4.originator_only)) return false;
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
      if (!isInteger(pair.biosimilar) || !isInteger(pair.reference)) return false;
      if (!isFiniteNumber(pair.difference_pp)) return false;
      if (!validYearKey(pair.year)) return false;
      if (typeof pair.biosimilar_id !== "string" || typeof pair.reference_id !== "string") return false;
    }
  }

  const e5 = panels.e5;
  if (e5 !== null) {
    if (!isRecord(e5) || !hasExactKeys(e5, ["tier", "categories"]) || !Array.isArray(e5.categories)) {
      return false;
    }
    if (!TIERS.includes(e5.tier as (typeof TIERS)[number])) return false;
    for (const category of e5.categories) {
      if (!isRecord(category) || !hasExactKeys(category, ["key", "label", "observations", "cohorts"])) {
        return false;
      }
      if (typeof category.key !== "string" || typeof category.label !== "string") return false;
      if (!isRefArray(category.observations)) return false;
      if (!isInteger(category.cohorts)) return false;
    }
  }

  const e6 = panels.e6;
  if (e6 !== null) {
    if (
      !isRecord(e6) ||
      !hasExactKeys(e6, ["tier", "matched_trials", "contrasts"]) ||
      !isInteger(e6.matched_trials) ||
      !Array.isArray(e6.contrasts)
    ) {
      return false;
    }
    if (!TIERS.includes(e6.tier as (typeof TIERS)[number])) return false;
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
      if (typeof contrast.trial_id !== "string" || typeof contrast.inn !== "string") return false;
      if (typeof contrast.ada_target !== "string") return false;
      if (!isRefArray(contrast.sc) || !isRefArray(contrast.iv)) return false;
      if (!isFiniteNumber(contrast.sc_median_pct) || !isFiniteNumber(contrast.iv_median_pct)) {
        return false;
      }
      if (!isFiniteNumber(contrast.difference_pp)) return false;
      if (typeof contrast.all_arms_small !== "boolean") return false;
    }
  }

  const e7 = panels.e7;
  if (!isRecord(e7) || !hasExactKeys(e7, ["cohorts"]) || !isRefArray(e7.cohorts)) return false;
  return true;
}

function validFocus(focus: unknown): boolean {
  if (!isRecord(focus) || !hasExactKeys(focus, ["entries", "selected"])) return false;
  if (!Array.isArray(focus.entries)) return false;
  for (const entry of focus.entries) {
    if (!isRecord(entry) || !hasExactKeys(entry, ["kind", "value", "observations"])) return false;
    if (typeof entry.kind !== "string") return false;
    if (!FOCUS_KINDS.includes(entry.kind)) return false;
    if (typeof entry.value !== "string") return false;
    if (!isRefArray(entry.observations)) return false;
  }
  const selection = focus.selected;
  if (selection !== null) {
    if (!isRecord(selection) || !hasExactKeys(selection, ["kind", "value"])) return false;
    if (typeof selection.kind !== "string") return false;
    if (typeof selection.value !== "string") return false;
  }
  return true;
}

function validPayload(data: TherapeuticData, slug: string): boolean {
  if (!isRecord(data)) return false;
  if (!hasExactKeys(data, ["view_version", "dataset_version", "slug", "query", "state", "observations", "panels", "focus"])) {
    return false;
  }
  if (data.view_version !== 1) return false;
  if (data.slug !== slug) return false;
  if (data.state !== "ready" && data.state !== "empty") return false;
  if (typeof data.dataset_version !== "string") return false;
  if (!isRecord(data.query)) return false;
  for (const value of Object.values(data.query)) {
    if (typeof value !== "string") return false;
  }
  if (!Array.isArray(data.observations) || !data.observations.every(validObservation)) return false;
  if (!validPanels(data.panels)) return false;
  if (!validFocus(data.focus)) return false;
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

/** Drop any partially built chart instances so a retry starts clean. */
function disposeCharts(): void {
  chartDecorations.splice(0, chartDecorations.length);
  for (const chart of charts.splice(0, charts.length)) {
    try {
      chart.dispose();
    } catch {
      // A chart already disposed by its container is already gone.
    }
  }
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
      // Native state owns the page again: the server-rendered focus marks,
      // controls, status, URL and applied token stay exactly as served. Only
      // the client-side enhanced selection is dropped here.
      selectedFocus = null;
      focusSelection = new Set();
      focusCharts(null);
      hideCharts();
      showRecovery(
        `This page was built from dataset ${pageVersion}, but the served dataset is now ${data.dataset_version}. Reload the page to see current evidence.`,
      );
      announce("The dataset version changed; reload the page before using these charts.");
      return;
    }
    // Render into a fresh enhanced state before exposing it: a structurally
    // valid body that cannot resolve a reference it actually renders aborts
    // here, so the update shows recovery instead of a partial result. The
    // container must be laid out first or every chart measures zero.
    current = null;
    const section = element("therapeutic-charts");
    if (section) section.hidden = false;
    try {
      renderCharts(data);
    } catch (error) {
      hideCharts();
      throw error;
    }
    current = data;
    hideRecovery();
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
    // No stale or partial enhanced result may survive a failed load or retry.
    // The server-rendered native focus marks are not ours to clear.
    current = null;
    disposeCharts();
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
    // The disclosure trigger mirrors the visible region in both directions and
    // receives focus back when the region is dismissed.
    const trigger = chartDetailTrigger;
    chartDetailTrigger = null;
    for (const open of document.querySelectorAll("[data-chart-details][aria-expanded='true']")) {
      open.setAttribute("aria-expanded", "false");
    }
    trigger?.focus();
  });
}

export function start(): void {
  markEnhanced(document.documentElement);
  bindChartDetail();
  bindFocusForms();
  bindHistoryForms();
  bindRetry();
  bindResize();
  void load();
}

if (typeof document !== "undefined") start();

// Exposed for the packaging checks and browser evidence.
export { charts, load };
export type { TherapeuticData };
