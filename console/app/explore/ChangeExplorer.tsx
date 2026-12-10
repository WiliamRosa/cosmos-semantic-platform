"use client";

// "Why did this change?" (DEC-88): a metric in two periods, the change split by the values of
// one to three dimensions, from the existing `POST /v1/explain-change` (DEC-63). The page sends
// the request with the console's credential, so the caller's row filters and policies apply as
// for any API client, and the four queries the answer is made of are audited. It shows the
// endpoint's numbers as they are (see ./change.ts): the ranked contributions, their share of the
// change, `other`, the `contributions_sum_to_total` check, and a link to each query's audited
// answer, where it can be reproduced. "Compare with the previous period" on an answer (DEC-106)
// opens this view prefilled (see ./why.ts); the analyst still presses Explain the change.

import { CheckCircle2, Play, TriangleAlert, X } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { Card, Code, Empty, Rich } from "@/components/ui";
import { ApiError, type ChangeBreakdown, type ChangeResult, endpoints, type Members } from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import {
  type ChangeForm,
  changeRequest,
  changeRows,
  DEFAULT_CHANGE_VALUES,
  MAX_CHANGE_DIMENSIONS,
  MAX_CHANGE_VALUES,
  previousMonths,
  queryLinks,
  sharePercent,
} from "./change";
import type { ChangePrefill } from "./why";

type Outcome = { kind: "result"; result: ChangeResult } | { kind: "error"; message: string };

