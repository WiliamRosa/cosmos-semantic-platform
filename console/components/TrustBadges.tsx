"use client";

// Trust badges per metric and measure (DEC-105). Each badge says why, in its tooltip and in
// the member page; a badge with no data behind it is "unknown", never a pass.

import type { TrustBadge, TrustReason, TrustStatus } from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";

export const STYLE: Record<TrustStatus, { pill: string; mark: string }> = {
  yes: {
    pill: "bg-emerald-50 text-emerald-800 ring-emerald-200 dark:bg-emerald-950 dark:text-emerald-200 dark:ring-emerald-800",
    mark: "✓",
  },
  warn: {
    pill: "bg-amber-50 text-amber-900 ring-amber-200 dark:bg-amber-950 dark:text-amber-200 dark:ring-amber-800",
    mark: "!",
  },
  no: {
    pill: "bg-rose-50 text-rose-800 ring-rose-200 dark:bg-rose-950 dark:text-rose-200 dark:ring-rose-800",
    mark: "✕",
  },
  unknown: {
    pill: "bg-white text-slate-500 ring-slate-300 dark:bg-slate-900 dark:text-slate-400 dark:ring-slate-700",
    mark: "?",
  },
};
// "Changed recently" is information, not a verdict: shown in blue rather than green.
const CHANGED_YES = "bg-sky-50 text-sky-800 ring-sky-200 dark:bg-sky-950 dark:text-sky-200 dark:ring-sky-800";

function useTrustText() {
  const { t, date } = useI18n();
  const param = (key: string, value: unknown): string => {
    if (Array.isArray(value)) {
      return value
        .map((v) =>
          v && typeof v === "object" && "model" in v
            ? `${String((v as { model: unknown }).model)} (${String((v as { max_age?: unknown }).max_age ?? "")})`
            : String(v),
        )
        .join(", ");
    }
    if (key === "at") return date(typeof value === "string" ? value : null);
    return value === null || value === undefined ? "—" : String(value);
  };
  const reason = (r: TrustReason): string[] => {
    const params: Record<string, string> = {};
    for (const [k, v] of Object.entries(r)) if (k !== "code") params[k] = param(k, v);
    const code = r.code === "owner" && r.model ? "owner_inherited" : r.code;
    const out = [t(`trust.reason.${code}` as Key, params)];
    if (Array.isArray(r.undeclared) && r.undeclared.length) {
      out.push(t("trust.reason.freshness_undeclared", params));
    }
    return out;
  };
  const explain = (b: TrustBadge): string[] => b.reasons.flatMap(reason);
  return { t, explain };
}

export function TrustPills({ badges }: { badges?: TrustBadge[] | null }) {
  const { t, explain } = useTrustText();
  if (!badges?.length) return null;
  return (
    <ul className="mt-1.5 flex flex-wrap gap-1" aria-label={t("trust.title")}>
      {badges.map((b) => {
        const name = t(`trust.badge.${b.badge}` as Key);
        const status = t(`trust.status.${b.status}` as Key);
        const why = explain(b).join("\n");
        const style = b.badge === "changed" && b.status === "yes" ? CHANGED_YES : STYLE[b.status].pill;
        return (
          <li
            key={b.badge}
            title={`${name}: ${status}\n${why}`}
            aria-label={`${name}: ${status}. ${why}`}
            className={`inline-flex cursor-help items-center gap-1 whitespace-nowrap rounded-full px-1.5 py-0.5 text-[11px] font-medium ring-1 ring-inset ${style}`}
          >
            <span aria-hidden>{STYLE[b.status].mark}</span>
            {name}
          </li>
        );
      })}
    </ul>
  );
}

export function TrustList({ badges }: { badges: TrustBadge[] }) {
  const { t, explain } = useTrustText();
  return (
    <ul className="space-y-3">
      {badges.map((b) => {
        const style = b.badge === "changed" && b.status === "yes" ? CHANGED_YES : STYLE[b.status].pill;
        return (
          <li key={b.badge} className="flex flex-col gap-1 sm:flex-row sm:items-start sm:gap-3">
            <span
              className={`inline-flex w-fit shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset sm:w-44 ${style}`}
            >
              <span aria-hidden>{STYLE[b.status].mark}</span>
              {t(`trust.badge.${b.badge}` as Key)}: {t(`trust.status.${b.status}` as Key)}
            </span>
            <div className="text-sm">
              <div className="text-slate-500">{t(`trust.help.${b.badge}` as Key)}</div>
              <ul className="text-slate-700 dark:text-slate-300">
                {explain(b).map((line, i) => (
                  <li key={i}>{line}</li>
                ))}
              </ul>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
