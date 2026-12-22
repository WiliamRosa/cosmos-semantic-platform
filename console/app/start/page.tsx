"use client";

import { Check, CheckCircle2, Circle, Copy, Download, MinusCircle, PlugZap, XCircle } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ResultView } from "@/components/QueryExplorer";
import { Card, Loader, PageHeader, Progress, Rich } from "@/components/ui";
import { clientConfigs, TOKEN_VARIABLE } from "@/lib/agent-config";
import { DEMO, endpoints, type Onboarding, type OnboardingStep } from "@/lib/api";
import { saveFile } from "@/lib/download";
import { type Key, useI18n } from "@/lib/i18n";
import { type ConnectionTest, testConnection } from "@/lib/mcp";
import { useLoad } from "@/lib/session";
import { GuidedTour } from "./GuidedTour";

// The Get started page: a checklist computed by the server (GET /v1/console/onboarding),
// copy-paste settings and downloadable configuration files for agents, and a test that asks a
// sample question over MCP as the signed-in user (DEC-107), and a five-step guided tour of the
// console (DEC-111). Read-only like every console view (ADR 0012).

const REPO = "https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main";
const CONNECT_DOCS = `${REPO}/docs/connect-agents.md`;

/** Where each step's "how to" points: a docs page, or a console page. */
const LINKS: Record<OnboardingStep["id"], { href: string; key: Key; internal?: boolean }> = {
  data_source: { href: `${REPO}/README.md#data-sources`, key: "start.docs" },
  model: { href: `${REPO}/docs/quickstart.md`, key: "start.docs" },
  identity: { href: `${CONNECT_DOCS}#authentication`, key: "start.docs" },
  first_answer: { href: "/explore/", key: "start.openExplore", internal: true },
  agent_connected: { href: "#connect", key: "start.connectBelow", internal: true },
  checks: { href: `${REPO}/docs/console.md#record-health-over-time`, key: "start.docs" },
  ownership: { href: "/catalog/?kind=metric", key: "start.openCatalog", internal: true },
};

export default function StartPage() {
  const { t } = useI18n();
  const loaded = useLoad(endpoints.onboarding, "onboarding");
  return (
    <>
      <PageHeader title={t("start.title")} lead={t("start.lead")} />
      <Loader loaded={loaded}>{(o) => <StartBody o={o} />}</Loader>
    </>
  );
}

function StartBody({ o }: { o: Onboarding }) {
  const { t } = useI18n();
  const counted = o.steps.filter((s) => s.state !== "unavailable");
  const done = counted.filter((s) => s.state === "done").length;
  const anonymous = o.steps.some((s) => s.id === "identity" && s.code === "anonymous");
  return (
    <div className="space-y-6">
      <GuidedTour steps={o.steps} />
      <Card title={<span id="checklist">{t("start.checklist")}</span>}>
        <Progress
          value={done}
          total={counted.length}
          label={t("start.progress", { done, total: counted.length })}
        />
        <ol aria-labelledby="checklist" className="mt-5 divide-y divide-slate-100 dark:divide-slate-800">
          {o.steps.map((step) => (
            <StepRow key={step.id} step={step} />
          ))}
        </ol>
      </Card>
      <ConnectAgent o={o} anonymous={anonymous} />
    </div>
  );
}

