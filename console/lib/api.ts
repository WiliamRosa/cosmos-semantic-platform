// Client for the console endpoints (/v1/console/*). Same origin in production (served by
// `cosmos serve`); NEXT_PUBLIC_COSMOS_API points the dev server at a running API.

import { type AuthConfig, accessToken } from "./auth";
import type { MetricFormat } from "./format";

export type State = "healthy" | "attention" | "failing" | "unchecked";

export type Reason =
  | { code: "rule_tests_fail"; failed: number; total: number }
  | { code: "rule_tests_pass"; total: number }
  | { code: "no_tests" }
  | { code: "never_reconciled" }
  | { code: "reconciliation_failed"; case: string; title: string }
  | { code: "reconciled"; count: number }
  | { code: "depends_on_failing"; member: string };

export type Labels = Record<string, string>;

/** Trust badges per metric and measure (DEC-105): missing data is `unknown`, never `yes`. */
export type TrustBadgeName = "verified" | "reconciled" | "fresh" | "owned" | "changed";
export type TrustStatus = "yes" | "no" | "warn" | "unknown";
export interface TrustReason {
  code: string;
  [param: string]: unknown;
}
export interface TrustBadge {
  badge: TrustBadgeName;
  status: TrustStatus;
  reasons: TrustReason[];
}

export interface RunSummary {
  run_id: string;
  at: string;
  ok: boolean;
  /** One case run through the API or MCP (DEC-45); the overview lists full runs only. */
  partial: boolean;
  data_source: string | null;
  rule_tests: { total: number; passed: number; failed: number };
  reconciliations: { pass: number; fail: number; error: number; skipped: number };
  /** Models checked for freshness, by status (DEC-90); `mode` "fail" means stale fails the run. */
  freshness?: { ok: number; stale: number; error: number; skipped: number; mode: FreshnessMode | null };
  duration_ms: number | null;
}

export type FreshnessMode = "fail" | "warn";
export type FreshnessStatus = "ok" | "stale" | "error" | "skipped" | "not_checked";

/** A model's freshness as `cosmos check` measured it (DEC-90). */
export interface Freshness {
  model: string;
  time_dimension: string;
  max_age: string;
  status: FreshnessStatus;
  as_of?: string | null;
  /** Null when the query found no day, or `withheld` (the model's freshness depends on the user). */
  data_through?: string | null;
  age_days?: number | null;
  /** When the run that measured it ran (overview rows only). */
  at?: string | null;
  run_id?: string | null;
  freshness_mode?: FreshnessMode | null;
  reason?: "row_filters_need_user" | "sensitive" | "model_error";
  /** Admins only: the error type or why it was skipped. */
  detail?: string;
  withheld?: "row_filters";
}

export interface Overview {
  timezone: string;
  model_hash: string;
  counts: Record<
    "models" | "metrics" | "measures" | "rules" | "concepts" | "processes" | "systems" | "teams",
    number
  >;
  governance: {
    metrics_with_owner: number;
    metrics_described: number;
    rules_with_owner: number;
    rules_with_tests: number;
    rule_tests_total: number;
    rule_tests_failed: number;
    metric_health: Record<State, number>;
  };
  latest_check: RunSummary | null;
  checks: RunSummary[];
  /** The latest freshness of each model that declares it (DEC-90). */
  freshness: Freshness[];
  /** The check runs log has a malformed line: no run is shown (DEC-183). */
  runs_log_unreadable?: boolean;
  usage: {
    available: boolean;
    queries_30d: number;
    agent_queries_30d: number;
    errors_30d: number;
    p50_ms: number | null;
    p95_ms: number | null;
    by_day: { day: string; queries: number; agent: number; errors: number }[];
    top_metrics: { metric: string; queries: number }[];
  };
  viewer: { subject: string | null; admin: boolean };
}

/** One step of the Get started checklist; `code` and `params` are worded in lib/i18n.tsx. */
export interface OnboardingStep {
  id: "data_source" | "model" | "identity" | "first_answer" | "agent_connected" | "checks" | "ownership";
  state: "done" | "todo" | "unavailable";
  code: string;
  params: Record<string, string | number | boolean | null>;
}

/** `GET /v1/console/onboarding`: the checklist and the addresses agents connect to. */
export interface Onboarding {
  steps: OnboardingStep[];
  api_url: string;
  /** Null when the server does not mount MCP. */
  mcp_url: string | null;
}

