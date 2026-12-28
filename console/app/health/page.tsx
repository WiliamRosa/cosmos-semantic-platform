"use client";

import { CheckCircle2, XCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ReconciliationTable } from "@/components/ReconciliationTable";
import { Pagination } from "@/components/table";
import { Card, Empty, ListSkeleton, Loader, MemberLink, PageHeader, Rich } from "@/components/ui";
import { endpoints, type Reconciliation } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { markTour } from "@/lib/tour";
import { useLoad } from "@/lib/session";
import { FreshnessTable } from "./FreshnessTable";
import { ReconciliationPanel } from "./ReconciliationPanel";
import { pageInfo } from "@/lib/table";

const SIZE = 10;

export default function HealthPage() {
  const { t, date, count } = useI18n();
  const [page, setPage] = useState(1);
  // The server pages the runs, so the whole history stays reachable.
  const loaded = useLoad(() => endpoints.runs({ offset: (page - 1) * SIZE, limit: SIZE }), `runs:${page}`);
  // The latest freshness of each model that declares it (DEC-90), from the overview.
  const overview = useLoad(() => endpoints.overview(), "overview");
  const freshness = overview.data?.freshness ?? [];
  // The case whose detail panel is open (DEC-65).
  const [open, setOpen] = useState<Reconciliation | null>(null);
  const close = useCallback(() => setOpen(null), []);
  // The guided tour on Get started (DEC-111) counts this step as seen.
  useEffect(() => markTour("health"), []);
  return (
    <>
      <PageHeader title={t("health.title")} lead={t("health.lead")} />
      {open && <ReconciliationPanel row={open} onClose={close} onRan={loaded.reload} />}
      {freshness.length > 0 && (
        <Card title={t("health.freshness.title")} className="mb-6">
          <p className="mb-2 text-sm text-slate-500">
            <Rich text={t("health.freshness.lead")} />
          </p>
          <FreshnessTable rows={freshness} showDate />
        </Card>
      )}
      <Loader
        loaded={loaded}
        skeleton={
          <Card>
            <ListSkeleton rows={5} />
          </Card>
        }
      >
        {({ runs, total, runs_log_unreadable }) => {
          if (runs_log_unreadable) {
            // A malformed line in the runs log (DEC-183): no run is shown rather than an older
            // one presented as the latest.
            return <Empty>{t("reason.runs_log_unreadable")}</Empty>;
          }
          if (total === 0) {
            return (
              <Empty>
                <Rich text={t("overview.noCheck")} />
              </Empty>
            );
          }
          const info = pageInfo(total, page, SIZE);
          return (
            <div className={`space-y-6 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
              <div className="text-sm text-slate-500" aria-live="polite">
                {count(total, "table.result", "table.results")}
              </div>
              {runs.map((run) => {
                const bad =
                  run.rule_tests.failed > 0 ||
                  run.reconciliations.some((r) => r.outcome === "fail" || r.outcome === "error") ||
                  (run.freshness_mode === "fail" &&
                    (run.freshness ?? []).some((f) => f.status === "stale" || f.status === "error"));
                const Icon = bad ? XCircle : CheckCircle2;
                return (
                  <Card
                    key={run.run_id}
                    title={
                      <span className="flex items-center gap-2">
                        <Icon
                          className={`h-4 w-4 ${bad ? "text-rose-500" : "text-emerald-500"}`}
                          aria-label={bad ? t("overview.checkFail") : t("overview.checkOk")}
                        />
                        {date(run.at)}
                        {run.data_source ? ` · ${run.data_source}` : ""}
                      </span>
                    }
                    action={<span className="font-mono text-xs text-slate-400">{run.run_id}</span>}
                  >
                    <div className="mb-4 text-sm">
                      <span className="font-medium">{t("health.ruleTests")}:</span>{" "}
                      <span className="tabular-nums">
                        {run.rule_tests.passed}/{run.rule_tests.total}
                      </span>
                      {run.rule_tests.failures.map((f) => (
                        <div key={`${f.rule}${f.test}`} className="mt-1 text-rose-700 dark:text-rose-300">
                          <MemberLink id={`rule:${f.rule}`}>{f.rule}</MemberLink> #{f.test}: {f.detail}
                        </div>
                      ))}
                    </div>
                    {run.reconciliations.length > 0 && (
                      <ReconciliationTable cases={run.reconciliations} onOpen={setOpen} />
                    )}
                    {(run.freshness ?? []).length > 0 && (
                      <div className={run.reconciliations.length > 0 ? "mt-4" : ""}>
                        <div className="mb-1 text-sm font-medium">{t("health.freshness.title")}</div>
                        <FreshnessTable rows={run.freshness ?? []} mode={run.freshness_mode} />
                      </div>
                    )}
                  </Card>
                );
              })}
              {info.pages > 1 && (
                <div className="overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
                  <Pagination
                    page={info.page}
                    pages={info.pages}
                    from={info.from}
                    to={info.to}
                    total={total}
                    size={SIZE}
                    onPage={(p) => {
                      setPage(p);
                      window.scrollTo({ top: 0, behavior: "smooth" });
                    }}
                  />
                </div>
              )}
            </div>
          );
        }}
      </Loader>
    </>
  );
}