function StepRow({ step }: { step: OnboardingStep }) {
  const { t } = useI18n();
  const params = Object.fromEntries(
    Object.entries(step.params).map(([k, v]) => [k, v === null ? "—" : String(v)]),
  );
  const status = t(`start.code.${step.id}.${step.code}` as Key, params);
  const howKey = `start.how.${step.id}.${step.code}`;
  const how = step.state !== "done" ? t(howKey as Key) : null;
  const link = LINKS[step.id];
  const Icon = step.state === "done" ? CheckCircle2 : step.state === "todo" ? Circle : MinusCircle;
  const color =
    step.state === "done"
      ? "text-emerald-600 dark:text-emerald-400"
      : step.state === "todo"
        ? "text-amber-500"
        : "text-slate-400";
  return (
    <li className="flex gap-3 py-4 first:pt-0 last:pb-0">
      <Icon className={`mt-0.5 h-5 w-5 shrink-0 ${color}`} aria-hidden />
      <div className="min-w-0 flex-1">
        <h3 className="flex flex-wrap items-center gap-2 text-sm font-semibold text-slate-900 dark:text-slate-100">
          {t(`start.step.${step.id}` as Key)}
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            {t(`start.status.${step.state}` as Key)}
          </span>
        </h3>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
          <Rich text={status} />
        </p>
        {how && how !== howKey && (
          <p className="mt-1.5 text-sm text-slate-800 dark:text-slate-200">
            <Rich text={how} />{" "}
            {link.internal ? (
              <Link href={link.href} className="font-medium text-sky-700 hover:underline dark:text-sky-400">
                {t(link.key)} →
              </Link>
            ) : (
              <a
                href={link.href}
                target="_blank"
                rel="noreferrer"
                className="font-medium text-sky-700 hover:underline dark:text-sky-400"
              >
                {t(link.key)} →
              </a>
            )}
          </p>
        )}
      </div>
    </li>
  );
}

type Tab = "claude" | "vscode" | "foundry" | "rest";
const TABS: Tab[] = ["claude", "vscode", "foundry", "rest"];

/** Placeholders only: a real token never appears on this page. */
const TOKEN = "<token>";

function snippets(o: Onboarding, mcp: string) {
  const api = o.api_url;
  const vscode = {
    inputs: [
      {
        type: "promptString",
        id: "cosmos-token",
        description: "Cosmos Semantic token or API key",
        password: true,
      },
    ],
    servers: {
      "cosmos-semantic": {
        type: "http",
        url: mcp,
        headers: { Authorization: "Bearer ${input:cosmos-token}" },
      },
    },
  };
  return {
    claudeCode: `claude mcp add --transport http cosmos-semantic ${mcp} \\\n  --header "Authorization: Bearer ${TOKEN}"`,
    vscode: JSON.stringify(vscode, null, 2),
    foundry: [
      "Server label:  cosmos_semantic",
      `Server URL:    ${mcp}`,
      `Header:        Authorization: Bearer ${TOKEN}`,
    ].join("\n"),
    rest: [
      `curl ${api}/v1/members \\`,
      `  -H "Authorization: Bearer ${TOKEN}"`,
      "",
      `curl -X POST ${api}/v1/query \\`,
      `  -H "Authorization: Bearer ${TOKEN}" \\`,
      `  -H "Content-Type: application/json" \\`,
      `  -d '{"metrics": ["<metric>"], "dimensions": ["<model.dimension>"]}'`,
    ].join("\n"),
  };
}

