"use client";

import { Bot, User } from "lucide-react";
import Link from "next/link";
import type { AnswerRow, ViewAsMarker } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

export function AnswerList({ answers }: { answers: AnswerRow[] }) {
  const { t, date, number, count } = useI18n();
  return (
    <ul className="divide-y divide-slate-100 dark:divide-slate-800">
      {answers.map((a) => {
        const Icon = a.channel === "mcp" ? Bot : User;
        return (
          <li key={a.query_id ?? a.at}>
            <Link
              href={a.query_id ? `/answers/?id=${encodeURIComponent(a.query_id)}` : "/answers/"}
              className="flex items-start gap-3 px-1 py-3 hover:bg-slate-50 dark:hover:bg-slate-800/50"
            >
              <Icon className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
              <div className="min-w-0 flex-1">
                <div className="truncate text-sm font-medium">
                  {a.metrics.join(", ") || "—"}
                  {a.dimensions.length > 0 && (
                    <span className="font-normal text-slate-500"> · {a.dimensions.join(", ")}</span>
                  )}
                </div>
                <div className="text-xs text-slate-500">
                  {a.subject ?? "—"} · {a.channel} · {date(a.at)}
                  {a.data_source ? ` · ${a.data_source}` : ""}
                  {a.view_as && (
                    <span className="ml-1 rounded bg-amber-100 px-1.5 py-0.5 font-medium text-amber-900 dark:bg-amber-950 dark:text-amber-200">
                      {t("answers.viewAs", { who: viewAsWho(a.view_as) })}
                    </span>
                  )}
                </div>
              </div>
              <div className="shrink-0 text-right text-xs">
                {a.outcome === "ok" ? (
                  <span className="tabular-nums text-slate-600 dark:text-slate-400">
                    {count(a.row_count, "answers.row", "answers.rows")} · {number(a.duration_ms)} ms
                  </span>
                ) : (
                  <span className="text-rose-700 dark:text-rose-300">{t("answers.failed")}</span>
                )}
              </div>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

/** Whom a View as answer (DEC-109) was produced as: the subject, or the entered claims. */
export function viewAsWho(marker: ViewAsMarker): string {
  if (marker.as.subject) return marker.as.subject;
  const claims = Object.entries(marker.as.user_context).map(([k, v]) => `${k}=${String(v)}`);
  return `${claims.join(", ") || "—"} (${marker.as.channel})`;
}
