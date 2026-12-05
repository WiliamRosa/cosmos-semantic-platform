"use client";

// The detail panel of one reconciliation case (DEC-65): the rows that do not match (from the
// latest stored report), the likely causes and the tolerance that applied. Admins get "Run
// now", which calls the existing POST /v1/reconcile/{case} with its rate limit and audit.

import { Play, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Cause, Rich } from "@/components/ui";
import { ApiError, type DiffRow, endpoints, type Reconciliation, type ReconciliationDetail } from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";
import { useLoad } from "@/lib/session";

type NumberFormat = (v: number, digits?: number) => string;

// Up to 6 decimals, so a small divergence (0.004) or totals that differ past the 2nd decimal
// stay visible; a nonzero value below that is shown as "<0.000001", never as zero.
const DIGITS = 6;

function amount(value: number, number: NumberFormat): string {
  if (value !== 0 && Math.abs(value) < 10 ** -DIGITS) {
    return `${value < 0 ? "-" : ""}<${number(10 ** -DIGITS, DIGITS)}`;
  }
  return number(value, DIGITS);
}

function cell(value: unknown, number: NumberFormat): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return amount(value, number);
  return String(value);
}

/** A dimension value as written: never locale-grouped (the year 2024 stays "2024"). */
function keyCell(value: unknown): string {
  return value === null || value === undefined ? "—" : String(value);
}

