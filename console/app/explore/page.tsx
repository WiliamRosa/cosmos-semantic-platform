"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { QueryExplorer } from "@/components/QueryExplorer";
import { Empty, Loader, PageHeader, Rich } from "@/components/ui";
import { DEMO, endpoints } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useLoad } from "@/lib/session";
import { ChangeExplorer } from "./ChangeExplorer";
import { type ChangePrefill, prefillFromParams } from "./why";

export default function ExplorePage() {
  return (
    <Suspense>
      <Explore />
    </Suspense>
  );
}

type View = "query" | "change";

function Explore() {
  const { t } = useI18n();
  const params = useSearchParams();
  const view: View = params.get("view") === "change" ? "change" : "query";
  const metric = params.get("metric") ?? undefined;
  // A link from an answer's "Compare with the previous period" (DEC-106) carries the form.
  const prefill = view === "change" ? prefillFromParams([...params.entries()]) : null;
  return (
    <>
      <PageHeader title={t("explore.title")} lead={t("explore.lead")} />
      <Views view={view} metric={metric} />
      {DEMO ? (
        <Empty>
          <Rich text={t("explore.demo")} />
        </Empty>
      ) : (
        <Members view={view} metric={metric} prefill={prefill} />
      )}
    </>
  );
}

/** The two views of the page; `?view=change` opens "Why did this change?" (DEC-88). */
function Views({ view, metric }: { view: View; metric?: string }) {
  const { t } = useI18n();
  const href = (v: View) => {
    const q = new URLSearchParams();
    if (v === "change") q.set("view", "change");
    if (metric) q.set("metric", metric);
    const s = q.toString();
    return `/explore/${s ? `?${s}` : ""}`;
  };
  const tab = (v: View, label: string) => (
    <Link
      href={href(v)}
      aria-current={view === v ? "page" : undefined}
      className={`rounded-lg px-3 py-1.5 text-sm font-medium ${
        view === v
          ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900"
          : "text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50 dark:text-slate-300 dark:ring-slate-700 dark:hover:bg-slate-800"
      }`}
    >
      {label}
    </Link>
  );
  return (
    <nav aria-label={t("explore.views")} className="mb-6 flex flex-wrap gap-2">
      {tab("query", t("explore.view.query"))}
      {tab("change", t("explore.view.change"))}
    </nav>
  );
}

/** Loads what a request can ask for; `?metric=` preselects a metric. */
function Members({ view, metric, prefill }: { view: View; metric?: string; prefill: ChangePrefill | null }) {
  const loaded = useLoad(endpoints.members, "explore:members");
  return (
    <Loader loaded={loaded}>
      {(members) =>
        view === "change" ? (
          <ChangeExplorer members={members} initialMetric={metric} prefill={prefill} />
        ) : (
          <QueryExplorer members={members} initialMetric={metric} />
        )
      }
    </Loader>
  );
}