function ConnectAgent({ o, anonymous }: { o: Onboarding; anonymous: boolean }) {
  const { t } = useI18n();
  const [tab, setTab] = useState<Tab>("claude");
  const refs = useRef<Record<Tab, HTMLButtonElement | null>>({
    claude: null,
    vscode: null,
    foundry: null,
    rest: null,
  });
  const mcp = o.mcp_url ?? `${o.api_url}/mcp/`;
  const s = snippets(o, mcp);
  const onKey = (e: React.KeyboardEvent) => {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = TABS[(TABS.indexOf(tab) + step + TABS.length) % TABS.length];
    setTab(next);
    refs.current[next]?.focus();
  };
  return (
    <section
      id="connect"
      aria-labelledby="connect-title"
      className="scroll-mt-20 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900"
    >
      <h2 id="connect-title" className="text-sm font-semibold text-slate-900 dark:text-slate-100">
        {t("start.connect.title")}
      </h2>
      <p className="mt-1 max-w-3xl text-sm text-slate-600 dark:text-slate-400">
        {t("start.connect.lead")}{" "}
        <a
          href={CONNECT_DOCS}
          target="_blank"
          rel="noreferrer"
          className="font-medium text-sky-700 hover:underline dark:text-sky-400"
        >
          {t("start.docs")} →
        </a>
      </p>
      <ul className="mt-3 space-y-1 text-sm text-slate-700 dark:text-slate-300">
        <li>
          <Rich text={t("start.auth.header")} />
        </li>
        {anonymous && (
          <li>
            <Rich text={t("start.auth.anonymous")} />
          </li>
        )}
        {!o.mcp_url && !DEMO && (
          <li>
            <Rich text={t("start.noMcp")} />
          </li>
        )}
        {DEMO && (
          <li>
            <Rich text={t("start.demo")} />
          </li>
        )}
      </ul>

      <div
        role="tablist"
        aria-label={t("start.connect.clients")}
        className="mt-4 flex flex-wrap gap-1 border-b border-slate-200 dark:border-slate-800"
      >
        {TABS.map((id) => (
          <button
            key={id}
            ref={(el) => {
              refs.current[id] = el;
            }}
            type="button"
            role="tab"
            id={`tab-${id}`}
            aria-selected={tab === id}
            aria-controls={`panel-${id}`}
            tabIndex={tab === id ? 0 : -1}
            onClick={() => setTab(id)}
            onKeyDown={onKey}
            className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium ${
              tab === id
                ? "border-sky-600 text-slate-900 dark:border-sky-400 dark:text-white"
                : "border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
            }`}
          >
            {t(`start.tab.${id}` as Key)}
          </button>
        ))}
      </div>

      <div
        role="tabpanel"
        id={`panel-${tab}`}
        aria-labelledby={`tab-${tab}`}
        tabIndex={0}
        className="space-y-3 pt-4 text-sm text-slate-700 dark:text-slate-300"
      >
        {tab === "claude" && (
          <>
            <p>
              <Rich text={t("start.claude.code")} />
            </p>
            <Snippet name="Claude Code" text={s.claudeCode} />
            <p>
              <Rich text={t("start.claude.desktop")} />
            </p>
            <Snippet name="MCP URL" text={mcp} />
          </>
        )}
        {tab === "vscode" && (
          <>
            <p>
              <Rich text={t("start.vscode.help")} />
            </p>
            <Snippet name=".vscode/mcp.json" text={s.vscode} />
          </>
        )}
        {tab === "foundry" && (
          <>
            <p>
              <Rich text={t("start.foundry.help")} />
            </p>
            <Snippet name="Azure AI Foundry" text={s.foundry} />
          </>
        )}
        {tab === "rest" && (
          <>
            <p>
              <Rich text={t("start.rest.help")} />
            </p>
            <Snippet name="curl" text={s.rest} />
          </>
        )}
      </div>

      <ConfigFiles mcp={mcp} />
      {o.mcp_url && !DEMO && <TestConnection />}
    </section>
  );
}

/** Configuration files built in the browser from the MCP address; never with a credential. */
function ConfigFiles({ mcp }: { mcp: string }) {
  const { t } = useI18n();
  const files = clientConfigs(mcp);
  const button =
    "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50 dark:text-slate-300 dark:ring-slate-700 dark:hover:bg-slate-800";
  return (
    <div className="mt-6 border-t border-slate-200 pt-4 dark:border-slate-800">
      <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{t("start.files.title")}</h3>
      <p className="mt-1 max-w-3xl text-sm text-slate-600 dark:text-slate-400">
        <Rich text={t("start.files.lead", { variable: TOKEN_VARIABLE })} />
      </p>
      <ul className="mt-3 flex flex-wrap gap-2">
        {files.map((f) => (
          <li key={f.client}>
            <button
              type="button"
              className={button}
              onClick={() => saveFile(f.content, f.file, "application/json")}
              title={t("start.files.saveAs", { path: f.path })}
            >
              <Download className="h-3.5 w-3.5" aria-hidden />
              {t(`start.files.${f.client}` as Key)}
              <code className="font-mono text-[11px] text-slate-500">{f.path}</code>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Asks a sample question over MCP as the signed-in user and shows the answer with its evidence. */
function TestConnection() {
  const { t } = useI18n();
  const [running, setRunning] = useState(false);
  const [outcome, setOutcome] = useState<ConnectionTest | null>(null);
  const run = async () => {
    setRunning(true);
    setOutcome(null);
    try {
      setOutcome(await testConnection());
    } finally {
      setRunning(false);
    }
  };
  const question = outcome?.sample
    ? (outcome.sample.question ?? t("start.test.metricQuestion", { metric: outcome.sample.metric }))
    : null;
  return (
    <div className="mt-6 border-t border-slate-200 pt-4 dark:border-slate-800">
      <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{t("start.test.title")}</h3>
      <p className="mt-1 max-w-3xl text-sm text-slate-600 dark:text-slate-400">
        <Rich text={t("start.test.lead")} />
      </p>
      <button
        type="button"
        onClick={run}
        disabled={running}
        className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-60"
      >
        <PlugZap className="h-4 w-4" aria-hidden />
        {running ? t("start.test.running") : t("start.test.button")}
      </button>
      <div aria-live="polite" className="mt-4 space-y-4">
        {outcome && question && (
          <p className="text-sm text-slate-700 dark:text-slate-300">
            {t("start.test.asked")} <q className="font-medium">{question}</q>
            {outcome.sample?.id && <span className="text-xs text-slate-500"> · {t("start.test.verified")}</span>}
          </p>
        )}
        {outcome?.ok === true && (
          <>
            <p className="flex items-center gap-1.5 text-sm font-medium text-emerald-700 dark:text-emerald-400">
              <CheckCircle2 className="h-4 w-4" aria-hidden />
              {t("start.test.ok", { ms: outcome.ms })}
            </p>
            <ResultView result={outcome.result} limit={200} />
          </>
        )}
        {outcome?.ok === false && (
          <div className="text-sm">
            <p className="flex items-center gap-1.5 font-medium text-rose-700 dark:text-rose-400">
              <XCircle className="h-4 w-4" aria-hidden />
              {outcome.status
                ? t("start.test.failedStatus", { status: outcome.status })
                : t("start.test.failed")}
            </p>
            <p className="mt-1 break-words text-slate-700 dark:text-slate-300">{outcome.error}</p>
            <p className="mt-1 text-slate-600 dark:text-slate-400">
              <Rich
                text={t(
                  outcome.status === 401 ||
                    outcome.status === 403 ||
                    /^(AuthError|ForbiddenError)\b/.test(outcome.error)
                    ? "start.test.hintAuth"
                    : outcome.stage === "network"
                      ? "start.test.hintNetwork"
                      : "start.test.hintOther",
                )}
              />
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

function Snippet({ name, text }: { name: string; text: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const id = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(id);
  }, [copied]);
  const copy = () => {
    navigator.clipboard
      ?.writeText(text)
      .then(() => setCopied(true))
      .catch(() => {
        /* clipboard unavailable: the text can still be selected */
      });
  };
  return (
    <div className="relative">
      <pre className="overflow-x-auto rounded-lg bg-slate-950 p-3 pr-24 font-mono text-xs leading-relaxed text-slate-100">
        <code>{text}</code>
      </pre>
      <button
        type="button"
        onClick={copy}
        aria-label={t("start.copyLabel", { name })}
        className="absolute right-2 top-2 inline-flex items-center gap-1 rounded-md bg-white/10 px-2 py-1 text-xs font-medium text-slate-100 hover:bg-white/20"
      >
        {copied ? <Check className="h-3.5 w-3.5" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}
        {copied ? t("start.copied") : t("start.copy")}
      </button>
      <span aria-live="polite" className="sr-only">
        {copied ? t("start.copied") : ""}
      </span>
    </div>
  );
}
