// "Why this number?" on the Explore page (DEC-106): the pure helpers behind the view. They read
// the evidence envelope that `POST /v1/query` already returned with the answer and draw it as a
// chain: metric -> measures -> tables -> business rules (with their version) -> row filters ->
// SQL fingerprint, plus freshness and caveats. Nothing is fetched and nothing is computed: every
// item is the envelope's own, so the row filters are only the caller's (the server puts no one
// else's in it). "Compare with the previous period" turns the answer's request into a prefilled
// form for the existing `POST /v1/explain-change` (DEC-63, DEC-88); the server computes both
// periods. They import types only, so `tests/test_console_why.py` runs this file with Node.

import type { ChangeForm } from "./change";
import type { Evidence, StructuredFilter } from "@/lib/api";

export interface WhyMetric {
  name: string;
  type: string;
  formula: string | null;
}

export interface WhyMeasure {
  name: string;
  agg: string | null;
  model: string | null;
  /** The metrics that read it. */
  metrics: string[];
}

export interface WhyTable {
  table: string;
  /** The models read from it. */
  models: string[];
}

export interface WhyRule {
  name: string;
  kind: string;
  used_as: string[];
  /** The version the answer used: the day it took effect (null for a rule with one version). */
  effective_from: string | null;
  current_version: boolean;
  versions: number | null;
  tests: { status: string; passed: number; total: number };
}

export interface WhyRowFilter {
  model: string;
  name: string;
  filter: string | null;
  /** The caller's own claim values that the filter reads. */
  user_fields: Record<string, unknown>;
  /** False for a filter the caller's claims activate on a model this answer does not read. */
  applied: boolean;
}

export interface WhyFreshness {
  model: string;
  data_through: string | null;
  age_days: number | null;
  max_age: string | null;
  stale: boolean | null;
  error: string | null;
}

/** The evidence of one answer as the steps of the chain, each the envelope's own items. */
export interface WhyChain {
  metrics: WhyMetric[];
  measures: WhyMeasure[];
  tables: WhyTable[];
  rules: WhyRule[];
  rowFilters: WhyRowFilter[];
  sql: { hash: string; dialect: string; dataSource: string | null };
  freshness: WhyFreshness[];
  caveats: string[];
}

type EnvelopeMeasure = { name: string; model?: string; table?: string; agg?: string };
// Kept loose: an envelope from an older server may lack a field; nothing here assumes one.
type EnvelopeRowFilter = { model: string; name: string; filter?: string; user_fields?: Record<string, unknown> };

function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

/** The chain of an answer, from its evidence envelope only, in the envelope's order. */
export function whyChain(evidence: Evidence): WhyChain {
  const metrics: WhyMetric[] = evidence.metrics.map((m) => ({ name: m.name, type: m.type, formula: m.formula }));

  const measures = new Map<string, WhyMeasure>();
  const tables = new Map<string, WhyTable>();
  for (const metric of evidence.metrics) {
    for (const m of list<EnvelopeMeasure>(metric.measures)) {
      const entry = measures.get(m.name) ?? { name: m.name, agg: m.agg ?? null, model: m.model ?? null, metrics: [] };
      if (!entry.metrics.includes(metric.name)) entry.metrics.push(metric.name);
      measures.set(m.name, entry);
      if (m.table) {
        const table = tables.get(m.table) ?? { table: m.table, models: [] };
        if (m.model && !table.models.includes(m.model)) table.models.push(m.model);
        tables.set(m.table, table);
      }
    }
  }

  const rules: WhyRule[] = evidence.rules.map((r) => ({
    name: r.name,
    kind: r.kind,
    used_as: r.used_as,
    effective_from: r.effective_from,
    current_version: r.current_version,
    versions: typeof r.versions === "number" ? r.versions : null,
    tests: r.tests,
  }));

  const policies = evidence.policies;
  const rowFilter = (f: EnvelopeRowFilter, applied: boolean): WhyRowFilter => ({
    model: f.model,
    name: f.name,
    filter: applied && typeof f.filter === "string" ? f.filter : null,
    user_fields: f.user_fields ?? {},
    applied,
  });
  const rowFilters = [
    ...list<EnvelopeRowFilter>(policies.row_filters).map((f) => rowFilter(f, true)),
    ...list<EnvelopeRowFilter>(policies.row_filters_not_applied).map((f) => rowFilter(f, false)),
  ];

  const freshness: WhyFreshness[] = list<Record<string, unknown>>(evidence.freshness).map((f) => ({
    model: String(f.model),
    data_through: typeof f.data_through === "string" ? f.data_through : null,
    age_days: typeof f.age_days === "number" ? f.age_days : null,
    max_age: typeof f.max_age === "string" ? f.max_age : null,
    stale: typeof f.stale === "boolean" ? f.stale : null,
    error: typeof f.error === "string" ? f.error : null,
  }));

  return {
    metrics,
    measures: [...measures.values()],
    tables: [...tables.values()],
    rules,
    rowFilters,
    sql: { hash: evidence.sql.hash, dialect: evidence.data_source.dialect, dataSource: evidence.data_source.name },
    freshness,
    caveats: [...evidence.caveats],
  };
}

