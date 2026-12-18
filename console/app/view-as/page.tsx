"use client";

// View as (DEC-109, first slice), admins only: pick a user the audit log already shows, or
// enter claims for the declared `user_context` fields, and a channel (a person, or an AI agent
// through MCP). The page then shows the row filters and personal-data rules that apply to that
// user, and runs requests as that user would. The server applies the admin's own row filters
// as well, so View as never shows more than the admin may see; every answer's evidence carries
// `view_as`. Leaving the page, or "Exit", ends View as: nothing is remembered.

import { Eye, LogOut, UserRoundSearch } from "lucide-react";
import { useState } from "react";
import { QueryExplorer } from "@/components/QueryExplorer";
import { Card, Code, Empty, Loader, PageHeader, Rich } from "@/components/ui";
import { ApiError, DEMO, endpoints, type ViewAsOptions, type ViewAsTarget } from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";
import { useLoad } from "@/lib/session";

const field =
  "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-800";
const label = "mb-1 block text-xs font-medium text-slate-500";
const primary =
  "inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50 dark:bg-white dark:text-slate-900";

type Claim = string | number | boolean;

export default function ViewAsPage() {
  const { t } = useI18n();
  return (
    <>
      <PageHeader title={t("viewAs.title")} lead={t("viewAs.lead")} />
      {DEMO ? (
        <Empty>
          <Rich text={t("viewAs.demo")} />
        </Empty>
      ) : (
        <ViewAs />
      )}
    </>
  );
}

function ViewAs() {
  const { t } = useI18n();
  const loaded = useLoad(endpoints.viewAsOptions, "view-as:options");
  const [target, setTarget] = useState<ViewAsTarget | null>(null);
  if (loaded.error instanceof ApiError && loaded.error.status === 403) {
    return (
      <Empty>
        <Rich text={t("viewAs.forbidden")} />
      </Empty>
    );
  }
  return (
    <Loader loaded={loaded}>
      {(options) =>
        target ? (
          <Viewing target={target} onExit={() => setTarget(null)} />
        ) : (
          <Picker options={options} onStart={setTarget} />
        )
      }
    </Loader>
  );
}

function describe(target: ViewAsTarget): string {
  if (target.subject) return target.subject;
  const claims = Object.entries(target.user ?? {}).map(([k, v]) => `${k}=${String(v)}`);
  return claims.length ? claims.join(", ") : "—";
}

function Picker({ options, onStart }: { options: ViewAsOptions; onStart: (target: ViewAsTarget) => void }) {
  const { t, date } = useI18n();
  const [mode, setMode] = useState<"user" | "claims">(options.users.length ? "user" : "claims");
  const [subject, setSubject] = useState(options.users[0]?.subject ?? "");
  const [values, setValues] = useState<Record<string, string>>({});
  const [channel, setChannel] = useState<"api" | "mcp">("api");

  // A typed value that matches a value seen keeps its type (a number stays a number).
  const claims = (): Record<string, Claim> => {
    const out: Record<string, Claim> = {};
    for (const f of options.fields) {
      const text = (values[f.name] ?? "").trim();
      if (!text) continue;
      out[f.name] = f.values_seen.find((v) => String(v) === text) ?? text;
    }
    return out;
  };
  const ready = mode === "user" ? Boolean(subject) : true;
  const start = () =>
    onStart(mode === "user" ? { subject, channel } : { user: claims(), channel });
  const tab = (m: "user" | "claims", key: Key) => (
    <button
      type="button"
      aria-pressed={mode === m}
      onClick={() => setMode(m)}
      className={`rounded-lg px-3 py-1.5 text-sm font-medium ${
        mode === m
          ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900"
          : "text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50 dark:text-slate-300 dark:ring-slate-700 dark:hover:bg-slate-800"
      }`}
    >
      {t(key)}
    </button>
  );

  return (
    <Card title={t("viewAs.pick")}>
      <div className="mb-4 flex flex-wrap gap-2">
        {tab("user", "viewAs.fromAudit")}
        {tab("claims", "viewAs.enterClaims")}
      </div>
      {mode === "user" ? (
        options.users.length ? (
          <div>
            <label htmlFor="view-as-user" className={label}>
              {t("viewAs.user")}
            </label>
            <select id="view-as-user" value={subject} onChange={(e) => setSubject(e.target.value)} className={field}>
              {options.users.map((u) => (
                <option key={u.subject} value={u.subject}>
                  {u.subject}
                  {Object.keys(u.user_context).length
                    ? ` (${Object.entries(u.user_context)
                        .map(([k, v]) => `${k}=${String(v)}`)
                        .join(", ")})`
                    : ""}
                  {u.last_seen ? ` · ${date(u.last_seen)}` : ""}
                </option>
              ))}
            </select>
            <p className="mt-1 text-xs text-slate-500">{t("viewAs.fromAuditNote")}</p>
          </div>
        ) : (
          <p className="text-sm text-slate-500">
            <Rich text={t("viewAs.noUsers")} />
          </p>
        )
      ) : options.fields.length ? (
        <div className="grid gap-4 md:grid-cols-2">
          {options.fields.map((f) => (
            <div key={f.name}>
              <label htmlFor={`view-as-${f.name}`} className={label}>
                {f.name} <span className="font-normal">({t("viewAs.claim")} `{f.claim}`)</span>
              </label>
              <input
                id={`view-as-${f.name}`}
                value={values[f.name] ?? ""}
                list={f.values_seen.length ? `view-as-${f.name}-seen` : undefined}
                onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}
                placeholder={t("viewAs.noClaim")}
                maxLength={256}
                className={field}
              />
              {f.values_seen.length > 0 && (
                <datalist id={`view-as-${f.name}-seen`}>
                  {f.values_seen.map((v) => (
                    <option key={String(v)} value={String(v)} />
                  ))}
                </datalist>
              )}
              {f.description && <p className="mt-1 text-xs text-slate-500">{f.description}</p>}
            </div>
          ))}
        </div>
      ) : (
        <p className="text-sm text-slate-500">
          <Rich text={t("viewAs.noFields")} />
        </p>
      )}
      <div className="mt-4 flex flex-wrap items-end gap-3">
        <div>
          <label htmlFor="view-as-channel" className={label}>
            {t("viewAs.channel")}
          </label>
          <select
            id="view-as-channel"
            value={channel}
            onChange={(e) => setChannel(e.target.value === "mcp" ? "mcp" : "api")}
            className={`${field} w-auto`}
          >
            <option value="api">{t("viewAs.channel.api")}</option>
            <option value="mcp">{t("viewAs.channel.mcp")}</option>
          </select>
        </div>
        <button type="button" className={`${primary} ml-auto`} disabled={!ready} onClick={start}>
          <Eye className="h-4 w-4" aria-hidden />
          {t("viewAs.start")}
        </button>
      </div>
      <p className="mt-3 text-xs text-slate-500">{t("viewAs.never")}</p>
    </Card>
  );
}

