// The freshness pill next to an answer on the Explore page (DEC-181): the same "is this
// current?" judgment an agent gets. It reads `check_freshness`, the block the evidence of
// `POST /v1/query` already carries when a model the answer reads declares `freshness`
// (DEC-178): the latest `cosmos check`'s judgment from `data_freshness` (DEC-129), restricted to
// the models read. Nothing is fetched and nothing is computed. A model's day and age that the
// server withheld (its row filters need a user attribute, DEC-90) stay withheld: the pill then
// says so instead of naming a day. It imports types only, so
// `tests/test_console_explore_freshness.py` runs this file with Node.

import type { CheckFreshness, TrustStatus } from "@/lib/api";

/** One line of the pill's tooltip: an i18n key and its parameters. */
export interface FreshnessLine {
  key: string;
  params: Record<string, string>;
}

export interface FreshnessSummary {
  status: TrustStatus;
  lines: FreshnessLine[];
}

const STATUSES: TrustStatus[] = ["yes", "warn", "no", "unknown"];

function text(value: unknown): string {
  return value === null || value === undefined ? "—" : String(value);
}

/** The pill for an answer, or null when the evidence carries no `check_freshness` (no model
 * the answer reads declares freshness): then nothing is shown. */
export function freshnessSummary(block: CheckFreshness | null | undefined): FreshnessSummary | null {
  if (!block || !Array.isArray(block.models) || !block.models.length) return null;
  const status = STATUSES.includes(block.status) ? block.status : "unknown";
  const lines: FreshnessLine[] = [];
  if (block.reason === "runs_log_unreadable") {
    lines.push({ key: "trust.reason.runs_log_unreadable", params: {} });
  }
  for (const m of block.models) {
    const params = {
      model: text(m.model),
      max_age: text(m.max_age),
      checked_on: text(m.checked_on),
      data_through: text(m.data_through),
      age_days: text(m.age_days),
    };
    if (m.withheld) {
      lines.push({ key: "explore.freshness.withheld", params });
    } else {
      lines.push({ key: `trust.reason.${m.reason}`, params });
    }
  }
  return { status, lines };
}