export function ReconciliationPanel({
  row,
  onClose,
  onRan,
}: {
  row: Reconciliation;
  onClose: () => void;
  onRan: () => void;
}) {
  const { t, number, date } = useI18n();
  const loaded = useLoad(() => endpoints.reconciliation(row.id), `reconciliation:${row.id}`);
  const [running, setRunning] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // Without the endpoint (the public demo), the panel shows what the run row already holds.
  const detail: ReconciliationDetail | null =
    loaded.data ??
    (loaded.error
      ? {
          case: { id: row.id, title: row.title },
          available: true,
          latest: { ...row, partial: false },
          stale: false,
          max_age: null,
          report: null,
          report_withheld: null,
          max_rows: 0,
          can_run: false,
        }
      : null);
  const latest = detail?.latest ?? null;
  const report = detail?.report ?? null;
  const tolerance = report?.tolerance ?? latest?.tolerance;
  const totals = report?.totals ?? latest?.totals;
  const causes = report?.causes ?? latest?.causes ?? [];
  const dimensions = latest?.dimensions ?? row.dimensions;

  const runNow = async () => {
    setRunning(true);
    setMessage(null);
    try {
      await endpoints.reconcile(row.id);
      setMessage({ ok: true, text: t("health.detail.ran") });
      loaded.reload();
      onRan();
    } catch (err) {
      setMessage({ ok: false, text: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setRunning(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-40 flex justify-end bg-slate-900/40 backdrop-blur-sm"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`${row.id} · ${row.title}`}
        className="flex h-full w-full max-w-2xl flex-col overflow-hidden border-l border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900"
      >
        <header className="flex items-start justify-between gap-3 border-b border-slate-200 p-5 dark:border-slate-800">
          <div className="min-w-0">
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              {row.id} · {row.title}
            </h2>
            <div className="mt-1 text-xs text-slate-500">{row.metrics.join(", ")}</div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {detail?.can_run && (
              <button
                type="button"
                onClick={runNow}
                disabled={running}
                className="inline-flex items-center gap-1.5 rounded-md bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-60"
              >
                <Play className="h-3.5 w-3.5" aria-hidden />
                {running ? t("health.detail.running") : t("health.detail.runNow")}
              </button>
            )}
            <button
              type="button"
              autoFocus
              onClick={onClose}
              aria-label={t("health.detail.close")}
              className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white"
            >
              <X className="h-4 w-4" aria-hidden />
            </button>
          </div>
        </header>

        <div className="flex-1 space-y-5 overflow-y-auto p-5 text-sm">
          {message && (
            <div
              role="status"
              className={`rounded-md px-3 py-2 ${
                message.ok
                  ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200"
                  : "bg-rose-50 text-rose-800 dark:bg-rose-950 dark:text-rose-200"
              }`}
            >
              {message.text}
            </div>
          )}
          {!detail ? (
            <div className="text-slate-500">{t("common.loading")}</div>
          ) : (
            <>
              <section>
                <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">
                  {t("health.detail.latest")}
                </h3>
                {latest ? (
                  <div>
                    <span className="font-medium">{t(`health.outcome.${latest.outcome}` as Key)}</span>
                    {latest.at ? ` · ${date(latest.at)}` : ""}
                    {detail.stale && detail.max_age && (
                      <span className="ml-2 rounded bg-amber-50 px-1.5 py-0.5 text-xs text-amber-900 dark:bg-amber-950 dark:text-amber-200">
                        {t("health.detail.stale", { max_age: detail.max_age })}
                      </span>
                    )}
                    {latest.detail && <div className="mt-1 text-xs text-rose-700 dark:text-rose-300">{latest.detail}</div>}
                  </div>
                ) : (
                  <div className="text-slate-500">{t("health.detail.never")}</div>
                )}
              </section>

              {causes.length > 0 && (
                <section>
                  <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">
                    {t("health.causes")}
                  </h3>
                  <ul className="space-y-1.5">
                    {causes.map((c) => (
                      <li key={c.code}>
                        <Cause code={c.code} summary={c.summary} />
                        <div className="mt-0.5 text-slate-600 dark:text-slate-400">{c.summary}</div>
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {(tolerance || totals) && (
                <section className="grid gap-4 sm:grid-cols-2">
                  {tolerance && (
                    <div>
                      <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">
                        {t("health.detail.tolerance")}
                      </h3>
                      <div className="tabular-nums">
                        ±{number(tolerance.abs_tolerance, 6)} · {number(tolerance.rel_tolerance * 100, 4)}%
                      </div>
                      <div className="text-xs text-slate-500">
                        {t(`health.detail.tolerance.${tolerance.source}` as Key)}
                      </div>
                    </div>
                  )}
                  {totals && (
                    <div>
                      <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">
                        {t("health.detail.totals")}
                      </h3>
                      <div className="tabular-nums">
                        {t("health.detail.governed")}: {amount(totals.cosmos, number)}
                        <br />
                        {t("health.detail.legacy")}: {amount(totals.legacy, number)}
                      </div>
                    </div>
                  )}
                </section>
              )}

              <section>
                <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">
                  {t("health.detail.rows")}
                </h3>
                {report ? (
                  report.diff.length === 0 ? (
                    <div className="text-slate-500">{t("health.detail.noRows")}</div>
                  ) : (
                    <>
                      <DiffTable rows={report.diff} dimensions={dimensions} number={number} />
                      {report.diff_truncated && (
                        <div className="mt-2 text-xs text-slate-500">
                          {t("health.detail.truncated", { n: report.diff.length })}
                        </div>
                      )}
                    </>
                  )
                ) : detail.report_withheld ? (
                  <div className="text-slate-500">
                    <Rich text={t(`health.detail.withheld.${detail.report_withheld}` as Key)} />
                  </div>
                ) : (
                  <div className="text-slate-500">—</div>
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function DiffTable({
  rows,
  dimensions,
  number,
}: {
  rows: DiffRow[];
  dimensions: string[];
  number: NumberFormat;
}) {
  const { t } = useI18n();
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-slate-500">
            {dimensions.map((d) => (
              <th key={d} className="py-2 pr-4 font-medium">
                {d}
              </th>
            ))}
            <th className="py-2 pr-4 text-right font-medium">{t("health.detail.governed")}</th>
            <th className="py-2 pr-4 text-right font-medium">{t("health.detail.legacy")}</th>
            <th className="py-2 pr-4 text-right font-medium">{t("health.difference")}</th>
            <th className="py-2 font-medium">{t("health.detail.side")}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {rows.map((r, i) => (
            <tr key={i}>
              {dimensions.map((d, j) => (
                <td key={d} className="py-1.5 pr-4">
                  {keyCell(r.key[j])}
                </td>
              ))}
              <td className="py-1.5 pr-4 text-right tabular-nums">{cell(r.cosmos, number)}</td>
              <td className="py-1.5 pr-4 text-right tabular-nums">{cell(r.legacy, number)}</td>
              <td className="py-1.5 pr-4 text-right tabular-nums">{cell(r.difference, number)}</td>
              <td className="py-1.5 text-xs text-slate-500">
                {r.side ? t(`health.detail.side.${r.side}` as Key) : ""}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
