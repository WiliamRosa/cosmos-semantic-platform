"use client";

// Create my model (DEC-108, ADR 0018 phase 2, first slice): an admin chooses tables of the
// server's own connection, and the server drafts a model with `cosmos bootstrap` and checks it
// with `cosmos validate`. The draft is downloaded as a versioned file; nothing is written on
// the server, so it is never live until someone publishes it through review.

import { Download, FilePlus } from "lucide-react";
import { useMemo, useState } from "react";
import { Card, Code, Empty, Loader, PageHeader, Rich } from "@/components/ui";
import { ApiError, DEMO, type DraftCatalog, endpoints, type ModelDraft } from "@/lib/api";
import { saveFile } from "@/lib/download";
import { useI18n } from "@/lib/i18n";
import { useLoad, useSession } from "@/lib/session";

const field =
  "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-800";
const label = "mb-1 block text-xs font-medium text-slate-500";
const primary =
  "inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50 dark:bg-white dark:text-slate-900";
const ghost =
  "inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800";

export default function CreatePage() {
  const { t } = useI18n();
  return (
    <>
      <PageHeader title={t("create.title")} lead={t("create.lead")} />
      {DEMO ? (
        <Empty>
          <Rich text={t("create.demo")} />
        </Empty>
      ) : (
        <Wizard />
      )}
    </>
  );
}

function Wizard() {
  const { t } = useI18n();
  // What the catalog shows; the schema field is applied with "Show tables".
  const [source, setSource] = useState<string | undefined>();
  const [schema, setSchema] = useState<string | undefined>();
  const loaded = useLoad(
    () => endpoints.draftCatalog({ data_source: source, schema }),
    `draft-catalog|${source ?? ""}|${schema ?? ""}`,
  );
  if (loaded.error instanceof ApiError && loaded.error.status === 403) {
    return (
      <Empty>
        <Rich text={t("create.forbidden")} />
      </Empty>
    );
  }
  if (loaded.error && !loaded.loading && (source !== undefined || schema !== undefined)) {
    // A schema or source the server refused: say why and go back to the defaults.
    return (
      <Empty>
        <p role="alert">{t("create.loadError", { detail: loaded.error.message })}</p>
        <button
          type="button"
          className={`${ghost} mt-3`}
          onClick={() => {
            setSource(undefined);
            setSchema(undefined);
          }}
        >
          {t("create.reset")}
        </button>
      </Empty>
    );
  }
  return (
    <Loader loaded={loaded}>
      {(catalog) => (
        <Tables
          key={`${catalog.data_source}|${catalog.schema}`}
          catalog={catalog}
          onSource={(name) => {
            setSource(name);
            setSchema(undefined);
          }}
          onSchema={setSchema}
        />
      )}
    </Loader>
  );
}