function today(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function ChangeExplorer({
  members,
  initialMetric,
  prefill,
}: {
  members: Members;
  initialMetric?: string;
  prefill?: ChangePrefill | null;
}) {
  const { t } = useI18n();
  const { requireAuth } = useSession();

  const metrics = useMemo(
    () => [...members.metrics].sort((a, b) => a.name.localeCompare(b.name)),
    [members.metrics],
  );
  const timeDimensions = members.dimensions.filter((d) => d.type === "time");
  const splitDimensions = members.dimensions.filter((d) => d.type !== "time");

  const [form, setForm] = useState<ChangeForm>(() => {
    const wanted = prefill?.metric || initialMetric;
    const metric = metrics.some((m) => m.name === wanted) ? wanted! : (metrics[0]?.name ?? "");
    if (!prefill) {
      return { metric, timeDimension: "", ...previousMonths(today()), dimensions: [], limit: DEFAULT_CHANGE_VALUES };
    }
    // From an answer's "Compare with the previous period" (DEC-106): only members this caller
    // can ask for are kept; the server checks the request again when it is sent.
    return {
      metric,
      timeDimension: timeDimensions.some((d) => d.name === prefill.timeDimension) ? prefill.timeDimension : "",
      beforeStart: prefill.beforeStart,
      beforeEnd: prefill.beforeEnd,
      afterStart: prefill.afterStart,
      afterEnd: prefill.afterEnd,
      dimensions: prefill.dimensions.filter((d) => splitDimensions.some((x) => x.name === d)),
      limit: DEFAULT_CHANGE_VALUES,
      filters: prefill.filters,
      asOf: prefill.asOf,
      rulesAsOf: prefill.rulesAsOf,
    };
  });
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  const built = changeRequest(form);
  const update = (patch: Partial<ChangeForm>) => setForm({ ...form, ...patch });

  async function submit() {
    if (!("request" in built)) return;
    setBusy(true);
    try {
      setOutcome({ kind: "result", result: await endpoints.explainChange(built.request) });
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) requireAuth();
      setOutcome({ kind: "error", message: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  }

  const field =
    "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-800";
  const label = "mb-1 block text-xs font-medium text-slate-500";
  const selected = metrics.find((m) => m.name === form.metric);

  return (
    <div className="space-y-6">
      <Card title={t("change.request")}>
        <p className="mb-4 text-sm text-slate-600 dark:text-slate-400">
          <Rich text={t("change.lead")} />
        </p>
        {prefill && <p className="mb-4 text-sm text-sky-800 dark:text-sky-300">{t("change.prefilled")}</p>}
        {(form.asOf || form.rulesAsOf) && (
          <p className="mb-4 text-xs text-slate-500">
            {[
              form.asOf ? `as_of ${form.asOf}` : null,
              form.rulesAsOf ? `rules_as_of ${form.rulesAsOf}` : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        )}
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <label htmlFor="change-metric" className={label}>
              {t("kind.metric")}
            </label>
            <select
              id="change-metric"
              value={form.metric}
              onChange={(e) => update({ metric: e.target.value })}
              className={field}
            >
              {metrics.map((m) => (
                <option key={m.name} value={m.name}>
                  {m.name}
                </option>
              ))}
            </select>
            {selected?.description && <p className="mt-1 text-xs text-slate-500">{selected.description}</p>}
          </div>
          <div>
            <label htmlFor="change-time" className={label}>
              {t("explore.time")}
            </label>
            <select
              id="change-time"
              value={form.timeDimension}
              onChange={(e) => update({ timeDimension: e.target.value })}
              className={field}
            >
              <option value="">{t("change.timeDefault")}</option>
              {timeDimensions.map((d) => (
                <option key={d.name} value={d.name}>
                  {d.name}
                </option>
              ))}
            </select>
          </div>
          <fieldset>
            <legend className={label}>{t("change.before")}</legend>
            <div className="grid grid-cols-2 gap-2">
              <input
                type="date"
                aria-label={`${t("change.before")}: ${t("change.start")}`}
                value={form.beforeStart}
                onChange={(e) => update({ beforeStart: e.target.value })}
                className={field}
              />
              <input
                type="date"
                aria-label={`${t("change.before")}: ${t("change.end")}`}
                value={form.beforeEnd}
                onChange={(e) => update({ beforeEnd: e.target.value })}
                className={field}
              />
            </div>
          </fieldset>
          <fieldset>
            <legend className={label}>{t("change.after")}</legend>
            <div className="grid grid-cols-2 gap-2">
              <input
                type="date"
                aria-label={`${t("change.after")}: ${t("change.start")}`}
                value={form.afterStart}
                onChange={(e) => update({ afterStart: e.target.value })}
                className={field}
              />
              <input
                type="date"
                aria-label={`${t("change.after")}: ${t("change.end")}`}
                value={form.afterEnd}
                onChange={(e) => update({ afterEnd: e.target.value })}
                className={field}
              />
            </div>
          </fieldset>
        </div>

        <div className="mt-5">
          <span className={label}>{t("change.splitBy", { max: MAX_CHANGE_DIMENSIONS })}</span>
          <div className="flex flex-wrap items-center gap-2">
            {form.dimensions.map((d) => (
              <span
                key={d}
                className="inline-flex items-center gap-1 rounded-lg bg-slate-100 px-2.5 py-1 text-sm dark:bg-slate-800"
              >
                {d}
                <button
                  type="button"
                  onClick={() => update({ dimensions: form.dimensions.filter((x) => x !== d) })}
                  aria-label={`${t("explore.remove")} ${d}`}
                  className="text-slate-500 hover:text-slate-900 dark:hover:text-white"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </span>
            ))}
            {form.dimensions.length < MAX_CHANGE_DIMENSIONS && (
              <select
                aria-label={t("explore.addDimension")}
                value=""
                onChange={(e) => e.target.value && update({ dimensions: [...form.dimensions, e.target.value] })}
                className={`${field} w-auto`}
              >
                <option value="">{t("explore.addDimension")}</option>
                {splitDimensions
                  .filter((d) => !form.dimensions.includes(d.name))
                  .map((d) => (
                    <option key={d.name} value={d.name}>
                      {d.name}
                      {d.sensitivity ? ` (${d.sensitivity})` : ""}
                    </option>
                  ))}
              </select>
            )}
          </div>
        </div>

        {form.filters && form.filters.length > 0 && (
          <div className="mt-5">
            <span className={label}>{t("change.carried")}</span>
            <div className="flex flex-wrap items-center gap-2 text-sm">
              {form.filters.map((f, i) => (
                <Code key={i}>
                  {typeof f === "string"
                    ? f
                    : `${f.dimension} ${f.op}${f.value === undefined ? "" : ` ${JSON.stringify(f.value)}`}`}
                </Code>
              ))}
              <button
                type="button"
                onClick={() => update({ filters: [] })}
                aria-label={t("change.clearCarried")}
                title={t("change.clearCarried")}
                className="text-slate-500 hover:text-slate-900 dark:hover:text-white"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}

        <div className="mt-5 flex flex-wrap items-end gap-3 border-t border-slate-100 pt-4 dark:border-slate-800">
          <div>
            <label htmlFor="change-limit" className={label}>
              {t("change.limit")}
            </label>
            <input
              id="change-limit"
              type="number"
              min={1}
              max={MAX_CHANGE_VALUES}
              value={form.limit}
              onChange={(e) => update({ limit: Math.trunc(Number(e.target.value)) || 0 })}
              className={`${field} w-28`}
            />
          </div>
          <div className="ml-auto">
            <button
              type="button"
              disabled={!("request" in built) || busy}
              onClick={submit}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50 dark:bg-white dark:text-slate-900"
            >
              <Play className="h-4 w-4" aria-hidden />
              {busy ? t("explore.running") : t("change.run")}
            </button>
          </div>
        </div>
        {"problem" in built && (
          <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">
            {t(`change.problem.${built.problem}` as Key, { max: MAX_CHANGE_DIMENSIONS, values: MAX_CHANGE_VALUES })}
          </p>
        )}
      </Card>

      <div aria-live="polite">
        {outcome?.kind === "error" && (
          <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200">
            {t("explore.refused")}: <Rich text={outcome.message} />
          </div>
        )}
        {outcome?.kind === "result" && <ChangeView result={outcome.result} />}
        {!outcome && <Empty>{t("change.empty")}</Empty>}
      </div>
    </div>
  );
}

function ChangeView({ result }: { result: ChangeResult }) {
  const { t, number } = useI18n();
  const e = result.evidence;
  const checks = e.checks;
  const passed = checks.contributions_sum_to_total;
  const relative = sharePercent(result.relative_change);
  const stat = (title: string, value: string, note?: string) => (
    <div className="min-w-0">
      <dt className="text-xs text-slate-500">{title}</dt>
      <dd className="text-lg font-semibold tabular-nums">{value}</dd>
      {note && <dd className="text-xs text-slate-500">{note}</dd>}
    </div>
  );
  return (
    <div className="space-y-6">
      <Card
        title={t("change.summary", { metric: result.metric })}
        action={<span className="text-xs text-slate-500">{result.time_dimension}</span>}
      >
        <dl className="grid gap-4 sm:grid-cols-3">
          {stat(t("change.before"), number(result.before.value, 2), `${result.before.start} – ${result.before.end}`)}
          {stat(t("change.after"), number(result.after.value, 2), `${result.after.start} – ${result.after.end}`)}
          {stat(
            t("change.change"),
            signed(result.change, number),
            relative === null ? t("change.noRelative") : t("change.relative", { percent: signed(relative, number, 1) }),
          )}
        </dl>
        <div
          className={`mt-4 flex items-start gap-2 rounded-lg p-3 text-sm ${
            passed
              ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200"
              : "bg-amber-50 text-amber-900 dark:bg-amber-950 dark:text-amber-200"
          }`}
        >
          {passed ? (
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          ) : (
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          )}
          <div>
            <div className="font-medium">
              <Rich text={passed ? t("change.check.passed") : t("change.check.failed")} />
            </div>
            <ul className="mt-1 space-y-0.5 text-xs">
              {Object.entries(checks.contributions.by_dimension).map(([dim, c]) => (
                <li key={dim}>
                  {dim}: {t("change.check.sum", { sum: number(c.sum, 2), total: number(checks.contributions.total_change, 2) })}{" "}
                  · {c.passed ? t("change.check.ok") : t("change.check.notOk")}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </Card>

      {result.breakdowns.map((b) => (
        <BreakdownTable key={b.dimension} breakdown={b} />
      ))}

      <Card title={t("change.queries")}>
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">{t("change.queriesLead")}</p>
        <ul className="grid gap-2 text-sm sm:grid-cols-2">
          {queryLinks(result).map((q) => (
            <li key={q.role} className="min-w-0">
              <span className="text-xs text-slate-500">{t(`change.query.${q.role}` as Key)}</span>
              <div>
                <Link
                  href={q.href}
                  className="font-mono text-xs break-all text-sky-700 hover:underline dark:text-sky-400"
                >
                  {q.queryId}
                </Link>
              </div>
            </li>
          ))}
        </ul>
        <div className="mt-4 text-sm">
          <span className="text-xs text-slate-500">{t("explore.policies")}: </span>
          {e.policies.row_filters.length
            ? e.policies.row_filters.map((f) => `${f.model}.${f.name}`).join(", ")
            : t("explore.noRowFilters")}
        </div>
        {e.caveats.length > 0 && (
          <>
            <h3 className="mt-5 text-xs font-semibold uppercase tracking-wide text-slate-500">{t("explore.caveats")}</h3>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-400">
              {e.caveats.map((c) => (
                <li key={c}>
                  <Rich text={c} />
                </li>
              ))}
            </ul>
          </>
        )}
        <details className="mt-5">
          <summary className="cursor-pointer text-sm text-slate-500">{t("explore.rawEvidence")}</summary>
          <pre className="mt-2 max-h-96 overflow-auto rounded-lg bg-slate-100 p-4 text-xs dark:bg-slate-800">
            {JSON.stringify(e, null, 2)}
          </pre>
        </details>
      </Card>
    </div>
  );
}

/** A number with its sign (`+12`, `-3`), formatted for the language. */
function signed(value: number | null, number: (v: number | null, digits?: number) => string, digits = 2): string {
  if (value === null) return "—";
  const text = number(value, digits);
  return value > 0 ? `+${text}` : text;
}

function BreakdownTable({ breakdown }: { breakdown: ChangeBreakdown }) {
  const { t, number, count } = useI18n();
  const rows = changeRows(breakdown);
  const right = "px-3 py-1.5 text-right tabular-nums";
  return (
    <Card
      title={t("change.by", { dimension: breakdown.dimension })}
      action={<span className="text-xs text-slate-500">{count(breakdown.value_count, "change.value", "change.values")}</span>}
    >
      {rows.length ? (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-left text-xs text-slate-500 dark:border-slate-800">
                <th scope="col" className="px-3 py-2 font-medium">
                  #
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  {breakdown.dimension}
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  {t("change.before")}
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  {t("change.after")}
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  {t("change.contribution")}
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  {t("change.share")}
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => {
                const share = sharePercent(r.share_of_change);
                return (
                  <tr
                    key={i}
                    className={`border-b border-slate-100 last:border-0 dark:border-slate-800 ${
                      r.kind === "other" ? "italic text-slate-600 dark:text-slate-400" : ""
                    }`}
                  >
                    <td className="px-3 py-1.5 text-slate-500 tabular-nums">{r.rank ?? ""}</td>
                    <td className="px-3 py-1.5">
                      {r.kind === "other"
                        ? t("change.other", { n: r.values ?? 0 })
                        : (r.label ?? <span className="text-slate-500">{t("change.null")}</span>)}
                      {r.only_in && (
                        <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600 not-italic dark:bg-slate-800 dark:text-slate-300">
                          {t(`change.onlyIn.${r.only_in}` as Key)}
                        </span>
                      )}
                    </td>
                    <td className={right}>{number(r.before, 2)}</td>
                    <td className={right}>{number(r.after, 2)}</td>
                    <td className={`${right} font-medium`}>{signed(r.change, number)}</td>
                    <td className={right}>{share === null ? "—" : `${number(share, 1)}%`}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty>{t("explore.noRows")}</Empty>
      )}
    </Card>
  );
}
