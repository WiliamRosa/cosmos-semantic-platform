"use client";

import type { Freshness, FreshnessMode } from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";

/** Stale fails the check under mode "fail" (DEC-90): red; under "warn", amber. */
function statusStyle(status: Freshness["status"], mode: FreshnessMode | null | undefined): string {
  if (status === "ok") return "text-emerald-700 dark:text-emerald-300";
  if (status === "stale" || status === "error")
    return mode === "fail" ? "text-rose-700 dark:text-rose-300" : "text-amber-700 dark:text-amber-300";
  return "text-slate-500";
}

/** Each model's freshness as `cosmos check` measured it (DEC-90), next to reconciliations. */
export function FreshnessTable({
  rows,
  mode,
  showDate = false,
}: {
  rows: Freshness[];
  /** The run's mode; overview rows carry their own `freshness_mode`. */
  mode?: FreshnessMode | null;
  showDate?: boolean;
}) {
  const { t, date } = useI18n();
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-slate-500">
            <th className="py-2 pr-4 font-medium">{t("health.freshness.model")}</th>
            <th className="py-2 pr-4 font-medium">{t("health.outcome")}</th>
            <th className="py-2 pr-4 font-medium">{t("health.freshness.through")}</th>
            <th className="py-2 text-right font-medium">{t("health.freshness.age")}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {rows.map((f) => {
            const rowMode = mode ?? f.freshness_mode;
            const note =
              f.withheld === "row_filters"
                ? t("health.freshness.withheld")
                : f.reason === "row_filters_need_user"
                  ? t("health.freshness.needsUser")
                  : f.reason === "sensitive"
                    ? t("health.freshness.sensitive")
                    : f.reason === "model_error"
                      ? t("health.freshness.modelError")
                      : f.status === "stale" && rowMode === "warn"
                    ? t("health.freshness.warnOnly")
                    : f.detail;
            return (
              <tr key={f.model} className="align-top">
                <td className="py-2 pr-4">
                  <div className="font-medium">{f.model}</div>
                  <div className="font-mono text-xs text-slate-500">
                    {f.time_dimension}
                    {showDate && f.at ? ` · ${date(f.at)}` : ""}
                  </div>
                </td>
                <td className={`py-2 pr-4 font-medium ${statusStyle(f.status, rowMode)}`}>
                  {t(`health.freshness.status.${f.status}` as Key)}
                  {note && <div className="text-xs font-normal">{note}</div>}
                </td>
                <td className="py-2 pr-4 tabular-nums">{f.data_through ?? "—"}</td>
                <td className="py-2 text-right tabular-nums">
                  {f.age_days != null
                    ? t("health.freshness.ageValue", { days: f.age_days, max: f.max_age })
                    : t("health.freshness.maxAge", { max: f.max_age })}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
