"use client";

// Ready for agents (DEC-104): each metric's readiness checks with how to fix each gap, the
// verified questions with their latest check, and whether the model is approved for agents.
// Everything is computed by the server from the model and the check runs.

import { BadgeCheck, CircleAlert } from "lucide-react";
import { useMemo, useState } from "react";
import { TableFrame } from "@/components/table";
import { Card, Code, Empty, Loader, MemberLink, PageHeader, Rich } from "@/components/ui";
import {
  endpoints,
  type MetricReadiness,
  type Readiness,
  type ReadinessCheck,
  type VerifiedQuestion,
} from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";
import { useLoad } from "@/lib/session";

export default function ReadyPage() {
  const { t } = useI18n();
  const loaded = useLoad(endpoints.readiness, "readiness");
  return (
    <>
      <PageHeader title={t("ready.title")} lead={t("ready.lead")} />
      <Loader loaded={loaded}>{(r) => <ReadyBody r={r} />}</Loader>
    </>
  );
}

function ReadyBody({ r }: { r: Readiness }) {
  const { t } = useI18n();
  return (
    <div className="space-y-6">
      <Approval r={r} />
      <Card title={t("ready.metrics")}>
        <MetricTable metrics={r.metrics} />
      </Card>
      <Card title={t("ready.questions")}>
        <p className="mb-4 text-sm text-slate-600 dark:text-slate-400">
          <Rich text={t("ready.questionsLead")} />
        </p>
        <QuestionTable questions={r.verified_questions} />
      </Card>
    </div>
  );
}