export interface Process {
  name: string;
  description: string | null;
  owner: string | null;
  systems: string[];
  state: State;
  reasons: Reason[];
  metrics: number;
  rules: number;
  failing: number;
}

export interface GraphNode {
  id: string;
  kind: string;
  name: string;
  description?: string;
  owner?: string;
  state?: State;
  reasons?: Reason[];
  queries?: number;
  [key: string]: unknown;
}

export interface GraphData {
  focus: string | null;
  nodes: GraphNode[];
  edges: { source: string; target: string; relation: string }[];
}

/** Ready for agents (DEC-104): computed from the model and the check runs. */
export type ReadinessCheckName = "description" | "owner" | "synonyms" | "personal_data" | "examples";

export interface ReadinessCheck {
  check: ReadinessCheckName;
  ok: boolean;
  /** How to fix the gap, in English (the console translates it by `check`). */
  fix?: string;
  /** Unclassified dimensions, for `personal_data`. */
  dimensions?: string[];
}

export interface MetricReadiness {
  name: string;
  type: string;
  description: string | null;
  owner: string | null;
  score: number;
  ready: boolean;
  checks: ReadinessCheck[];
  verified_questions: string[];
}

export interface VerifiedQuestion {
  id: string;
  question: string;
  request: Record<string, unknown>;
  has_expect: boolean;
  problem: string | null;
  latest: {
    at: string;
    run_id: string;
    outcome: "pass" | "fail" | "error" | "skipped";
    /** Whether the run compared the rows with `expect`; a pass without it is not proof. */
    checked?: boolean;
    /** Never a value of the answer: which columns or how many rows differ. */
    detail?: string;
  } | null;
}

export type ReadinessReason =
  | "metrics_not_ready"
  | "no_verified_questions"
  | "verified_invalid"
  | "verified_failing"
  | "verified_not_run"
  | "verified_unchecked";

export interface Readiness {
  approved: boolean;
  /** The check runs log has a malformed line: no question is shown as verified (DEC-183). */
  runs_log_unreadable?: boolean;
  reasons: { code: ReadinessReason; count?: number }[];
  checks: ReadinessCheckName[];
  metrics: MetricReadiness[];
  verified_questions: VerifiedQuestion[];
}

export interface CatalogItem {
  id: string;
  kind: "metric" | "measure" | "rule" | "concept";
  name: string;
  description: string | null;
  owner?: string | null;
  state?: State;
  reasons?: Reason[];
  concepts?: string[];
  type?: string;
  model?: string;
  queries?: number;
  versions?: number;
  tests?: number;
  label?: Labels;
  synonyms?: Record<string, string[]>;
  maps_to?: string | null;
  /** Metrics and measures only. */
  trust?: TrustBadge[];
  /** Metrics only, when the metric declares one (DEC-162). */
  format?: MetricFormat;
}

/** A metric, measure or business rule on the model map, with its health. */
export interface ModelMapMember {
  name: string;
  description: string | null;
  state: State;
  reasons: Reason[];
  /** Metric type, measure aggregation or rule kind. */
  type?: string;
  agg?: string;
  kind?: string;
}

export interface ModelMapModel {
  name: string;
  /** From the glossary concept that maps to the model or to its key. */
  label: Labels | null;
  description: string | null;
  table: string;
  data_source: string | null;
  owner: string | null;
  dimensions: number;
  measures: ModelMapMember[];
  /** Metrics that read this model's measures, directly or through other metrics. */
  metrics: ModelMapMember[];
  rules: ModelMapMember[];
  personal_data: boolean;
  sensitive_data: boolean;
  row_filters: boolean;
  /** Admins only: the row filter expressions. */
  row_filter_rules?: { name: string; filter: string }[];
  state: State;
}

export interface ModelMapJoin {
  from: string;
  to: string;
  relationship: "many_to_one";
  entity: string;
  keys: { from: string; to: string }[];
}

/** `GET /v1/console/model-map`: models as boxes, joins as lines (metadata only). */
export interface ModelMap {
  models: ModelMapModel[];
  joins: ModelMapJoin[];
  viewer: { admin: boolean };
}