// --- Compare with the previous period -------------------------------------------------------

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;
const DAY_MS = 86_400_000;
const RULE_REF = /^\{rule\.[A-Za-z_][A-Za-z0-9_]*\}$/;
const OPS: readonly StructuredFilter["op"][] = [
  "=", "!=", "<>", "<", "<=", ">", ">=", "in", "not in", "is null", "is not null",
];
/** Most dimensions explain_change splits by from the console (MAX_CHANGE_DIMENSIONS in change.ts). */
const MAX_SPLIT = 3;

function isDay(text: unknown): text is string {
  if (typeof text !== "string" || !ISO_DAY.test(text)) return false;
  const parsed = new Date(`${text}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === text;
}

function shift(day: string, days: number): string {
  return new Date(Date.parse(`${day}T00:00:00Z`) + days * DAY_MS).toISOString().slice(0, 10);
}

/** `orders.ordered_at__month` -> `orders.ordered_at`. */
function base(dimension: string): string {
  return dimension.replace(/__(hour|day|week|month|quarter|year)$/, "");
}

export interface Period {
  start: string;
  end: string;
}

/**
 * The period of equal length that ends the day before `period` starts (both days included):
 * 2026-11-01..2026-11-30 (30 days) -> 2026-10-02..2026-10-31. Day arithmetic only.
 */
export function previousPeriod(period: Period): Period {
  const days = Math.round((Date.parse(`${period.end}T00:00:00Z`) - Date.parse(`${period.start}T00:00:00Z`)) / DAY_MS) + 1;
  return { start: shift(period.start, -days), end: shift(period.start, -1) };
}

/** The grain a dimension reference names (`orders.ordered_at__day` -> `day`), or null. */
function grainOf(dimension: string): string | null {
  const m = /__(hour|day|week|month|quarter|year)$/.exec(dimension);
  return m ? m[1] : null;
}

/**
 * The closed period of days a request's filters keep on one time dimension, read only where it
 * is exactly the days `explain_change` compares (`<time>__day >= start AND <= end`):
 * - on `<time>__day`, `>=`/`>` give the start, `<=`/`<` the end and `=` a single day;
 * - on the time dimension itself (a date or a timestamp), only `>=` a day for the start and `<`
 *   a day for the end (half-open at midnight). `<=`, `>` or `=` a day stop or start at midnight
 *   on a timestamp, so they would not be whole days and are refused;
 * - any other grain (hour, week, month, quarter, year) is refused.
 * Null unless exactly one time dimension has both a start and an end and every filter on it
 * is one of those.
 */
export function requestPeriod(
  filters: unknown[],
  timeDimensions: string[],
): (Period & { timeDimension: string }) | null {
  const bounds = new Map<string, { start: string | null; end: string | null; ok: boolean }>();
  const later = (a: string | null, x: string) => (a === null || x > a ? x : a);
  const earlier = (a: string | null, x: string) => (a === null || x < a ? x : a);
  for (const f of filters) {
    if (!f || typeof f !== "object") continue;
    const { dimension, op, value } = f as StructuredFilter;
    if (typeof dimension !== "string" || !timeDimensions.includes(base(dimension))) continue;
    const key = base(dimension);
    const b = bounds.get(key) ?? { start: null, end: null, ok: true };
    bounds.set(key, b);
    const grain = grainOf(dimension);
    if (!isDay(value) || (grain !== null && grain !== "day")) {
      b.ok = false;
      continue;
    }
    if (grain === "day") {
      if (op === ">=") b.start = later(b.start, value);
      else if (op === ">") b.start = later(b.start, shift(value, 1));
      else if (op === "<=") b.end = earlier(b.end, value);
      else if (op === "<") b.end = earlier(b.end, shift(value, -1));
      else if (op === "=") {
        b.start = later(b.start, value);
        b.end = earlier(b.end, value);
      } else b.ok = false;
    } else if (op === ">=") b.start = later(b.start, value);
    else if (op === "<") b.end = earlier(b.end, shift(value, -1));
    else b.ok = false;
  }
  const closed = [...bounds].filter(([, b]) => b.ok && b.start !== null && b.end !== null && b.start <= b.end);
  if (closed.length !== 1 || bounds.size !== 1) return null;
  const [timeDimension, b] = closed[0];
  return { timeDimension, start: b.start!, end: b.end! };
}

/** Why an answer cannot be compared with its previous period; worded in lib/i18n.tsx (`why.compare.*`). */
export type CompareProblem = "metrics" | "period" | "filters";

/** The "Why did this change?" form an answer opens: its metric, filters and split, both periods. */
export type ChangePrefill = Pick<
  ChangeForm,
  "metric" | "timeDimension" | "beforeStart" | "beforeEnd" | "afterStart" | "afterEnd" | "dimensions"
> & {
  filters: (string | StructuredFilter)[];
  /** The answer's own reference dates, when its request named them. */
  asOf?: string;
  rulesAsOf?: string;
};

/**
 * The comparison of an answer with the period of equal length just before it, as the prefilled
 * form and the Explore link that opens it, or why it cannot be made. Built from the answer's
 * request in its evidence: one metric, a closed period of days on one time dimension, the other
 * filters carried over unchanged (structured filters and business rules only), and the request's
 * other dimensions (up to three) as the split.
 */
export function compareWithPrevious(
  evidence: { request?: unknown; metrics?: { measures?: { model?: string }[] }[]; policies?: { row_filters?: { model: string }[] } },
  timeDimensions: string[],
): { prefill: ChangePrefill; href: string; unfiltered: string[] } | { problem: CompareProblem } {
  const request = (evidence.request ?? {}) as {
    metrics?: unknown;
    dimensions?: unknown;
    filters?: unknown;
    as_of?: unknown;
    rules_as_of?: unknown;
  };
  const metrics = list<string>(request.metrics);
  if (metrics.length !== 1 || typeof metrics[0] !== "string") return { problem: "metrics" };
  const filters = list<unknown>(request.filters);
  const period = requestPeriod(filters, timeDimensions);
  if (!period) return { problem: "period" };
  const carried: (string | StructuredFilter)[] = [];
  for (const f of filters) {
    if (typeof f === "string" && RULE_REF.test(f)) carried.push(f);
    else if (f && typeof f === "object" && typeof (f as StructuredFilter).dimension === "string") {
      if (base((f as StructuredFilter).dimension) !== period.timeDimension) carried.push(f as StructuredFilter);
    } else return { problem: "filters" };
  }
  const dimensions = list<string>(request.dimensions)
    .filter((d) => typeof d === "string" && !timeDimensions.includes(base(d)))
    .filter((d, i, all) => all.indexOf(d) === i)
    .slice(0, MAX_SPLIT);
  const before = previousPeriod(period);
  const prefill: ChangePrefill = {
    metric: metrics[0],
    timeDimension: period.timeDimension,
    beforeStart: before.start,
    beforeEnd: before.end,
    afterStart: period.start,
    afterEnd: period.end,
    dimensions,
    filters: carried,
  };
  // The same reference dates as the answer, so rules and "today" read the same day.
  if (isDay(request.as_of)) prefill.asOf = request.as_of;
  if (isDay(request.rules_as_of)) prefill.rulesAsOf = request.rules_as_of;
  return { prefill, href: changeHref(prefill), unfiltered: unfilteredModels(evidence, carried) };
}

/**
 * The models whose row filter (the caller's own) restricted the answer only because one of its
 * dimensions read the model. The comparison's period values are the metric alone under the
 * carried filters (`explain_change`'s totals), which read the metric's own models and those of
 * the filters, so a row filter on any other model does not restrict them and the period values
 * can differ from the answer. The page says so before the comparison is opened.
 */
function unfilteredModels(
  evidence: { metrics?: { measures?: { model?: string }[] }[]; policies?: { row_filters?: { model: string }[] } },
  carried: (string | StructuredFilter)[],
): string[] {
  const read = new Set<string>();
  for (const metric of list<{ measures?: { model?: string }[] }>(evidence.metrics)) {
    for (const m of list<{ model?: string }>(metric.measures)) if (m.model) read.add(m.model);
  }
  for (const f of carried) if (typeof f !== "string") read.add(f.dimension.split(".")[0]);
  const models = list<{ model: string }>(evidence.policies?.row_filters).map((f) => f.model);
  return models.filter((m, i) => models.indexOf(m) === i && !read.has(m));
}

/** The Explore link that opens "Why did this change?" with `prefill`. */
export function changeHref(prefill: ChangePrefill): string {
  const q = new URLSearchParams();
  q.set("view", "change");
  q.set("metric", prefill.metric);
  if (prefill.timeDimension) q.set("time", prefill.timeDimension);
  q.set("before_start", prefill.beforeStart);
  q.set("before_end", prefill.beforeEnd);
  q.set("after_start", prefill.afterStart);
  q.set("after_end", prefill.afterEnd);
  if (prefill.asOf) q.set("as_of", prefill.asOf);
  if (prefill.rulesAsOf) q.set("rules_as_of", prefill.rulesAsOf);
  for (const d of prefill.dimensions) q.append("split", d);
  for (const f of prefill.filters) q.append("filter", typeof f === "string" ? f : JSON.stringify(f));
  return `/explore/?${q.toString()}`;
}

function parseFilter(text: string): string | StructuredFilter | null {
  if (RULE_REF.test(text)) return text;
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
  const { dimension, op, value, ...rest } = parsed as Record<string, unknown>;
  if (Object.keys(rest).length || typeof dimension !== "string" || !OPS.includes(op as StructuredFilter["op"])) {
    return null;
  }
  const scalar = (v: unknown) => typeof v === "string" || typeof v === "number" || typeof v === "boolean";
  if (value !== undefined && !scalar(value) && !(Array.isArray(value) && value.every(scalar))) return null;
  const filter: StructuredFilter = { dimension, op: op as StructuredFilter["op"] };
  if (value !== undefined) filter.value = value as StructuredFilter["value"];
  return filter;
}

/**
 * The prefilled form a `changeHref` link carries, read back from the page's query string
 * (as `[name, value]` pairs), or null when the link carries no periods. Anything malformed is
 * left out; the server checks the request again when it is sent.
 */
export function prefillFromParams(params: [string, string][]): ChangePrefill | null {
  const one = (name: string) => params.find(([k]) => k === name)?.[1] ?? "";
  const all = (name: string) => params.filter(([k]) => k === name).map(([, v]) => v);
  const days = ["before_start", "before_end", "after_start", "after_end"].map(one);
  if (!days.every(isDay)) return null;
  const asOf = one("as_of");
  const rulesAsOf = one("rules_as_of");
  return {
    ...(isDay(asOf) ? { asOf } : {}),
    ...(isDay(rulesAsOf) ? { rulesAsOf } : {}),
    metric: one("metric"),
    timeDimension: one("time"),
    beforeStart: days[0],
    beforeEnd: days[1],
    afterStart: days[2],
    afterEnd: days[3],
    dimensions: all("split").filter(Boolean).slice(0, MAX_SPLIT),
    filters: all("filter")
      .map(parseFilter)
      .filter((f): f is string | StructuredFilter => f !== null),
  };
}
