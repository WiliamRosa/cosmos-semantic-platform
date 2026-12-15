"use client";

// The guided tour (DEC-111): five steps through the console, from picking a metric to checking
// the Checks page. Each step is ticked from the server's state where it has one, otherwise from what this
// browser has seen (see lib/tour.ts). Hiding the tour is remembered in this browser only.

import { CheckCircle2, Circle, Compass, Database } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Card, Progress, Rich } from "@/components/ui";
import type { OnboardingStep } from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";
import { readTour, setTourDismissed, type TourMemory, type TourStepId, tourSteps } from "@/lib/tour";

const HREF: Record<TourStepId, string> = {
  catalog: "/catalog/?kind=metric",
  explore: "/explore/",
  why: "/explore/",
  agent: "#connect",
  health: "/health/",
};

const button =
  "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50 dark:text-slate-300 dark:ring-slate-700 dark:hover:bg-slate-800";

export function GuidedTour({ steps }: { steps: OnboardingStep[] }) {
  const { t } = useI18n();
  // Read after mounting: the static export renders without the browser's storage.
  const [memory, setMemory] = useState<TourMemory | null>(null);
  useEffect(() => setMemory(readTour()), []);
  if (!memory) return null;

  if (memory.dismissed) {
    return (
      <div>
        <button type="button" className={button} onClick={() => setMemory(setTourDismissed(false))}>
          <Compass className="h-3.5 w-3.5" aria-hidden />
          {t("start.tour.show")}
        </button>
      </div>
    );
  }

  const tour = tourSteps(steps, memory);
  const done = tour.filter((s) => s.done).length;
  const source = steps.find((s) => s.id === "data_source");
  // Without a database of one's own yet: point at the two bundled demos.
  const noDatabase = ["no_source", "file_missing", "demo_data"].includes(source?.code ?? "");
  return (
    <Card
      title={<span id="tour">{t("start.tour.title")}</span>}
      action={
        <button type="button" className={button} onClick={() => setMemory(setTourDismissed(true))}>
          {t("start.tour.hide")}
        </button>
      }
    >
      <p className="mb-4 max-w-3xl text-sm text-slate-600 dark:text-slate-400">{t("start.tour.lead")}</p>
      <Progress value={done} total={tour.length} label={t("start.progress", { done, total: tour.length })} />
      <ol aria-labelledby="tour" className="mt-5 space-y-4">
        {tour.map((step, i) => {
          const Icon = step.done ? CheckCircle2 : Circle;
          return (
            <li key={step.id} className="flex gap-3" aria-current={step.next ? "step" : undefined}>
              <Icon
                className={`mt-0.5 h-5 w-5 shrink-0 ${step.done ? "text-emerald-600 dark:text-emerald-400" : step.next ? "text-sky-600 dark:text-sky-400" : "text-slate-400"}`}
                aria-hidden
              />
              <div className="min-w-0 flex-1">
                <h3 className="flex flex-wrap items-center gap-2 text-sm font-semibold text-slate-900 dark:text-slate-100">
                  {i + 1}. {t(`start.tour.step.${step.id}` as Key)}
                  {step.next && (
                    <span className="rounded-full bg-sky-100 px-2 py-0.5 text-xs font-medium text-sky-800 dark:bg-sky-950 dark:text-sky-300">
                      {t("start.tour.next")}
                    </span>
                  )}
                  {step.done && (
                    <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                      {t(step.by === "server" ? "start.tour.byServer" : "start.tour.byBrowser")}
                    </span>
                  )}
                </h3>
                <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
                  <Rich text={t(`start.tour.how.${step.id}` as Key)} />{" "}
                  <Link href={HREF[step.id]} className="font-medium text-sky-700 hover:underline dark:text-sky-400">
                    {t(`start.tour.go.${step.id}` as Key)} →
                  </Link>
                </p>
              </div>
            </li>
          );
        })}
      </ol>
      {noDatabase && (
        <p className="mt-5 flex gap-2 border-t border-slate-200 pt-4 text-sm text-slate-700 dark:border-slate-800 dark:text-slate-300">
          <Database className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" aria-hidden />
          <span>
            <Rich text={t("start.tour.demos")} />
          </span>
        </p>
      )}
    </Card>
  );
}