export interface AnswerRow {
  query_id: string;
  at: string;
  subject: string | null;
  channel: string | null;
  metrics: string[];
  dimensions: string[];
  filters: string[];
  as_of: string | null;
  data_source: string | null;
  rules: string[];
  outcome: "ok" | "error";
  error: string | null;
  duration_ms: number | null;
  row_count: number | null;
  /** Set when the answer was produced under View as (DEC-109): not an ordinary answer. */
  view_as?: ViewAsMarker | null;
}

export interface RuleExplained {
  name: string;
  rule_kind?: string;
  description?: string | null;
  owner?: string | null;
  effective_from?: string | null;
  text?: string;
  missing?: boolean;
}

export interface AnswerDetail extends Omit<AnswerRow, "rules"> {
  request: Record<string, unknown>;
  user_context: Record<string, unknown> | null;
  sql: string | null;
  hashes: Record<string, string | null>;
  model_changed: boolean;
  formulas: Record<string, string | null>;
  rules: RuleExplained[];
}

export interface Reconciliation {
  id: string;
  title: string;
  metrics: string[];
  dimensions: string[];
  outcome: "pass" | "fail" | "error" | "skipped";
  status?: "match" | "divergent";
  causes?: { code: string; summary: string }[];
  rows?: Record<string, number>;
  totals?: { cosmos: number; legacy: number; difference: number; difference_pct: number | null };
  detail?: string;
  tolerance?: Tolerance;
  at?: string;
  run_id?: string;
}

export interface Tolerance {
  abs_tolerance: number;
  rel_tolerance: number;
  source: "metric" | "default";
}

/** One row that does not match: the dimension values, both sides and their difference. */
export interface DiffRow {
  key: unknown[];
  cosmos: unknown;
  legacy: unknown;
  difference: number | null;
  side?: "both" | "only_in_cosmos" | "only_in_legacy";
}

/** `GET /v1/console/reconciliations/{case}` (DEC-65): the detail panel of one case. */
export interface ReconciliationDetail {
  case: { id: string; title: string };
  available: boolean;
  /** The check runs log has a malformed line: no latest result is shown (DEC-183). */
  runs_log_unreadable?: boolean;
  latest: (Reconciliation & { partial: boolean }) | null;
  stale: boolean;
  max_age: string | null;
  /** The latest stored report; null when it is not kept or not shown to this viewer. */
  report: {
    run_id: string;
    at: string;
    status: "match" | "divergent";
    rows: Record<string, number>;
    totals: Reconciliation["totals"];
    tolerance: Tolerance;
    causes: { code: string; summary: string; detail?: Record<string, unknown> }[];
    diff: DiffRow[];
    diff_truncated: boolean;
    tolerated: DiffRow[];
  } | null;
  report_withheld:
    | "not_kept"
    | "superseded"
    | "case_changed"
    | "runs_log_unreadable"
    | "runs_log_missing"
    | "personal_data"
    | "row_filters"
    | "policy"
    | null;
  max_rows: number;
  /** Admins: the console offers "Run now". */
  can_run: boolean;
}

export interface Run {
  run_id: string;
  at: string;
  model_hash: string;
  data_source: string | null;
  duration_ms: number;
  rule_tests: {
    total: number;
    passed: number;
    failed: number;
    failures: { rule: string; test: number; version: string | null; detail: string }[];
  };
  reconciliations: Reconciliation[];
  /** DEC-90: each declared model's freshness, and whether stale data fails the run. */
  freshness?: Freshness[];
  freshness_mode?: FreshnessMode;
}

export interface Member {
  detail: Record<string, unknown> & { kind: string; name: string };
  health: {
    state: State;
    reasons: Reason[];
    last_reconciled_at?: string | null;
    last_tests_run_at?: string | null;
  } | null;
  formula?: string;
  trust?: TrustBadge[] | null;
  tests?: { total: number; failed: number; failures: string[] };
  impact?: {
    affected: Record<string, string[]>;
    owners: Record<string, string[]>;
    source_systems: string[];
    consumers: { subject: string; channel: string; queries: number }[];
  } | null;
  reconciliations?: Reconciliation[];
  recent_answers: AnswerRow[];
}

// A pasted API key or token stays in localStorage, as before DEC-99. A token from the sign-in
// through the identity provider is kept apart, in sessionStorage (lib/auth.ts).
const KEY = "cosmos.credential";