function Tables({
  catalog,
  onSource,
  onSchema,
}: {
  catalog: DraftCatalog;
  onSource: (name: string) => void;
  onSchema: (name: string) => void;
}) {
  const { t, number } = useI18n();
  const { requireAuth } = useSession();
  const [schemaText, setSchemaText] = useState(catalog.schema);
  const [search, setSearch] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<ModelDraft | null>(null);
  const max = catalog.limits.max_tables;
  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    return q ? catalog.tables.filter((tb) => tb.name.toLowerCase().includes(q)) : catalog.tables;
  }, [catalog.tables, search]);

  const toggle = (name: string) =>
    setChosen((current) =>
      current.includes(name) ? current.filter((n) => n !== name) : current.length < max ? [...current, name] : current,
    );

  const generate = async () => {
    setBusy(true);
    setError(null);
    setDraft(null);
    try {
      setDraft(
        await endpoints.draftModel({ tables: chosen, data_source: catalog.data_source, schema: catalog.schema }),
      );
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) requireAuth();
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <Card title={t("create.step1")}>
        <div className="grid gap-4 sm:grid-cols-3">
          <div>
            <label htmlFor="create-source" className={label}>
              {t("create.source")}
            </label>
            <select
              id="create-source"
              value={catalog.data_source}
              onChange={(e) => onSource(e.target.value)}
              className={field}
            >
              {catalog.data_sources.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name} ({s.type})
                </option>
              ))}
            </select>
          </div>
          <div className="sm:col-span-2">
            <label htmlFor="create-schema" className={label}>
              {t("create.schema")}
            </label>
            <form
              className="flex gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                onSchema(schemaText.trim());
              }}
            >
              <input
                id="create-schema"
                list="create-schemas"
                value={schemaText}
                onChange={(e) => setSchemaText(e.target.value)}
                className={field}
                autoComplete="off"
              />
              <datalist id="create-schemas">
                {catalog.schemas.map((s) => (
                  <option key={s} value={s} />
                ))}
              </datalist>
              <button type="submit" className={ghost} disabled={!schemaText.trim()}>
                {t("create.showTables")}
              </button>
            </form>
          </div>
        </div>
        <p className="mt-3 text-xs text-slate-500">
          <Rich text={t("create.connectionNote")} />
        </p>
      </Card>

      <Card
        title={t("create.step2")}
        action={
          <span className="text-xs text-slate-500">
            {t("create.chosen", { n: chosen.length, max })}
          </span>
        }
      >
        {catalog.tables.length === 0 ? (
          <Empty>
            <Rich text={t("create.noTables", { schema: catalog.schema })} />
          </Empty>
        ) : (
          <>
            <input
              type="search"
              aria-label={t("create.search")}
              placeholder={t("create.search")}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className={`${field} mb-3`}
            />
            <ul className="max-h-80 divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
              {shown.map((tb) => {
                const on = chosen.includes(tb.name);
                return (
                  <li key={tb.name}>
                    <label className="flex cursor-pointer items-center gap-3 px-3 py-2 text-sm hover:bg-slate-50 dark:hover:bg-slate-800/50">
                      <input
                        type="checkbox"
                        checked={on}
                        disabled={!on && chosen.length >= max}
                        onChange={() => toggle(tb.name)}
                      />
                      <span className="min-w-0 flex-1 truncate font-mono">{tb.name}</span>
                      <span className="text-xs text-slate-500">
                        {t("create.columns", { n: number(tb.columns) })}
                        {tb.key ? ` · ${t("create.hasKey")}` : ""}
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
            {catalog.truncated && (
              <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">{t("create.truncated")}</p>
            )}
            <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
              <button type="button" className={ghost} disabled={chosen.length === 0 || busy} onClick={() => setChosen([])}>
                {t("create.clear")}
              </button>
              <button type="button" className={primary} disabled={chosen.length === 0 || busy} onClick={generate}>
                <FilePlus className="h-4 w-4" aria-hidden />
                {busy ? t("create.generating") : t("create.generate")}
              </button>
            </div>
          </>
        )}
        {error && (
          <p role="alert" className="mt-3 text-sm text-rose-700 dark:text-rose-300">
            {error}
          </p>
        )}
      </Card>

      {draft && <Draft draft={draft} />}
    </div>
  );
}

function Draft({ draft }: { draft: ModelDraft }) {
  const { t, number } = useI18n();
  const { validation, report } = draft;
  const errors = validation.issues.filter((i) => i.severity === "error");
  const warnings = validation.issues.filter((i) => i.severity === "warning");
  return (
    <Card
      title={t("create.step3")}
      action={
        <button
          type="button"
          className={primary}
          onClick={() => saveFile(draft.yaml, draft.file_name, "application/yaml")}
        >
          <Download className="h-4 w-4" aria-hidden />
          {t("create.download")}
        </button>
      }
    >
      <div className="space-y-4 text-sm">
        <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200">
          <Rich text={t("create.notLive", { file: draft.file_name })} />
        </p>
        <div
          className={`rounded-lg border p-3 ${
            validation.ok
              ? "border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
              : "border-rose-200 bg-rose-50 text-rose-900 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200"
          }`}
        >
          <p className="font-medium">
            <Rich
              text={
                validation.ok
                  ? t("create.valid", {
                      models: number(validation.models),
                      measures: number(validation.measures),
                    })
                  : t("create.invalid", { n: errors.length })
              }
            />
          </p>
          {(errors.length > 0 || warnings.length > 0) && (
            <ul className="mt-2 list-disc space-y-1 pl-5">
              {[...errors, ...warnings].map((i, n) => (
                <li key={n}>
                  <span className="font-mono text-xs">[{i.severity}]</span> <Code>{i.member}</Code>: {i.message}
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <Facts title={t("create.keys")} empty={t("create.none")}>
            {report.keys.map((k) => (
              <li key={k.table}>
                <Code>{`${k.table}.${k.column}`}</Code> → {k.entity}
              </li>
            ))}
          </Facts>
          <Facts title={t("create.joins")} empty={t("create.none")}>
            {report.relationships.map((r) => (
              <li key={r.from}>
                <Code>{r.from}</Code> → <Code>{r.to}</Code>
                {r.orphans > 0 && (
                  <span className="text-amber-700 dark:text-amber-300">
                    {" "}
                    {t("create.orphans", { n: number(r.orphans) })}
                  </span>
                )}
              </li>
            ))}
          </Facts>
          <Facts title={t("create.personal")} empty={t("create.none")}>
            {report.sensitivity.map((s) => (
              <li key={s.column}>
                <Code>{s.column}</Code>: {s.suggested === "sensitive" ? t("create.sensitive") : t("create.personalData")}
              </li>
            ))}
          </Facts>
          <Facts title={t("create.review")} empty={t("create.none")}>
            {report.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </Facts>
        </div>
        <details>
          <summary className="cursor-pointer text-sm font-medium">{t("create.yaml")}</summary>
          <pre className="mt-2 max-h-[32rem] overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-xs text-slate-100">
            {draft.yaml}
          </pre>
        </details>
        <div>
          <h3 className="mb-1 text-sm font-semibold">{t("create.next")}</h3>
          <p className="text-slate-600 dark:text-slate-400">
            <Rich text={t("create.nextSteps", { file: draft.file_name })} />
          </p>
        </div>
      </div>
    </Card>
  );
}

function Facts({ title, empty, children }: { title: string; empty: string; children: React.ReactNode[] }) {
  return (
    <div>
      <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      {children.length === 0 ? (
        <p className="text-slate-500">{empty}</p>
      ) : (
        <ul className="space-y-1">{children}</ul>
      )}
    </div>
  );
}
