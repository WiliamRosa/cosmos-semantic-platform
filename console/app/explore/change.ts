// "Why did this change?" on the Explore page (DEC-88): the pure helpers behind the view. They
// build the body of the existing `POST /v1/explain-change` from the form, and turn its answer
// into table rows. The numbers are the endpoint's, passed through unchanged: nothing here adds,
// subtracts or divides a contribution (the server ranks the values, sums the rest into `other`
// and computes `share_of_change`). They import types only, so `tests/test_console_change.py`
// runs this file with Node as it is.

import type {
  ChangeBreakdown,
  ChangeQueryRole,
  ChangeRequest,
  ChangeResult,
  StructuredFilter,
} from "@/lib/api";

/** Most dimensions the console splits by (the API allows more; three keep the page readable). */
export const MAX_CHANGE_DIMENSIONS = 3;
/** Values per dimension: the API's default and maximum (`DEFAULT_CHANGE_VALUES` in service.py). */
export const DEFAULT_CHANGE_VALUES = 20;
export const MAX_CHANGE_VALUES = 100;

/** The four queries of an answer, in the order the page lists them. */
export const QUERY_ROLES: readonly ChangeQueryRole[] = ["before", "after", "before_total", "after_total"];

export interface ChangeForm {
  metric: string;
  /** Empty: the server uses the only time dimension of the metric's model. */
  timeDimension: string;
  beforeStart: string;
  beforeEnd: string;
  afterStart: string;
  afterEnd: string;
  dimensions: string[];
  limit: number;
  filters?: (string | StructuredFilter)[];
  /** The reference dates of an answer the form was opened from (DEC-106), sent as they are. */
  asOf?: string;
  rulesAsOf?: string;
}

/** Why the form cannot be sent yet; each code is worded in lib/i18n.tsx (`change.problem.*`). */
export type ChangeProblem = "metric" | "dates" | "period_order" | "dimensions" | "too_many" | "limit";

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

function isDay(text: string): boolean {
  if (!ISO_DAY.test(text)) return false;
  const parsed = new Date(`${text}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === text;
}

/**
 * The body of `POST /v1/explain-change` for the form, or the first problem that keeps it from
 * being sent. The server checks everything again (and refuses metrics that cannot be split);
 * these checks only avoid a request that is sure to be refused.
 */
export function changeRequest(form: ChangeForm): { request: ChangeRequest } | { problem: ChangeProblem } {
  if (!form.metric) return { problem: "metric" };
  const days = [form.beforeStart, form.beforeEnd, form.afterStart, form.afterEnd];
  if (!days.every(isDay)) return { problem: "dates" };
  // ISO days compare as text.
  if (form.beforeStart > form.beforeEnd || form.afterStart > form.afterEnd) return { problem: "period_order" };
  const dimensions = form.dimensions.filter((d, i) => d && form.dimensions.indexOf(d) === i);
  if (dimensions.length === 0) return { problem: "dimensions" };
  if (dimensions.length > MAX_CHANGE_DIMENSIONS) return { problem: "too_many" };
  if (!Number.isInteger(form.limit) || form.limit < 1 || form.limit > MAX_CHANGE_VALUES) return { problem: "limit" };
  const request: ChangeRequest = {
    metric: form.metric,
    before: { start: form.beforeStart, end: form.beforeEnd },
    after: { start: form.afterStart, end: form.afterEnd },
    dimensions,
    limit: form.limit,
  };
  if (form.timeDimension) request.time_dimension = form.timeDimension;
  if (form.filters && form.filters.length) request.filters = form.filters;
  if (form.asOf) request.as_of = form.asOf;
  if (form.rulesAsOf) request.rules_as_of = form.rulesAsOf;
  return { request };
}

/**
 * Default periods: the two whole calendar months before the month of `today` (an ISO day),
 * the earlier one as `before`.
 */
export function previousMonths(today: string): Pick<ChangeForm, "beforeStart" | "beforeEnd" | "afterStart" | "afterEnd"> {
  const [year, month] = today.split("-").map(Number);
  const day = (y: number, m: number, d: number) => new Date(Date.UTC(y, m - 1, d)).toISOString().slice(0, 10);
  // Day 0 of a month is the last day of the month before.
  return {
    beforeStart: day(year, month - 2, 1),
    beforeEnd: day(year, month - 1, 0),
    afterStart: day(year, month - 1, 1),
    afterEnd: day(year, month, 0),
  };
}

/** One row of a dimension's table: a value, or the values past the limit (`other`). */
export interface ChangeRow {
  kind: "value" | "other";
  /** 1 for the largest contribution; null for `other`. */
  rank: number | null;
  /** The dimension value as text; null when the value is NULL (and for `other`). */
  label: string | null;
  /** For `other`: how many values it sums. */
  values: number | null;
  before: number;
  after: number;
  change: number;
  share_of_change: number | null;
  /** The one period a value is present in, or null when it is in both (and for `other`). */
  only_in: "before" | "after" | null;
}

/** A dimension value as text: booleans and numbers as written by JSON, NULL as null. */
export function valueLabel(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/**
 * The rows of a dimension's table, in the server's order (largest contribution first), then
 * `other` when the server summed values past the limit. Every number is the response's own.
 */
export function changeRows(breakdown: ChangeBreakdown): ChangeRow[] {
  const rows: ChangeRow[] = breakdown.values.map((v, i) => ({
    kind: "value",
    rank: i + 1,
    label: valueLabel(v.value),
    values: null,
    before: v.before,
    after: v.after,
    change: v.change,
    share_of_change: v.share_of_change,
    only_in: v.present_in.length === 1 ? v.present_in[0] : null,
  }));
  const other = breakdown.other;
  if (other) {
    rows.push({
      kind: "other",
      rank: null,
      label: null,
      values: other.values,
      before: other.before,
      after: other.after,
      change: other.change,
      share_of_change: other.share_of_change,
      only_in: null,
    });
  }
  return rows;
}

/** A share of the change as a percentage (0.25 → 25), for display only; null stays null. */
export function sharePercent(share: number | null | undefined): number | null {
  return share === null || share === undefined ? null : share * 100;
}

/** The console page of an audited answer, where it can be reproduced (`POST /v1/replay`). */
export function answerHref(queryId: string): string {
  return `/answers/?id=${encodeURIComponent(queryId)}`;
}

/** The four queries an answer is made of, each with the link to its replay view. */
export function queryLinks(result: Pick<ChangeResult, "evidence">): { role: ChangeQueryRole; queryId: string; href: string }[] {
  const ids = result.evidence.query_ids;
  return QUERY_ROLES.filter((role) => ids[role]).map((role) => ({ role, queryId: ids[role], href: answerHref(ids[role]) }));
}