export function getCredential(): string {
  try {
    return localStorage.getItem(KEY) ?? "";
  } catch {
    return "";
  }
}

export function setCredential(value: string): void {
  try {
    if (value) localStorage.setItem(KEY, value);
    else localStorage.removeItem(KEY);
  } catch {
    /* storage unavailable: the credential lasts for this page only */
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/** The signed-in user's credential as request headers; the MCP connection test sends the same. */
export async function authHeaders(): Promise<Record<string, string>> {
  // Signed in through the identity provider (DEC-99): its access token, refreshed when needed.
  const token = await accessToken();
  if (token) return { Authorization: `Bearer ${token}` };
  const credential = getCredential();
  if (!credential) return {};
  // A pasted JWT from the identity provider goes as a bearer token; anything else is an API key.
  return credential.split(".").length === 3
    ? { Authorization: `Bearer ${credential}` }
    : { "X-API-Key": credential };
}

const BASE = process.env.NEXT_PUBLIC_COSMOS_API ?? "";

/**
 * The MCP endpoint of the server this console talks to. The connection test sends the user's
 * credential here only, never to an address taken from a response.
 */
export const MCP_ENDPOINT = `${BASE}/mcp/`;

/** The public demo has no server: it reads JSON snapshots made by console/demo/snapshot.py. */
export const DEMO = process.env.NEXT_PUBLIC_COSMOS_DEMO === "1";
export const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH ?? "/console";

/**
 * How to sign in (DEC-99), read before anyone has: the console's public client from
 * `/v1/console/auth-config`, and the issuer from the protected resource metadata (RFC 9728).
 * Sign-in through the provider is offered only when both name the same issuer.
 */
export async function signInOptions(): Promise<
  { issuer: string; clientId: string; scopes: string[] } | null
> {
  if (DEMO) return null;
  const [config, resource] = await Promise.all([
    fetch(`${BASE}/v1/console/auth-config`).then((r) => (r.ok ? (r.json() as Promise<AuthConfig>) : null)),
    fetch(`${BASE}/.well-known/oauth-protected-resource`).then((r) =>
      r.ok ? (r.json() as Promise<{ authorization_servers?: string[] }>) : null,
    ),
  ]);
  const issuer = resource?.authorization_servers?.[0];
  if (!config?.oidc || !config.client_id || !issuer || issuer !== config.issuer) return null;
  return { issuer, clientId: config.client_id, scopes: config.scopes ?? ["openid"] };
}

/** Same rule as `slug` in console/demo/snapshot.py. */
function slug(path: string): string {
  return decodeURIComponent(path).replace(/^\/+|\/+$/g, "").replace(/[^A-Za-z0-9._-]/g, "_");
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  if (DEMO) {
    if (init?.method && init.method !== "GET") throw new ApiError(501, "demo");
    const response = await fetch(`${BASE_PATH}/demo-data/${slug(path)}.json`);
    if (!response.ok) throw new ApiError(404, "not in the demo");
    return response.json() as Promise<T>;
  }
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { ...(await authHeaders()), ...(init?.headers ?? {}) },
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

/** One page of a list the server pages: `total` counts every item, not only this page. */
export interface Page {
  total: number;
  offset: number;
  limit: number;
}

export interface AnswersPage extends Page {
  scope: "everyone" | "yours";
  answers: AnswerRow[];
}

export interface RunsPage extends Page {
  available: boolean;
  /** The check runs log has a malformed line: no run is shown (DEC-183). */
  runs_log_unreadable?: boolean;
  runs: Run[];
}

function query(params: Record<string, string | number | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

/**
 * The demo snapshot holds every answer and run in one file (it has no server to page them), so
 * the demo filters and pages in the browser, with the same response shape as the API.
 */
function pageLocally<T>(items: T[], offset: number, limit: number): { items: T[] } & Page {
  return { items: items.slice(offset, offset + limit), total: items.length, offset, limit };
}

export const endpoints = {
  overview: () => api<Overview>("/v1/console/overview"),
  onboarding: () => api<Onboarding>("/v1/console/onboarding"),
  processes: () => api<Process[]>("/v1/console/processes"),
  graph: (focus?: string) =>
    api<GraphData>(`/v1/console/graph${focus ? `?focus=${encodeURIComponent(focus)}` : ""}`),
  catalog: () => api<{ items: CatalogItem[] }>("/v1/console/catalog"),
  modelMap: () => api<ModelMap>("/v1/console/model-map"),
  readiness: () => api<Readiness>("/v1/console/readiness"),
  member: (id: string) => api<Member>(`/v1/console/members/${encodeURIComponent(id)}`),
  answers: async ({
    metric,
    offset = 0,
    limit = 25,
  }: { metric?: string; offset?: number; limit?: number } = {}): Promise<AnswersPage> => {
    if (DEMO) {
      const all = await api<AnswersPage>("/v1/console/answers");
      const rows = metric ? all.answers.filter((a) => a.metrics.includes(metric)) : all.answers;
      const { items, ...page } = pageLocally(rows, offset, limit);
      return { scope: all.scope, answers: items, ...page };
    }
    return api<AnswersPage>(`/v1/console/answers${query({ metric, offset, limit })}`);
  },
  answer: (id: string) => api<AnswerDetail>(`/v1/console/answers/${encodeURIComponent(id)}`),
  replay: (id: string) =>
    api<{ verdict: string; explanation: string; matches: Record<string, boolean> }>(
      `/v1/replay/${encodeURIComponent(id)}`,
      { method: "POST" },
    ),
  runs: async ({ offset = 0, limit = 10 }: { offset?: number; limit?: number } = {}): Promise<RunsPage> => {
    if (DEMO) {
      const all = await api<RunsPage>("/v1/console/runs");
      const { items, ...page } = pageLocally(all.runs, offset, limit);
      return { available: all.available, runs: items, ...page };
    }
    return api<RunsPage>(`/v1/console/runs${query({ offset, limit })}`);
  },
  reconciliation: (id: string) =>
    api<ReconciliationDetail>(`/v1/console/reconciliations/${encodeURIComponent(id)}`),
  /** The existing `POST /v1/reconcile/{case}`, with its rate limit and audit. */
  reconcile: (id: string) =>
    api<Record<string, unknown>>(`/v1/reconcile/${encodeURIComponent(id)}`, { method: "POST" }),
  usage: () => api<Record<string, unknown> & { available: boolean }>("/v1/console/usage"),
  /** Create my model (DEC-108), admins only: the tables of the server's own connection. */
  draftCatalog: (params: { data_source?: string; schema?: string } = {}) =>
    api<DraftCatalog>(`/v1/console/model-drafts/catalog${query(params)}`),
  /** A draft of the chosen tables, validated; the server writes nothing. */
  draftModel: (request: DraftRequest) =>
    api<ModelDraft>("/v1/console/model-drafts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    }),
  /** View as (DEC-109), admins only: whom the admin can view as. */
  viewAsOptions: () => api<ViewAsOptions>("/v1/console/view-as"),
  /** The row filters and personal-data rules that apply to that user; nothing is queried. */
  viewAsPolicies: (target: ViewAsTarget) =>
    api<ViewAsPolicies>("/v1/console/view-as/policies", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(target),
    }),
  /** An answer as that user would get it, narrowed by the admin's own row filters. */
  viewAsQuery: (target: ViewAsTarget, request: QueryRequest) =>
    api<QueryResult>("/v1/console/view-as/query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ as: target, request }),
    }),
  // The query explorer uses the public API, with the same credential, row filters and audit.
  members: () => api<Members>("/v1/members"),
  dimensionValues: (name: string) =>
    api<DimensionValues>(`/v1/dimensions/${encodeURIComponent(name)}/values`),
  query: (request: QueryRequest) =>
    api<QueryResult>("/v1/query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    }),
  sql: (request: QueryRequest) =>
    api<SqlPreview>("/v1/sql", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    }),
  /** The existing `POST /v1/explain-change` (DEC-63): four audited queries, the caller's row filters. */
  explainChange: (request: ChangeRequest) =>
    api<ChangeResult>("/v1/explain-change", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    }),
};

/** Whom View as shows (DEC-109): a user from the audit log, or claims the admin enters. */
export interface ViewAsTarget {
  subject?: string;
  user?: Record<string, string | number | boolean>;
  channel: "api" | "mcp";
}

export interface ViewAsOptions {
  fields: {
    name: string;
    claim: string;
    required: boolean;
    description: string | null;
    values_seen: (string | number | boolean)[];
  }[];
  users: {
    subject: string;
    channel: string | null;
    user_context: Record<string, string | number | boolean>;
    last_seen: string | null;
  }[];
  channels: ("api" | "mcp")[];
  viewer: { subject: string | null; user_context: Record<string, unknown> };
}

/** `view_as` in the evidence of an answer produced under View as. */
export interface ViewAsMarker {
  viewer: string | null;
  as: { subject: string | null; user_context: Record<string, unknown>; channel: string };
  viewer_row_filters_applied: boolean;
}

export interface ViewAsPolicies extends ViewAsMarker {
  row_filters: {
    model: string;
    name: string;
    filter: string;
    state: "everyone" | "applies" | "denied" | "beyond_your_access";
    user_fields: Record<string, unknown>;
    your_fields: Record<string, unknown>;
    same_as_yours: boolean;
  }[];
  personal_data: { dimension: string; sensitivity: string; denied: boolean }[];
}

/** `GET /v1/members`: what a request can ask for. */
export interface Members {
  metrics: { name: string; type: string; description: string | null; model?: string; format?: MetricFormat }[];
  dimensions: {
    name: string;
    type: "categorical" | "time" | "boolean" | "number" | string;
    description: string | null;
    sensitivity?: string;
    rule?: string;
  }[];
  rules: { name: string; kind: string; models: string[]; filter: string | null; description: string | null }[];
}

export interface DimensionValues {
  values?: { value: unknown; count: number }[];
  [key: string]: unknown;
}

/** A structured filter (DEC-50, Filter in planner.py): the server writes the value as a literal. */
export interface StructuredFilter {
  dimension: string;
  op: "=" | "!=" | "<>" | "<" | "<=" | ">" | ">=" | "in" | "not in" | "is null" | "is not null";
  value?: string | number | boolean | (string | number | boolean)[];
}

/** The body of `POST /v1/query` and `POST /v1/sql` (QueryRequest in planner.py). */
export interface QueryRequest {
  metrics: string[];
  dimensions?: string[];
  filters?: (string | StructuredFilter)[];
  order_by?: string[];
  limit?: number;
}

export interface SqlPreview {
  sql: string;
  dialect: string;
  data_source: string | null;
}

/** The latest check's freshness of the models an answer reads (DEC-178), as `data_freshness`
 * gives it (DEC-129). `data_through` and `age_days` are null and `withheld` is set when the
 * model's row filters need a user attribute (DEC-90). */
export interface CheckFreshness {
  status: TrustStatus;
  today: string;
  checked_at: string | null;
  reason?: string;
  models: {
    model: string;
    time_dimension: string;
    max_age: string;
    status: TrustStatus;
    reason: string;
    checked_at: string | null;
    checked_on: string | null;
    data_through: string | null;
    age_days: number | null;
    withheld?: string;
  }[];
  undeclared: string[];
}

/** The evidence envelope (evidence.py); only the parts the explorer shows are typed. */
export interface Evidence {
  query_id: string;
  generated_at: string;
  engine_version: string;
  model_hash: string;
  as_of: string | null;
  rules_as_of: string | null;
  timezone: string;
  data_source: { name: string | null; dialect: string };
  principal: { subject: string | null; channel: string; user_context: Record<string, unknown> };
  /** The request as the server read it. */
  request?: Record<string, unknown>;
  metrics: {
    name: string;
    type: string;
    description: string | null;
    formula: string | null;
    /** The leaf measures the metric reads, with the model and table of each. */
    measures?: { name: string; model: string; table: string; agg: string; expr?: string | null }[];
    /** How the metric's values are displayed, when it declares a format (DEC-162). */
    format?: MetricFormat;
  }[];
  rules: {
    name: string;
    kind: string;
    used_as: string[];
    owner: string | null;
    effective_from: string | null;
    current_version: boolean;
    versions?: number;
    logic: string;
    tests: { status: string; passed: number; total: number };
  }[];
  policies: {
    row_filters: { model: string; name: string; filter: string; user_fields: Record<string, unknown> }[];
    /** The caller's own row filters on models the answer does not read (DEC-83). */
    row_filters_not_applied?: { model: string; name: string; user_fields: Record<string, unknown> }[];
    sensitive_data_blocked_for_agents: boolean;
  };
  sql: { text: string; hash: string };
  /** Only when a model the answer reads declares `freshness` (DEC-64). */
  freshness?: {
    model: string;
    time_dimension: string;
    max_age: string;
    data_through: string | null;
    age_days: number | null;
    stale: boolean | null;
    error?: string;
  }[];
  /** Only when a model the answer reads declares `freshness` (DEC-178). */
  check_freshness?: CheckFreshness;
  result: { row_count: number; columns: string[]; hash: string };
  caveats: string[];
  /** Only for an answer produced under View as (DEC-109). */
  view_as?: ViewAsMarker;
  [key: string]: unknown;
}

export interface QueryResult {
  /** A metric column carries the metric's display `format` when it declares one (DEC-162). */
  columns: { name: string; kind: "dimension" | "metric"; member: string; format?: MetricFormat }[];
  rows: Record<string, unknown>[];
  row_count: number;
  truncated: boolean;
  evidence: Evidence;
}

/** A range of days, both included, in the model's time zone (Period in service.py). */
export interface Period {
  start: string;
  end: string;
}

/** The body of `POST /v1/explain-change` (ChangeRequest in service.py). */
export interface ChangeRequest {
  metric: string;
  before: Period;
  after: Period;
  dimensions: string[];
  time_dimension?: string;
  filters?: (string | StructuredFilter)[];
  limit?: number;
  /** ISO days; "today" and the rule versions of all four queries (default: today). */
  as_of?: string;
  rules_as_of?: string;
}

/** One value of a dimension's split, as the server ranked it (largest contribution first). */
export interface ChangeValue {
  value: string | number | boolean | null;
  before: number;
  after: number;
  change: number;
  /** The value's change over the total change; null when the total change is zero. */
  share_of_change: number | null;
  present_in: ("before" | "after")[];
}

/** The values past `limit`, summed by the server. */
export interface ChangeOther {
  values: number;
  before: number;
  after: number;
  change: number;
  share_of_change: number | null;
}

export interface ChangeBreakdown {
  dimension: string;
  values: ChangeValue[];
  other: ChangeOther | null;
  value_count: number;
}

export type ChangeQueryRole = "before" | "after" | "before_total" | "after_total";

/** The response of `POST /v1/explain-change`; only the parts the console shows are typed. */
export interface ChangeResult {
  metric: string;
  time_dimension: string;
  before: Period & { value: number | null };
  after: Period & { value: number | null };
  change: number;
  relative_change: number | null;
  limit: number;
  breakdowns: ChangeBreakdown[];
  evidence: {
    query_ids: Record<ChangeQueryRole, string>;
    model_hash: string;
    as_of: string | null;
    data_source: { name: string | null; dialect: string };
    policies: Evidence["policies"];
    checks: {
      contributions_sum_to_total: boolean;
      contributions: {
        total_change: number;
        relative_tolerance: number;
        by_dimension: Record<string, { sum: number; passed: boolean }>;
      };
    };
    caveats: string[];
    [key: string]: unknown;
  };
}

/** `GET /v1/console/model-drafts/catalog` (DEC-108): table names and column counts only. */
export interface DraftCatalog {
  data_sources: { name: string; type: string; default: boolean }[];
  data_source: string;
  schemas: string[];
  schema: string;
  tables: { name: string; columns: number; key: boolean }[];
  truncated: boolean;
  limits: { max_tables: number };
}

/** The body of `POST /v1/console/model-drafts`. */
export interface DraftRequest {
  tables: string[];
  data_source?: string;
  schema?: string;
}

/** One issue of `cosmos validate`. */
export interface ValidationIssue {
  severity: "error" | "warning";
  member: string;
  message: string;
}

/** The response of `POST /v1/console/model-drafts`: the file, its bootstrap report and validation. */
export interface ModelDraft {
  data_source: string;
  schema: string;
  tables: string[];
  file_name: string;
  generated_at: string;
  yaml: string;
  report: {
    tables: { table: string; columns: number; model: string }[];
    keys: { table: string; column: string; entity: string; source: string }[];
    relationships: { from: string; to: string; entity: string; rows: number; non_null: number; orphans: number }[];
    sensitivity: { column: string; suggested: string }[];
    warnings: string[];
    seconds: number;
  };
  validation: {
    ok: boolean;
    models: number | null;
    measures: number | null;
    metrics: number | null;
    issues: ValidationIssue[];
  };
  /** Always false: a draft is never live until it is published through review. */
  written: false;
}
