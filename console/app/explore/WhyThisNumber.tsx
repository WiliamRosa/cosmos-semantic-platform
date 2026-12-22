"use client";

// "Why this number?" (DEC-106): the evidence of an answer drawn as a chain, metric -> measures ->
// tables -> business rules with their version -> row filters -> SQL fingerprint, with freshness
// and caveats when the envelope has them. It reads only the evidence `POST /v1/query` returned
// with the answer (see ./why.ts): no request, no number computed here. "Compare with the
// previous period" opens the existing "Why did this change?" view prefilled; the server
// computes both periods when the analyst presses Explain the change.

import { GitCompareArrows } from "lucide-react";
import Link from "next/link";
import { useEffect } from "react";
import { Card, Code, Rich } from "@/components/ui";
import type { Evidence } from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";
import { markTour } from "@/lib/tour";
import { compareWithPrevious, whyChain } from "./why";

function Step({ title, last, children }: { title: string; last?: boolean; children: React.ReactNode }) {
  return (
    <li className="relative pl-6">
      <span aria-hidden className="absolute left-0 top-1.5 h-2.5 w-2.5 rounded-full bg-sky-600 dark:bg-sky-400" />
      {!last && (
        <span aria-hidden className="absolute left-[4px] top-4 bottom-[-0.75rem] w-px bg-slate-300 dark:bg-slate-700" />
      )}
      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      <div className="mt-1 space-y-1 text-sm">{children}</div>
    </li>
  );
}

function Note({ children }: { children: React.ReactNode }) {
  return <span className="text-xs text-slate-500">{children}</span>;
}

export function WhyThisNumber({ evidence, timeDimensions }: { evidence: Evidence; timeDimensions: string[] }) {
  const { t } = useI18n();
  const chain = whyChain(evidence);
  const compare = compareWithPrevious(evidence, timeDimensions);
  const none = <div className="text-slate-500">{t("why.none")}</div>;
  // The guided tour on Get started (DEC-111) counts this step as seen.
  useEffect(() => markTour("why"), []);

  return (
    <Card
      title={t("why.title")}
      action={
        "href" in compare ? (
          <Link
            href={compare.href}
            title={t("why.compareHint")}
            className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50 dark:text-slate-300 dark:ring-slate-700 dark:hover:bg-slate-800"
          >
            <GitCompareArrows className="h-3.5 w-3.5" aria-hidden />
            {t("why.compare")}
          </Link>
        ) : undefined
      }
    >
      <p className="mb-4 text-sm text-slate-600 dark:text-slate-400">{t("why.lead")}</p>
      {"problem" in compare && (
        <p className="mb-4 text-xs text-slate-500">
          <Rich text={t(`why.compare.${compare.problem}` as Key)} />
        </p>
      )}
      {"unfiltered" in compare && compare.unfiltered.length > 0 && (
        <p className="mb-4 text-xs text-amber-700 dark:text-amber-300">
          <Rich text={t("why.compare.unfiltered", { models: compare.unfiltered.map((m) => `\`${m}\``).join(", ") })} />
        </p>
      )}
      <ol className="space-y-3">
        <Step title={t("why.step.metric")}>
          {chain.metrics.map((m) => (
            <div key={m.name}>
              <span className="font-medium">{m.name}</span> <Note>({m.type})</Note>
              {m.formula && (
                <div className="mt-0.5">
                  <Code>{m.formula}</Code>
                </div>
              )}
            </div>
          ))}
        </Step>
        <Step title={t("why.step.measures")}>
          {chain.measures.length
            ? chain.measures.map((m) => (
                <div key={m.name}>
                  <span className="font-medium">{m.name}</span>{" "}
                  <Note>
                    ({[m.agg, m.model].filter(Boolean).join(" · ")}
                    {chain.metrics.length > 1 ? ` · ${t("why.readBy", { metrics: m.metrics.join(", ") })}` : ""})
                  </Note>
                </div>
              ))
            : none}
        </Step>
        <Step title={t("why.step.tables")}>
          {chain.tables.length
            ? chain.tables.map((x) => (
                <div key={x.table}>
                  <Code>{x.table}</Code> <Note>({t("why.models", { models: x.models.join(", ") })})</Note>
                </div>
              ))
            : none}
        </Step>
        <Step title={t("why.step.rules")}>
          {chain.rules.length
            ? chain.rules.map((r) => (
                <div key={r.name}>
                  <span className="font-medium">{r.name}</span>{" "}
                  <Note>
                    ({[
                      r.used_as.join(", "),
                      r.effective_from ? t("why.version", { day: r.effective_from }) : t("why.versionOnly"),
                      r.versions && r.versions > 1 ? t("why.versions", { n: r.versions }) : null,
                      r.current_version ? null : t("why.versionOld"),
                      t("explore.tests", { passed: r.tests.passed, total: r.tests.total }),
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                    )
                  </Note>
                </div>
              ))
            : none}
        </Step>
        <Step title={t("why.step.rowFilters")}>
          {chain.rowFilters.length ? (
            chain.rowFilters.map((f) => {
              const values = Object.entries(f.user_fields);
              return (
                <div key={`${f.model}.${f.name}`} className={f.applied ? "" : "text-slate-500"}>
                  <span className="font-medium">
                    {f.model}.{f.name}
                  </span>
                  {f.filter && (
                    <>
                      {" "}
                      <Code>{f.filter}</Code>
                    </>
                  )}
                  {values.length > 0 && (
                    <Note>
                      {" "}
                      ({t("why.yourValues")}: {values.map(([k, v]) => `${k} = ${String(v)}`).join(", ")})
                    </Note>
                  )}
                  {!f.applied && (
                    <div>
                      <Note>
                        <Rich text={t("why.notApplied", { model: f.model })} />
                      </Note>
                    </div>
                  )}
                </div>
              );
            })
          ) : (
            <div className="text-slate-500">{t("why.noRowFilters")}</div>
          )}
        </Step>
        <Step
          title={t("why.step.sql")}
          last={chain.freshness.length === 0 && chain.caveats.length === 0}
        >
          <div>
            <span title={chain.sql.hash} className="font-mono text-xs break-all">
              {t("why.sqlHash", { hash: `${chain.sql.hash.slice(0, 16)}…` })}
            </span>{" "}
            <Note>
              ({chain.sql.dataSource ? `${chain.sql.dataSource} · ` : ""}
              {chain.sql.dialect})
            </Note>
          </div>
        </Step>
        {chain.freshness.length > 0 && (
          <Step title={t("why.step.freshness")} last={chain.caveats.length === 0}>
            {chain.freshness.map((f) => (
              <div key={f.model}>
                <span className="font-medium">{f.model}</span>{" "}
                <Note>
                  {f.data_through !== null && f.age_days !== null
                    ? t("why.dataThrough", { day: f.data_through, days: f.age_days, max: f.max_age ?? "—" })
                    : t("why.freshnessUnknown")}
                </Note>
                {f.stale && (
                  <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-800 dark:bg-amber-950 dark:text-amber-200">
                    {t("why.stale")}
                  </span>
                )}
              </div>
            ))}
          </Step>
        )}
        {chain.caveats.length > 0 && (
          <Step title={t("why.step.caveats")} last>
            <ul className="list-disc space-y-1 pl-5 text-slate-600 dark:text-slate-400">
              {chain.caveats.map((c) => (
                <li key={c}>
                  <Rich text={c} />
                </li>
              ))}
            </ul>
          </Step>
        )}
      </ol>
    </Card>
  );
}