function Approval({ r }: { r: Readiness }) {
  const { t } = useI18n();
  const Icon = r.approved ? BadgeCheck : CircleAlert;
  return (
    <section
      className={`flex items-start gap-3 rounded-xl border p-4 ${
        r.approved
          ? "border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-100"
          : "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100"
      }`}
      aria-live="polite"
    >
      <Icon className="mt-0.5 h-5 w-5 shrink-0" aria-hidden />
      <div>
        <div className="font-semibold">{r.approved ? t("ready.approved") : t("ready.notApproved")}</div>
        {r.approved ? (
          <p className="mt-0.5 text-sm">{t("ready.approvedHelp")}</p>
        ) : (
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm">
            {r.reasons.map((reason) => (
              <li key={reason.code}>
                <Rich text={t(`ready.reason.${reason.code}` as Key, { count: reason.count ?? 0 })} />
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function fixText(t: (key: Key, params?: Record<string, string | number>) => string, name: string, c: ReadinessCheck) {
  const dimensions = (c.dimensions ?? []).map((d) => `\`${d}\``).join(", ");
  return t(`ready.fix.${c.check}` as Key, { name, dimensions });
}

function MetricTable({ metrics }: { metrics: MetricReadiness[] }) {
  const { t } = useI18n();
  const [onlyGaps, setOnlyGaps] = useState(false);
  // Lowest score first, so the metrics that need work come to the top.
  const shown = useMemo(
    () =>
      [...metrics]
        .filter((m) => !onlyGaps || !m.ready)
        .sort((a, b) => a.score - b.score || a.name.localeCompare(b.name)),
    [metrics, onlyGaps],
  );
  if (!metrics.length) return <Empty>{t("common.none")}</Empty>;
  return (
    <>
      <label className="mb-3 inline-flex items-center gap-2 text-sm text-slate-600 dark:text-slate-400">
        <input type="checkbox" checked={onlyGaps} onChange={(e) => setOnlyGaps(e.target.checked)} />
        {t("ready.onlyGaps")}
      </label>
      <TableFrame>
        <table className="w-full text-sm">
          <thead className="border-b border-slate-200 bg-slate-50/80 text-left text-xs font-medium text-slate-500 dark:border-slate-800 dark:bg-slate-900">
            <tr>
              <th className="px-4 py-2">{t("table.name")}</th>
              <th className="px-4 py-2 text-right">{t("ready.colScore")}</th>
              <th className="hidden px-4 py-2 md:table-cell">{t("ready.colGaps")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {shown.map((m) => (
              <tr key={m.name} className="align-top">
                <td className="px-4 py-3">
                  <MemberLink id={`metric:${m.name}`}>{m.name}</MemberLink>
                  <ul className="mt-1 flex flex-wrap gap-1">
                    {m.checks.map((c) => (
                      <li
                        key={c.check}
                        className={`rounded px-1.5 py-0.5 text-xs ${
                          c.ok
                            ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200"
                            : "bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-200"
                        }`}
                      >
                        <span aria-hidden>{c.ok ? "✓ " : "· "}</span>
                        {t(`ready.check.${c.check}` as Key)}
                      </li>
                    ))}
                  </ul>
                  <ul className="mt-2 space-y-1 text-slate-600 md:hidden dark:text-slate-400">
                    {m.checks
                      .filter((c) => !c.ok)
                      .map((c) => (
                        <li key={c.check}>
                          <Rich text={fixText(t, m.name, c)} />
                        </li>
                      ))}
                  </ul>
                </td>
                <td className="px-4 py-3 text-right tabular-nums">
                  {m.ready ? (
                    <span className="font-medium text-emerald-700 dark:text-emerald-400">{t("ready.ready")}</span>
                  ) : (
                    `${m.score}%`
                  )}
                </td>
                <td className="hidden px-4 py-3 text-slate-600 md:table-cell dark:text-slate-400">
                  <ul className="space-y-1">
                    {m.checks
                      .filter((c) => !c.ok)
                      .map((c) => (
                        <li key={c.check}>
                          <Rich text={fixText(t, m.name, c)} />
                        </li>
                      ))}
                  </ul>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableFrame>
    </>
  );
}

const OUTCOME_STYLE: Record<string, string> = {
  pass: "text-emerald-700 dark:text-emerald-400",
  fail: "text-rose-700 dark:text-rose-400",
  error: "text-rose-700 dark:text-rose-400",
  skipped: "text-slate-500",
};

function QuestionTable({ questions }: { questions: VerifiedQuestion[] }) {
  const { t, date } = useI18n();
  if (!questions.length) return <Empty><Rich text={t("ready.noQuestions")} /></Empty>;
  return (
    <TableFrame>
      <table className="w-full text-sm">
        <thead className="border-b border-slate-200 bg-slate-50/80 text-left text-xs font-medium text-slate-500 dark:border-slate-800 dark:bg-slate-900">
          <tr>
            <th className="px-4 py-2">{t("ready.colQuestion")}</th>
            <th className="px-4 py-2 text-right">{t("ready.colLatest")}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {questions.map((q) => {
            // A pass without `expect` only proves the request runs.
            const unchecked = q.latest?.outcome === "pass" && (q.latest.checked === false || !q.has_expect);
            return (
            <tr key={q.id} className="align-top">
              <td className="px-4 py-3">
                <div className="font-medium text-slate-900 dark:text-slate-100">{q.question}</div>
                <div className="mt-1 break-all text-xs text-slate-500">
                  <Code>{q.id}</Code> · {q.has_expect ? t("ready.expectValues") : t("ready.runsOnly")}
                </div>
                <div className="mt-1 break-all">
                  <Code>{JSON.stringify(q.request)}</Code>
                </div>
                {q.problem && <div className="mt-1 text-rose-700 dark:text-rose-300">{q.problem}</div>}
              </td>
              <td className="px-4 py-3 text-right">
                {q.latest ? (
                  <>
                    <div className={`font-medium ${OUTCOME_STYLE[unchecked ? "skipped" : q.latest.outcome] ?? ""}`}>
                      {unchecked ? t("ready.outcome.unchecked") : t(`ready.outcome.${q.latest.outcome}` as Key)}
                    </div>
                    <div className="text-xs text-slate-500">{date(q.latest.at)}</div>
                    {q.latest.outcome !== "pass" && q.latest.detail && (
                      <div className="mt-1 max-w-xs text-left text-xs text-slate-600 dark:text-slate-400">
                        {q.latest.detail}
                      </div>
                    )}
                  </>
                ) : (
                  <span className="text-slate-500">{t("ready.notChecked")}</span>
                )}
              </td>
            </tr>
            );
          })}
        </tbody>
      </table>
    </TableFrame>
  );
}