function Viewing({ target, onExit }: { target: ViewAsTarget; onExit: () => void }) {
  const { t } = useI18n();
  const key = JSON.stringify(target);
  const policies = useLoad(() => endpoints.viewAsPolicies(target), `view-as:policies|${key}`);
  const members = useLoad(endpoints.members, "view-as:members");
  return (
    <div className="space-y-6">
      <div
        role="status"
        className="flex flex-wrap items-center gap-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100"
      >
        <UserRoundSearch className="h-5 w-5 shrink-0" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="font-medium">
            {t("viewAs.banner", {
              who: describe(target),
              channel: t(target.channel === "mcp" ? "viewAs.channel.mcp" : "viewAs.channel.api"),
            })}
          </p>
          <p className="mt-0.5 text-xs">{t("viewAs.bannerNote")}</p>
        </div>
        <button
          type="button"
          onClick={onExit}
          className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium ring-1 ring-amber-400 hover:bg-amber-100 dark:ring-amber-700 dark:hover:bg-amber-900"
        >
          <LogOut className="h-4 w-4" aria-hidden />
          {t("viewAs.exit")}
        </button>
      </div>

      <Loader loaded={policies}>
        {(p) => (
          <Card title={t("viewAs.policies")}>
            {p.row_filters.length === 0 ? (
              <p className="text-sm text-slate-500">{t("viewAs.noRowFilters")}</p>
            ) : (
              <ul className="space-y-3 text-sm">
                {p.row_filters.map((f) => (
                  <li key={`${f.model}.${f.name}`}>
                    <p>
                      <span className="font-medium">
                        {f.model}.{f.name}
                      </span>{" "}
                      <Code>{f.filter}</Code>
                    </p>
                    <p className="text-xs text-slate-600 dark:text-slate-400">
                      {t(`viewAs.state.${f.state}` as Key, {
                        theirs: fields(f.user_fields),
                        yours: fields(f.your_fields),
                      })}
                      {f.state === "applies" && !f.same_as_yours ? ` ${t("viewAs.differs")}` : ""}
                    </p>
                  </li>
                ))}
              </ul>
            )}
            {p.personal_data.length > 0 && (
              <>
                <h3 className="mt-5 mb-2 text-xs font-medium text-slate-500">{t("viewAs.personal")}</h3>
                <ul className="space-y-1 text-sm">
                  {p.personal_data.map((d) => (
                    <li key={d.dimension}>
                      <Code>{d.dimension}</Code> ({d.sensitivity}):{" "}
                      {d.denied ? t("viewAs.personal.denied") : t("viewAs.personal.allowed")}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </Card>
        )}
      </Loader>

      <Loader loaded={members}>
        {(m) => <QueryExplorer members={m} run={(request) => endpoints.viewAsQuery(target, request)} />}
      </Loader>
    </div>
  );
}

function fields(values: Record<string, unknown>): string {
  const entries = Object.entries(values);
  return entries.length ? entries.map(([k, v]) => `${k}=${v === null ? "—" : String(v)}`).join(", ") : "—";
}
