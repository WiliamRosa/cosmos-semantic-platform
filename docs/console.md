# Console

A read-only web console for the people who decide whether to trust the numbers ([ADR 0012](decisions/0012-read-only-console.md)). It shows:
- the model's health and how it is governed;
- the business processes as graphs;
- the catalog in business words;
- every audited answer;
- a query explorer to ask a governed metric and see its evidence.

Since [ADR 0018](decisions/0018-guided-onboarding.md), admins can also [draft a model](#create-my-model) from the connected database; the draft is downloaded and published through review, never written by the console.

It is available in English and in Brazilian Portuguese.

## Run it

`cosmos serve` serves the console at `/console`, next to the REST API and the MCP server:

```bash
export COSMOS_AUDIT_LOG=audit.jsonl        # answers, usage and cost
export COSMOS_RUNS_LOG=runs.jsonl          # check runs (health over time)
export COSMOS_CHECK_CASES=reconciliations.yml   # cases agents may run (`reconcile`): the
                                                # same file as `cosmos check --cases`
export COSMOS_CONSOLE_ADMINS=lead@example.com   # who sees everyone's answers and usage
cosmos serve -m semantic -c connections.yml
# open http://127.0.0.1:8080/console/
```

Sign in with an API key (`COSMOS_DEV_API_KEYS`) or a token from your identity provider. The credential stays in the browser. With `--allow-anonymous` (local development only) no sign-in is asked and everything is visible.

## Sign in with your organization

When the server validates tokens from an identity provider (`COSMOS_OIDC_ISSUER`) and `COSMOS_OIDC_CONSOLE_CLIENT_ID` is set, the sign-in dialog offers **Sign in with your organization** (DEC-99). The console sends the browser to the provider with the OAuth 2.0 authorization code flow and PKCE (S256), as a public client: there is no client secret, in the browser or on the server.

```bash
export COSMOS_OIDC_ISSUER=https://login.microsoftonline.com/<tenant>/v2.0
export COSMOS_OIDC_AUDIENCE=api://cosmos-semantic
export COSMOS_OIDC_CONSOLE_CLIENT_ID=<application (client) ID of the console registration>
# Optional; the default is "openid profile offline_access". Ask for a scope of the API, so the
# access token is issued for COSMOS_OIDC_AUDIENCE (Entra ID otherwise issues one for Graph).
export COSMOS_OIDC_CONSOLE_SCOPES="openid profile offline_access api://cosmos-semantic/Console.Read"
```

`COSMOS_OIDC_AUDIENCE` is required with console sign-in: `cosmos serve` refuses to start when `COSMOS_OIDC_CONSOLE_CLIENT_ID` is set without it (DEC-112). Without an audience the server would accept any token the issuer signs, including one issued for another application of the same tenant, and the sign-in button puts such a token one click away. With OIDC but without console sign-in, an issuer without an audience is still allowed, and `cosmos check` and the server's startup log warn about it. An empty `COSMOS_OIDC_AUDIENCE` counts as unset. A value of only spaces is not trimmed: it counts as set, so `cosmos serve` starts, but no token carries that audience, and every token is refused (sign-in fails closed).

Register the console at the provider as a single-page application (public client, PKCE) with this redirect URI: the console's root on the address people open, with the trailing slash, such as `https://cosmos.example.com/console/` (and `http://localhost:3000/console/` for `npm run dev`). After the callback the console returns to the page you were on.

How it works:

- The console reads `GET /v1/console/auth-config`, which needs no credential and returns public values only: `{"oidc": true, "issuer", "client_id", "scopes"}`, or `{"oidc": false}` when the server does not use OIDC (`client_id` and `scopes` are absent while `COSMOS_OIDC_CONSOLE_CLIENT_ID` is unset). It offers the button only when this issuer is the one `/.well-known/oauth-protected-resource` publishes.
- It reads the issuer's `/.well-known/openid-configuration`, refuses a document that names another issuer, and needs HTTPS endpoints (HTTP only on `localhost`).
- The PKCE verifier and `state` are random (`crypto.getRandomValues`), the challenge is SHA-256 (`crypto.subtle`). The callback is refused when `state` does not match, when no sign-in was started in this tab, or after 10 minutes; each pending request is used once. `code` and `state` are removed from the address bar at once.
- The access token, its expiry and the refresh token, when the provider returns one, are kept in `sessionStorage`, never `localStorage`: they last for the tab. Requests send the access token as `Authorization: Bearer`, and the server validates it as for any API client.
- Shortly before the token expires, the console uses the refresh token at the token endpoint. Without one, or when the provider refuses it, the token is dropped and the sign-in dialog opens again.
- "Sign out" forgets the token in this tab.

Not in this first slice: silent renewal through a hidden iframe (`prompt=none`) and signing out at the provider (RP-initiated logout). Pasting an API key or a token stays available below the button, and development API keys are unchanged; a pasted credential is still kept in `localStorage`, as before.

## Record health over time

The console shows what `cosmos check` recorded. Schedule it in CI or cron:

```bash
cosmos check -m semantic -c connections.yml --cases reconciliations.yml --log runs.jsonl
```

Each run does two things and appends one line to the log:
- it runs every business rule's tests;
- it compares each reconciliation case (a legacy report's SQL) with the governed metric.

It exits with 1 when a test fails or a report diverges.

With a DuckDB file as the data source, run `cosmos check` while `cosmos serve` is stopped. DuckDB lets only one process open a file, and both commands open it. Server databases (Postgres, SQL Server, Databricks, Snowflake and the others) have no such limit. A case without an `expect` passes only when the numbers match. See [examples/ecommerce/reconciliations.yml](../examples/ecommerce/reconciliations.yml).

## Get started

The first page in the menu, **Get started**, is a checklist for a new deployment, such as one
from the Azure Marketplace. Each step's state comes from the running server
(`GET /v1/console/onboarding`), and each step still to do says what to run or where to read:

| Step | Done when |
| --- | --- |
| Connect a data source | The default source in `connections.yml` has answered a query or a check run, or is an existing DuckDB file. The bundled demo files (`ecommerce.duckdb`, `tpch.duckdb`) stay to do, with a pointer to `cosmos bootstrap` |
| Load a semantic model | The model has at least one metric (with the number of models, metrics and rules) |
| Set up sign-in | The server validates tokens from an identity provider (`COSMOS_OIDC_ISSUER`); development API keys and `--allow-anonymous` stay to do |
| Get a first audited answer | The audit log has a successful answer (not available without `COSMOS_AUDIT_LOG`) |
| Connect an AI agent | The audit log has a successful answer over MCP |
| Record a check run | `COSMOS_RUNS_LOG` has a `cosmos check` run (not available without it) |
| Give every metric an owner and a description | Every metric has both |

The page never queries a data source: a probe could start a paid warehouse or lock a DuckDB
file that `cosmos check` needs. It shows counts and yes or no only, never who asked what, and
nothing about credentials except the identity mode and the issuer URL, which
`/.well-known/oauth-protected-resource` already publishes. Any signed-in user can open it.

Above the checklist, a **Guided tour** (DEC-111) walks a new user through the console in five
steps, each with a link to the page where it happens:

| Step | Ticked when |
| --- | --- |
| Pick a metric in the Catalog | This browser opened a metric's page in the Catalog |
| Ask a question in the Query explorer | The audit log has a successful answer; without `COSMOS_AUDIT_LOG`, this browser showed an answer |
| Open "Why this number?" | This browser showed the chain under an answer |
| Connect an AI agent | The audit log has a successful answer over MCP |
| Review the Checks page | This browser opened Checks, or `COSMOS_RUNS_LOG` has a `cosmos check` run |

Each ticked step says whether the server's state or this browser ticked it. The tour reads the
same `GET /v1/console/onboarding` as the checklist; there is no new endpoint. What this browser
has seen, and whether the tour is hidden (**Hide the tour**, then **Show the guided tour**),
stays in its `localStorage` under `cosmos.tour`: step names and a yes or no, never a query, a
value or a credential. Without storage the tour still shows and only forgets. While the data
source is missing or is a demo file, the tour points at the two bundled demos:
`cosmos init --demo ecommerce` or `cosmos init --demo tpch` (see the
[quickstart](quickstart.md#start-on-tpc-h-instead)).

Below the checklist, **Connect an agent** has copy-paste settings for Claude, VS Code with
GitHub Copilot, Azure AI Foundry and REST, with this server's MCP and API addresses filled in
and `<token>` where the credential goes. See [Connect agents](connect-agents.md).

It also offers configuration files to download (DEC-107), built in the browser from the MCP
address: `.mcp.json` for Claude Code, `.vscode/mcp.json` for VS Code and `.cursor/mcp.json` for
Cursor. None holds a credential: Claude Code and Cursor read the token from the
`COSMOS_API_KEY` environment variable (`${COSMOS_API_KEY}`, `${env:COSMOS_API_KEY}`), and VS
Code asks for it once.

**Test the connection** asks a sample question over MCP, the way an agent does, and shows the
answer with its evidence. The question is the model's first verified question (DEC-104), or
else its first metric on its own. There is no console endpoint for it: the browser opens an MCP
session on `/mcp/` with the signed-in user's own credential and calls the read-only tools
`verified_questions`, `list_members` and `query`, so the answer gets that user's row filters and
the agent policies (personal data stays out), and it is audited on the `mcp` channel (which
also completes the checklist's "Connect an AI agent" step). Without a valid credential the
endpoint answers 401, as it does for any agent. The test is not offered in the live demo or
when the server does not serve MCP. With the console's dev server on another origin, list it in
`COSMOS_CORS_ORIGINS`; the server then also allows and exposes the MCP session headers.

## What each view answers

| View | Question |
| --- | --- |
| Get started | What is set up, and what is the next step? A five-step guided tour, a checklist from the server's state, and the settings to connect an agent |
| Overview | Can we trust the numbers? Ownership, tests, metric health, the last check, 30 days of answers by agents and people |
| Processes | What does this process depend on, and who owns each part? A graph from source systems to metrics and rules, colored by health |
| Model map | What is in the model, and how does it fit together? Each data model as a box, each join as a line marked many → one, and the metrics, measures and rules of a model in a side panel |
| Ready for agents | Is the model ready for AI agents? Each metric's score (description, owner, synonyms, personal-data classification by a heuristic on names, example questions) with how to fix each gap, the verified questions with their latest check, and whether the model is approved for agents: every verified question passed its latest run on the current model (DEC-104) |
| Catalog | What does this metric or rule mean, and can I trust it? Definition, formula, versions, reconciliations, trust badges, what depends on it, recent answers |
| Answers | Where did this number come from? Formula, rules, user context, SQL and fingerprints, with a button to reproduce it |
| Query explorer | What does this metric say by these dimensions, and why? A result table, the generated SQL and the evidence envelope, drawn as a chain by "Why this number?". "Why did this change?" splits the change between two periods by dimension values |
| Checks | What did each check run find? Rule tests and reconciliations with the likely cause of each divergence; "Details" on a case opens the rows that do not match, the causes and the tolerance, and admins can run it again. "Data freshness" lists each model that declares `freshness` with the latest day `cosmos check` found and whether it is stale (DEC-90) |
| Usage and cost | Who asks what, and at what estimated cost? Admins only |
| Create my model | What would a model of these tables look like? A draft from the database catalog, checked by `cosmos validate`, to download and publish through review. Admins only |
| View as | What does this user or agent see? The row filters and personal-data rules that apply to them, and answers as they would get them, never more than you may see yourself. Admins only |

## Find your way

| To | Do this |
| --- | --- |
| Jump to any metric, measure, rule, concept, process or page | Press `Ctrl+K` (`⌘K` on a Mac) and type part of its name |
| Search the list on the page | Press `/` |
| Switch between light, dark and the system's theme | The theme button at the top right; the choice is remembered in the browser |
| Get more room | Collapse the sidebar at its bottom; on a phone the menu opens as a drawer |

Long lists are paged and can be sorted by any column. The catalog keeps its search, filters, sort and page in the address, so a link reproduces the same view and "Back" from a metric returns to it. Answers and check runs are paged by the server: `GET /v1/console/answers` and `GET /v1/console/runs` take `limit` (at most 500) and `offset`, and return `total`, so every answer in the audit log is reachable, not only the latest ones.

## Trust badges

Each metric and measure in the catalog carries five badges (DEC-105). Hover a badge to read why; the member page lists every reason. They are computed by the server from what it already holds, without querying a data source, and they are read-only: `GET /v1/console/catalog` returns them as `trust` on each metric and measure row, and `GET /v1/console/members/{id}` as `trust`, with the same credentials as the other console views and no data value.

| Badge | Yes when | Otherwise |
| --- | --- | --- |
| Verified | A reconciliation case with hand-written SQL covers the member: one declared in `COSMOS_CHECK_CASES` when that file is set and readable, otherwise one recorded in the check runs log (`COSMOS_RUNS_LOG`), for example by `cosmos check --cases` | No when cases exist but none covers it; unknown when no case is declared or recorded, or the cases file cannot be read |
| Reconciled | The latest result of every case that covers it matched | No when one failed or errored; needs attention when a covering case was skipped in its latest run or is declared but has no result yet, when the oldest match is older than `health.max_age`, or when the run recorded another model hash than the server's (the model changed since); unknown when no covering case was ever compared |
| Fresh | Every model it reads that declares `freshness` (DEC-64) had data within its `max_age` of today, as the latest `cosmos check` with a data source measured it (DEC-116) | No when a model was stale at that check; needs attention when the check could not measure it, or measured it under another model hash; unknown when no model declares freshness, when no check has measured a model, when the latest check of a model is older than its `max_age` (an *old record*), when its data was fresh at the check but is older than `max_age` today, or when the runs log cannot be read (`runs_log_unreadable`, DEC-175). The worst model decides; models without `freshness` are listed and do not count |
| Owned | The member has an owner (a measure inherits its model's) | Needs attention when the owner is not a declared team; no when none is declared |
| Changed recently | A business rule it reads has a version that took effect in the last 30 days, or takes effect later | Unknown: the server does not track edits to a member's own YAML (use `cosmos diff`, DEC-80, to compare two versions), so it never claims "unchanged" |

The Fresh badge reads the `freshness` entries that `cosmos check` records in the runs log ([Checking a model in CI](ci.md#stale-data)), so the catalog still runs no data query. Days are judged in the project's time zone, as an answer's `as_of`. A record is old when its check date (`as_of`) is more than the model's `max_age` before today; an old record says nothing, whatever it said. A record that is not old counts as follows: `data_through` within `max_age` of today is a yes (the check saw data through that day; only a deletion since could undo it), stale at the check is a no, and fresh at the check but older than `max_age` today is unknown (new data may have arrived since; run the check again). The check measures as an operator with no user context, under the model's own row filters only (DEC-91), so a model whose row filters need a user attribute is never measured and its badge stays unknown, with a reason that says so. A model is measured only on the data source answers read it from (its `data_source`, or the default connection). Every answer still checks freshness for its own caller, in its evidence. When the runs log cannot be opened, or a line of it is not valid JSON or not a check record of the right shape (DEC-175), the catalog still opens: Fresh and Reconciled (and Verified, when no cases file is set) are unknown with the reason `runs_log_unreadable`, and members' health is unchecked with the same reason; the file's path and contents are never shown. The other views that read the runs log open too (DEC-183): the Overview, the Health page's run history, a reconciliation case's detail panel, Ready for agents and a member's page answer with `runs_log_unreadable: true` and show no run, no latest result, no reconciliation rows (DEC-190) and no verified question, and the Get started checklist shows the checks step to do with the code `runs_log_unreadable`. The valid runs before the bad line are not shown either. The Overview's Last check card and the Health page say that the log cannot be read instead of that no check has run (DEC-191).

Status is `yes`, `no`, `warn` or `unknown`; reasons are codes with parameters, like health reasons, so the console words them in English or Portuguese. Missing data is always `unknown`, never `yes`. Row filters and policies are unchanged: the reasons carry case ids and titles, model names, owners, rule dates and, for Fresh, the latest day with data of a model, its age and the check date, which any authenticated user already sees in the catalog and check runs.

## Model map

The model map draws the semantic model the way a person new to it needs to see it first: each data model (`semantic_models` in the YAML) is a box and each join is a line from the "many" side to the "one" side, labelled with its cardinality (many orders belong to one customer). A box shows how many metrics, measures, dimensions and business rules the model holds, and icons mark personal or sensitive data and row filters. Its color is the worst health of what it feeds. Click a box to list, with their health, the metrics it feeds (those that read its measures, directly or through other metrics, so a metric that reads two models appears under both), its measures and the business rules bound to it. Each one links to its catalog page. A table under the drawing lists the same content, for screen readers and small screens.

The page reads `GET /v1/console/model-map`, which needs the same credentials as the other console views. It returns metadata only, never a data value: per model the table, data source, owner, label from the glossary, dimension count, measures, metrics, rules and their health, `personal_data`, `sensitive_data` and `row_filters` as booleans. The row filter expressions (`row_filter_rules`) are shown to admins only. Joins carry `from`, `to`, `relationship` (`many_to_one`: the compiler infers a join from a foreign entity to a primary or unique key), the entity and the join keys.

## Create my model

**Create my model** (`/console/create/`, DEC-108) drafts a semantic model from tables of the database the server is already connected to. It is the first slice of [ADR 0018](decisions/0018-guided-onboarding.md) phase 2: the console drafts, and the model stays as code.

1. **Data source.** The data sources of `connections.yml` (name and type only) and a schema, by default the one the live model reads. Nothing is typed about the connection: no URI, path, user or password, and the server never sends one back.
2. **Choose tables.** The tables of that schema, with their number of columns and whether they declare a primary key. No column names, types or values. At most 30 tables per draft; a schema with more than 1,000 tables is cut, and the page says so.
3. **Review the draft.** The server runs `cosmos bootstrap` on the chosen tables and `cosmos validate` on the result, and the page shows the validation, the keys, the joins (with rows that have no match), the columns whose names suggest personal or sensitive data, and what to review. **Download draft** saves the file as `cosmos-draft-<source>-<schema>-<UTC time>.yml`.

The draft is never live. The server writes it nowhere (not the model directory, not a file, not memory); it exists only in the response and in the file you download. To publish it, review every inference, add names, descriptions and owners, copy it into the model directory on a branch, run `cosmos validate` and `cosmos test`, and open a pull request.

| Endpoint | What it does |
| --- | --- |
| `GET /v1/console/model-drafts/catalog?data_source=&schema=` | The configured data sources (name, type, default), the schemas to offer, and the tables of one schema with their column counts |
| `POST /v1/console/model-drafts` | Body `{"tables": [...], "data_source", "schema"}`. Returns `yaml`, `file_name`, the bootstrap `report` (keys, relationships, suggested sensitivity, warnings), `validation` in the shape of `cosmos validate --json`, and `written: false` |

Both are for console admins only (`COSMOS_CONSOLE_ADMINS`; everyone with `--allow-anonymous`), and refuse everyone else with 403. They use the server's own connection, one draft at a time (429 while one runs). Bootstrap reads the catalog and runs aggregate checks only (row counts, distinct counts, rows without a match), so no value of any column reaches the browser. The data source's errors are redacted as for any query. The server logs who made a draft, of which source, schema and how many tables.

Later slices: publish as a pull request or a versioned draft in Azure storage, the draft on the model map, a form for names, descriptions and owners, and "Import from Power BI / dbt / Databricks".

## View as

**View as** (`/console/view-as/`, DEC-109, first slice) lets a console admin check what another user, or an AI agent with that user's claims, would see. Pick either a user who already has answers in the audit log, with the claims recorded for them (which admins already see under Answers), or claims you enter for the fields declared in `user_context`, and a channel: a person through the API, or an AI agent through MCP. A banner stays on the page while you view as someone, with **Exit View as**; leaving the page also ends it, and nothing is remembered.

The page shows what applies to that user: each row filter with their values and yours (applies, applies to everyone, denied because they lack a claim, or refused because you lack one), and the personal and sensitive dimensions, which are denied when the channel is MCP. The query explorer below it runs requests as that user (without the SQL preview).

View as only narrows. An answer runs with the other user's claims and channel, so their row filters and the personal-data rules for agents apply, **and** with your own claims: the server adds a copy of every row filter that reads a `$user` field, filled with your values, so the rows read are those both of you may see. When their values differ from yours the answer can be empty; when you lack a claim a filter needs, View as refuses the answer as your own queries would. Admin rights never carry over: the request runs as an ordinary user, never as the `--allow-anonymous` user.

**How the copy is derived.** At the first View as answer the server builds, once per process, a copy of the served model in which every row filter that reads a `$user` field gets a twin named `<name>__viewer` whose text reads `$user.viewer__<field>` instead, and every `user_context` field gets a twin `viewer__<field>`. Nothing else changes: metrics, rules, joins and the other row filters are the served model's. The copy answers through the server's own connections and audit log. A model that already declares a `viewer__` field or a `__viewer` row filter cannot be copied safely, so View as refuses every answer there. The evidence's `model_hash` is the served model's, because that is the model whose definitions the answer used (metrics, rules, "Why this number?" and the model-changed check compare against it); `view_as.shadow_model_hash` is the hash of the derived copy, which the SQL was generated from.

Every View as answer is marked. Its evidence has `view_as` (`viewer`, the subject who viewed; `as`, the subject or entered claims and the channel; `viewer_row_filters_applied`; `shadow_model_hash`) and a caveat saying it is not an answer that user received; with `COSMOS_EVIDENCE_SIGNING_KEY` both are inside the signature. `principal.subject` is yours, so the answer is listed under your answers, never theirs, and `policies.row_filters` lists their filters and your copies (`<name>__viewer`, reading `viewer__<field>`). The audit record carries the same `view_as`, and `POST /v1/replay/{query_id}` refuses it. The Answers view marks it ("View as …", in the list and on the answer), `GET /v1/console/answers` returns it as `view_as`, and usage counts it under the channel `view_as`, apart from the admin's own use. Looking at a user's policies is recorded too, as an audit event `view_as`.

| Endpoint | What it does |
| --- | --- |
| `GET /v1/console/view-as` | The declared `user_context` fields (with the values seen in the audit log), the users in the audit log with their latest claims, and your own claims |
| `POST /v1/console/view-as/policies` | Body `{"subject"}` or `{"user": {...}}`, with `"channel": "api"` or `"mcp"`. The row filters and personal-data rules for that user; nothing is queried |
| `POST /v1/console/view-as/query` | Body `{"as": <the same target>, "request": <a /v1/query request>}`. The answer, as `POST /v1/query` returns it, with `view_as` in its evidence |

All three are for console admins only (`COSMOS_CONSOLE_ADMINS`; everyone with `--allow-anonymous`), and refuse everyone else with 403. A target is refused when it names both a subject and claims, or neither (400); a subject that has no answer in the audit log (404); a field not declared in `user_context`, or a value that is not text (at most 256 characters), a number or a boolean (400 or 422).

Later slices: "View as" across the other views (dimension values, "Why did this change?", the catalog's readiness), choosing from roles a model declares, and showing the View as mark on audited answers in the Answers view.

## Open a reconciliation case

On the Checks page, "Details" on a reconciliation case opens a panel (DEC-65) with its latest result, whether that result is older than `health.max_age`, the likely causes, the tolerance that applied and the totals of both sides. The rows that do not match (at most 200) come from the latest report the server kept for the case, which is the report of its latest run through `POST /v1/reconcile/{case}` or the MCP tool `reconcile` since the server started. A run of `cosmos check` keeps no rows, so after one the panel shows the causes and tolerance only. The panel reads `GET /v1/console/reconciliations/{case}`, which needs the same credentials as the other console views, runs nothing and records nothing. It shows a report's rows only to a viewer who could run the case themselves: the case is unchanged since that run, its governed side compiles under the viewer's policies without row filters, and its SQL reads no table a row filter guards. Rows keyed by personal or sensitive dimensions are shown to admins only. When a report is not shown, `report` is empty and `report_withheld` says why (`not_kept`, `superseded`, `case_changed`, `runs_log_unreadable`, `runs_log_missing`, `personal_data`, `row_filters` or `policy`). When the runs log cannot be read, a kept report is withheld too (`runs_log_unreadable`, DEC-190): without the log the server cannot tell whether a newer run superseded it, and the console never shows rows that may be out of date. The same holds when `COSMOS_RUNS_LOG` is set but the file is missing, deleted or rotated since the run that kept the report (`runs_log_missing`, DEC-198); `runs_log_unreadable` stays `false`, since a missing log is not an unreadable one (as on the Overview), and running the case again writes a new log and shows its rows. Before the first run, with no log and no kept report, the answer is `not_kept`; without `COSMOS_RUNS_LOG` each run replaces the kept report, which is shown as usual. Admins (`COSMOS_CONSOLE_ADMINS`) see "Run now", which calls `POST /v1/reconcile/{case}` as them, with its rate limit (`COSMOS_RECONCILE_MIN_INTERVAL`) and audit.

Health always uses the same four states:

| State | Meaning |
| --- | --- |
| Failing | A rule test fails, or a reconciliation of the metric diverges |
| Needs attention | It depends on something failing |
| Healthy | Its tests pass and, for a metric, its last reconciliation matched |
| Not verified | Nothing verifies it yet |

A metric's page also says when it was last reconciled and when the rule tests last ran. With `health.max_age` in the model (for example `7 days`), a metric whose last reconciliation is older than that needs attention ([member health](architecture.md#member-health)).

## Data freshness on the Checks page

A model that declares `freshness` is checked by `cosmos check` with a data source (DEC-90, see
[Stale data](ci.md#stale-data)). The Checks page lists, from `GET /v1/console/overview`
(`freshness`), the latest measurement of each such model: its status (fresh, stale, could not
check, skipped or not checked yet), the latest day with rows, its age and `max_age`, and when
the run measured it. Each run's card lists the models that run measured, next to its
reconciliations; a run where a model was stale fails unless it ran with `--freshness warn`.
The day is measured with no user context, so it is the same for every viewer. When a model's
row filters need a user attribute, the check skips it, and the console withholds the day of any
older record of it (`withheld: row_filters`): each answer's evidence shows the caller's own
`data_through` instead. Such a row still shows the status that run measured (fresh or stale, in
the run's colours), on the overview and on the run's card, with a note that its figures are
withheld; the day shows "—" and the age only the model's `max_age`. That status was measured as
the operator, with no user context, so it does not describe what any one viewer sees. A record
can also be withheld when the model no longer compiles for that check. Every viewer sees each entry's status and
`reason`; only admins (`COSMOS_CONSOLE_ADMINS`) see its `detail` (an error type or why it was
skipped).

## Query explorer

The query explorer (`/console/explore/`) asks a governed metric by dimensions, a time grain and filters. It is the read-only first slice of the phase-4 playground (DEC-41).

| Field | What it sends |
| --- | --- |
| Metric | One metric or measure from `GET /v1/members`; `?metric=revenue` in the address preselects it |
| Time dimension and grain | `orders.ordered_at__month`, ordered by period |
| Dimensions | Any other dimension |
| Filters | A dimension, an operator and a value, sent as `{model.dimension} op value`. Text values are quoted and suggested from `GET /v1/dimensions/{name}/values`; dates and numbers are checked before sending |
| Business rules | Predicate rules to keep only the rows where they hold (`{rule.active_customer}`) |
| Row limit | `limit`, 100 by default |

**Run** calls `POST /v1/query`. It shows:
- the result table, each metric value displayed with the metric's `format` when it declares one (`R$ 1.234,50`, `12.3%`; DEC-162, see [display format](semantic-model.md#display-format)), otherwise with up to two decimals;
- next to the result, a **Fresh** pill (DEC-181) when a model the answer reads declares `freshness`: yes, no, needs attention or unknown, the latest `cosmos check`'s judgment of those models as the evidence's `check_freshness` carries it (DEC-178), the same one agents get from `data_freshness` (DEC-129). Hovering it, or focusing it with Tab (DEC-192), shows a tooltip with each model's own status and reason (data through which day, checked when, against which `max_age`); screen readers read the tooltip as the pill's description and announce the pill's status when a new answer arrives, and Escape dismisses the tooltip without moving focus. A model whose row filters need a user attribute keeps its measured day withheld: the pill gives that model's own status, says the day is withheld and points to the per-caller freshness in the evidence; when that model's check failed (it recorded a day after today), the pill gives that reason instead. The pill reads the response only; no answer without a declared model shows it;
- the evidence: query id, reference date, formula, the rules applied and their tests, the user context and row filters, the model, SQL and result fingerprints, and the caveats;
- the generated SQL;
- a link to the audited answer.

**Show SQL** calls `POST /v1/sql` and shows the SQL without running it.

An answer has two downloads (DEC-94), both built in the browser from the response the page already has, with no further request:

- **Download CSV**: the rows of the result table (the same rules as `POST /v1/query` with `Accept: text/csv`, DEC-113), with the column headings shown in the table as the header. The file is UTF-8 with a byte order mark, so Excel reads accents correctly, and fields with a comma, a quote or a line break are quoted (RFC 4180). Numbers are written as numbers, the way JavaScript writes them (`1234` where the JSON answer says `1234.0`: the same value, and the same `result_hash`). A text cell that starts with `=`, `+`, `-`, `@`, a tab, a carriage return or a line feed gets a leading `'`, so a spreadsheet does not run it as a formula; a plain negative number is left as it is.
- **Download evidence**: the evidence envelope as pretty-printed JSON: the query id, the SQL and its hash, the rules, the row filters applied, the caveats, the reference date and the rest of what the API returned.

The files are named after the metric and the query id (`cosmos-revenue-<query id>.csv`, `cosmos-revenue-<query id>-evidence.json`). They hold only what the API returned to the console's credential, so personal data the API refuses or masks stays refused or masked. The evidence file includes the caller's identity claims (`user_context`) and the SQL, as the page does; it is saved unencrypted, so handle it like the answer itself.

When the server signs its evidence (DEC-101), the two files check each other offline: `cosmos verify cosmos-revenue-<query id>.csv --evidence cosmos-revenue-<query id>-evidence.json --public-key key.pub` (DEC-115) checks the signature and recomputes `result_hash` from the CSV, so an edited cell fails. A CSV of an answer cut at the explorer's row limit is reported as not verified (exit 3). See [Signed evidence](architecture.md#signed-evidence).

### Why this number?

Under the result, **Why this number?** (DEC-106) draws the answer's evidence envelope as a chain, read from the response the page already has, with no further request and no number computed in the browser:

1. **Metric**: the metric, its type and formula.
2. **Measures**: the leaf measures it reads, with their aggregation and model.
3. **Tables**: the tables those models read.
4. **Business rules**: each rule the answer used, how it was used, the version (the day it took effect; "only version" for a rule without history, and the number of versions when it has several), a mark when it was not the current version, and its tests.
5. **Row filters**: the row filters that restricted the answer, with the caller's own claim values, and, greyed, the caller's row filters on models the answer does not read (`row_filters_not_applied`, DEC-83). These come from the caller's own evidence, so no one else's filters or values are shown.
6. **SQL**: the SQL fingerprint (`sql.hash`), the data source and the dialect.
7. **Freshness** and **Caveats**, when the envelope has them (DEC-64).

**Compare with the previous period** opens **Why did this change?** prefilled from the answer: the same metric, the time dimension and days of the answer's period as **After**, the period of equal length just before it as **Before**, the answer's other filters (structured filters and business rules), its `as_of` and `rules_as_of` when it named them, and its other dimensions (up to three) as the split. Nothing runs until **Explain the change** is pressed, and the server computes both periods as whole days (`<time>__day >= start` and `<= end`).

The answer needs one metric and a period that is exactly whole days on one time dimension; otherwise the card says what is missing:

| Filters of the answer | Period | Compared |
| --- | --- | --- |
| `orders.ordered_at >= 2026-11-01` and `orders.ordered_at < 2026-12-01` | 2026-11-01 to 2026-11-30, against 2026-10-02 to 2026-10-31 | Yes |
| `orders.ordered_at__day >= 2026-11-01` and `<= 2026-11-30` (or `>`, `<`, `=` for one day) | 2026-11-01 to 2026-11-30 | Yes |
| `orders.ordered_at <= 2026-11-30`, `> 2026-10-31` or `= 2026-11-30` | On a timestamp these stop or start at midnight, so they are not whole days | No |
| Any bound on the `__hour`, `__week`, `__month`, `__quarter` or `__year` grain | Not the days the comparison reads | No |

In the explorer, filter the time dimension with `>=` the first day and `<` the day after the last. When the caller's row filter reached the answer only through a dimension (for example a region filter on `customers` with a split by `customers.state`), the card warns that the comparison's period values are the metric alone with the same filters, which the row filter may not restrict; the `contributions_sum_to_total` check then fails and says so. Filter on that model (for example `customers.segment is not null`) to keep the slices aligned.

### Why did this change?

The explorer's second view, **Why did this change?** (`/console/explore/?view=change`, DEC-88), compares a metric between two periods and splits the change by the values of one to three dimensions. It calls the existing `POST /v1/explain-change` ([contribution analysis](architecture.md#contribution-analysis)); there is no console endpoint for it.

| Field | What it sends |
| --- | --- |
| Metric | `metric`; `?metric=revenue` preselects it, and an answer's **Compare with the previous period** prefills the whole form, with the filters it carries over listed (and removable) above **Explain the change**. Simple metrics over `sum` or `count` measures (and such measures), ratios of them and averages can be split; the server refuses the others with the reason, which the page shows. For a ratio or an average the page shows each value's contribution; the rate and mix effects (DEC-84) are in the API answer, not yet on the page |
| Time dimension | `time_dimension`, or nothing: the server uses the only time dimension of the metric's model |
| Before and After | `before` and `after`, each `{"start", "end"}`, ISO days, both included. The page opens on the two whole months before the current one |
| Split by | `dimensions`: one to three categorical or boolean dimensions |
| Values per dimension | `limit`, 20 by default, at most 100; the rest are summed into "Other" |

**Explain the change** shows:
- the value of each period, the change and the change relative to the before value;
- the `contributions_sum_to_total` check, with each dimension's sum of contributions against the change: green when every split adds up to the change, amber when one does not (the caveats then say which);
- per dimension, a table ranked by contribution, largest first: each value's before and after values, its contribution (the change) and its share of the change, a mark on a value present in one period only, and an "Other (n values)" row for the values past the limit;
- the four queries the answer is made of (`before`, `after`, `before_total`, `after_total`), each linked to its audited answer, where its SQL, rules and fingerprints are shown and it can be reproduced;
- the row filters applied, the caveats and the full evidence as JSON.

The numbers are the endpoint's, shown as they are: the server ranks the values, sums `other` and computes `share_of_change` (a value's change over the total change, empty when the total change is zero). The console only formats them. The request goes with the console's credential, so the same row filters and policies apply as for any API client, and the four queries are audited under the `api` channel.

The explorer sends a structured request, never SQL. Each filter goes as an object (`{"dimension", "op", "value"}`, DEC-50), with the value typed as a number, a boolean or text: the server writes the literal for the data source's dialect, so the console never quotes or escapes a value, and a value with quotes or backslashes stays a value on MySQL, MariaDB and Databricks too. It uses the console's credential, so the same row filters apply as for any API client, and every run, and every refusal, is recorded in the audit log under the `api` channel. A refused request shows the server's reason. The public demo has no server, so the page explains that it needs `cosmos serve`.

## Public demo

[wiliamrosa.github.io/cosmos-semantic-platform](https://wiliamrosa.github.io/cosmos-semantic-platform/) is the console on the example model with synthetic data. The `demo` workflow rebuilds it on every change to `main`, and it needs no server:

1. `console/demo/snapshot.py` runs the example model on an in-memory DuckDB, answers a set of questions as people and as agents, records a check run, and writes each console view as JSON.
2. The demo build (`NEXT_PUBLIC_COSMOS_DEMO=1`) reads those files instead of calling the API. With no server to page answers and check runs, it filters and pages them in the browser. A first visit shows three places to start.

Replaying an answer needs a data source, so the demo explains that instead.

```bash
uv run python console/demo/snapshot.py console/public/demo-data
cd console && NEXT_PUBLIC_COSMOS_DEMO=1 NEXT_PUBLIC_BASE_PATH=/cosmos-semantic-platform npx next build
```

On Git Bash for Windows, prefix the build with `MSYS_NO_PATHCONV=1`, or the base path becomes a Windows path.

## Develop it

The sources are in `console/`: Next.js 16 (static export), React 19, TypeScript, Tailwind CSS 4, React Flow and Recharts.

```bash
# API with CORS for the dev server
COSMOS_CORS_ORIGINS=http://localhost:3000 cosmos serve -m examples/ecommerce/semantic \
  -c examples/ecommerce/connections.yml --allow-anonymous --port 8080

cd console
npm ci
NEXT_PUBLIC_COSMOS_API=http://127.0.0.1:8080 npm run dev   # http://localhost:3000/console/
npm run typecheck
npm run build      # static export, copied into src/cosmos_semantic/console_dist
```

Every visible string lives in `console/lib/i18n.tsx`, in English and Portuguese. Add a key to both dictionaries.

Shared pieces live in `console/components/`: `ui.tsx` (cards, badges, skeletons, `BackLink`), `table.tsx` (sortable headers, the pager, the search box) and `Shell.tsx` (sidebar, top bar, theme and `CommandPalette.tsx`). `console/lib/table.ts` sorts and pages lists in the browser. Reuse them so every list behaves the same way. The Inter font is self-hosted at build time by `next/font`, so the console makes no request to Google when it runs.
