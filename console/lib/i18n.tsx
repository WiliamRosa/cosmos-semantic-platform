"use client";

// Two languages: English (default) and Brazilian Portuguese. Every visible string goes
// through `t`; health reasons arrive from the API as codes and are worded here.

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { Labels, Reason, State } from "./api";

export type Lang = "en" | "pt";

const en = {
  "app.title": "Cosmos Semantic",
  "app.subtitle": "Console",
  "nav.overview": "Overview",
  "nav.processes": "Processes",
  "nav.catalog": "Catalog",
  "nav.answers": "Answers",
  "nav.explore": "Query explorer",
  "nav.health": "Checks",
  "nav.usage": "Usage and cost",
  "lang.switch": "Português",
  "auth.title": "Sign in to the console",
  "demo.banner": "Live demo of the read-only console, with synthetic data from the example model.",
  "answers.demoReplay": "Replaying runs the query again on the data source; try it with `cosmos serve`.",
  "auth.help":
    "Paste an API key or an access token from your identity provider. It stays in this browser only.",
  "auth.placeholder": "API key or token",
  "auth.save": "Connect",
  "auth.cancel": "Cancel",
  "auth.change": "Change credential",
  "auth.signout": "Sign out",
  "common.loading": "Loading…",
  "common.error": "Could not load",
  "common.retry": "Try again",
  "common.owner": "Owner",
  "common.noOwner": "No owner",
  "common.description": "Description",
  "common.none": "None",
  "common.search": "Search",
  "common.all": "All",
  "common.queries": "queries",
  "common.query": "query",
  "overview.measures": "+ {n} measures",
  "catalog.version": "version",
  "catalog.test": "test",
  "common.back": "Back",
  "common.open": "Open",
  "common.since": "Last 30 days",
  "state.healthy": "Healthy",
  "state.attention": "Needs attention",
  "state.failing": "Failing",
  "state.unchecked": "Not verified",
  "kind.metric": "Metric",
  "kind.measure": "Measure",
  "kind.rule": "Business rule",
  "kind.concept": "Concept",
  "kind.process": "Process",
  "kind.system": "System",
  "kind.team": "Team",
  "kind.model": "Data model",
  "kind.dimension": "Dimension",
  "overview.title": "Can we trust the numbers?",
  "overview.lead":
    "Governed metrics, the business rules behind them, whether they still match the legacy reports, and how AI agents use them.",
  "overview.metrics": "Governed metrics",
  "overview.rules": "Business rules",
  "overview.concepts": "Glossary concepts",
  "overview.processes": "Business processes",
  "overview.ownership": "Ownership and tests",
  "overview.withOwner": "Metrics with an owner",
  "overview.described": "Metrics with a description",
  "overview.rulesTested": "Rules with tests",
  "overview.ruleTests": "Rule tests passing",
  "overview.metricHealth": "Metric health",
  "overview.lastCheck": "Last check",
  "overview.noCheck":
    "No check has run yet. Schedule `cosmos check` (CI or cron) to record rule tests and reconciliations.",
  "overview.checkOk": "Everything verified passed",
  "overview.checkFail": "Something verified failed",
  "overview.usage": "Questions answered",
  "overview.noAudit":
    "No audit log is configured (COSMOS_AUDIT_LOG), so usage is not shown.",
  "overview.answers": "Answers",
  "overview.byAgents": "by AI agents",
  "overview.errors": "errors or denials",
  "overview.latency": "Typical time",
  "overview.topMetrics": "Most asked metrics",
  "overview.daily": "Answers per day",
  "overview.agents": "Agents",
  "overview.people": "People and apps",
  "overview.checks": "Check history",
  "processes.title": "Business processes",
  "processes.lead":
    "Each process with the systems that feed it, the metrics and rules it uses and who owns each part.",
  "processes.empty": "The model declares no processes yet.",
  "processes.systems": "Systems",
  "processes.uses": "metrics · rules",
  "processes.failing": "failing parts",
  "processes.map": "Process map",
  "processes.legend": "Colors show health; click a box to see its owner, definition and status.",
  "processes.whole": "Whole model",
  "catalog.title": "Catalog",
  "catalog.lead":
    "Every metric, measure, business rule and glossary concept, in business words, with its owner and status.",
  "catalog.filter": "Filter by name, owner or concept",
  "catalog.versions": "versions",
  "catalog.tests": "tests",
  "catalog.synonyms": "Synonyms",
  "catalog.clearState": "Show every state",
  "catalog.mapsTo": "Defined by",
  "member.definition": "Definition",
  "member.formula": "Formula",
  "member.status": "Status",
  "member.history": "Versions",
  "member.effective": "Effective from",
  "member.current": "Current",
  "member.impact": "What depends on it",
  "member.noImpact": "Nothing else depends on it.",
  "member.owners": "Owners affected",
  "member.sources": "Source systems",
  "member.consumers": "Who used it",
  "member.reconciliations": "Reconciliations with legacy reports",
  "member.noReconciliations": "Never compared with a legacy report.",
  "member.recent": "Recent answers",
  "member.tests": "Rule tests",
  "member.processes": "Used by processes",
  "member.lastReconciled": "Last reconciled",
  "member.lastTestsRun": "Rule tests last run",
  "answers.title": "Audited answers",
  "answers.lead":
    "Every number an agent or app received, with the formula, rules, user context and fingerprints to reproduce it.",
  "answers.scopeAll": "Showing everyone's answers.",
  "answers.scopeMine": "Showing your answers only.",
  "answers.empty": "No answers recorded yet.",
  "answers.who": "Who",
  "answers.when": "When",
  "answers.what": "What was asked",
  "answers.result": "Result",
  "answers.rows": "rows",
  "answers.row": "row",
  "answers.copy": "Click to copy",
  "answers.failed": "Refused or failed",
  "answers.asOf": "Reference date",
  "answers.context": "User context (row filters)",
  "answers.rules": "Business rules applied",
  "answers.sql": "Generated SQL",
  "answers.fingerprints": "Fingerprints",
  "answers.modelChanged": "The model changed since this answer.",
  "answers.replay": "Reproduce this answer",
  "answers.replaying": "Reproducing…",
  "answers.verdict.identical": "Identical: same model, same SQL, same result.",
  "answers.verdict.model_changed": "The semantic model changed since the original answer.",
  "answers.verdict.engine_changed": "Same model, but the engine generated different SQL.",
  "answers.verdict.data_changed": "Same model and SQL; the source data changed.",
  "explore.title": "Query explorer",
  "explore.lead":
    "Ask a governed metric by dimensions, a time grain and filters, and see the result, the SQL and the evidence. It uses the API with your credential: the same row filters apply, and every run is audited.",
  "explore.demo":
    "The explorer runs queries on the data source, so it needs a server; try it with `cosmos serve`.",
  "explore.request": "Request",
  "explore.time": "Time dimension",
  "explore.grain": "Grain",
  "explore.grain.none": "No grain",
  "explore.grain.hour": "Hour",
  "explore.grain.day": "Day",
  "explore.grain.week": "Week",
  "explore.grain.month": "Month",
  "explore.grain.quarter": "Quarter",
  "explore.grain.year": "Year",
  "explore.dimensions": "Dimensions",
  "explore.addDimension": "Add a dimension…",
  "explore.filters": "Filters",
  "explore.addFilter": "Add a filter",
  "explore.operator": "Operator",
  "explore.value": "Value",
  "explore.remove": "Remove",
  "explore.rules": "Keep only the rows where these business rules hold",
  "explore.limit": "Row limit",
  "explore.run": "Run",
  "explore.running": "Running…",
  "explore.showSql": "Show SQL",
  "explore.incomplete": "Complete or remove the filters without a valid value.",
  "explore.refused": "Refused",
  "explore.previewOnly": "Not run",
  "explore.empty": "Choose a metric and press Run. Show SQL generates the SQL without running it.",
  "explore.noRows": "The query returned no rows.",
  "explore.atLimit": "The result reached the row limit; there may be more rows.",
  "explore.evidence": "Evidence",
  "explore.openAnswer": "Open the audited answer",
  "explore.queryId": "Query id",
  "explore.formula": "Formula",
  "explore.tests": "{passed} of {total} tests passing",
  "explore.policies": "Policies",
  "explore.noRowFilters": "No row filter applied.",
  "explore.caveats": "Caveats",
  "explore.rawEvidence": "The full evidence envelope (JSON)",
  "health.title": "Checks",
  "health.lead":
    "Each `cosmos check` run: business rule tests and reconciliations of governed metrics against legacy reports.",
  "health.empty": "No check runs recorded (COSMOS_RUNS_LOG).",
  "health.ruleTests": "Rule tests",
  "health.reconciliations": "Reconciliations",
  "health.case": "Case",
  "health.outcome": "Outcome",
  "health.causes": "Likely cause",
  "health.difference": "Difference",
  "health.outcome.pass": "As expected",
  "health.outcome.fail": "Diverges",
  "health.outcome.error": "Error",
  "health.outcome.skipped": "Skipped",
  "health.details": "Details",
  "health.detail.close": "Close",
  "health.detail.latest": "Latest result",
  "health.detail.stale": "Stale: older than {max_age}",
  "health.detail.never": "This case has not run yet.",
  "health.detail.tolerance": "Tolerance",
  "health.detail.tolerance.metric": "declared by the metric",
  "health.detail.tolerance.default": "default",
  "health.detail.totals": "Totals",
  "health.detail.governed": "Governed",
  "health.detail.legacy": "Legacy",
  "health.detail.rows": "Rows that do not match",
  "health.detail.side": "Side",
  "health.detail.side.both": "Both differ",
  "health.detail.side.only_in_cosmos": "Only governed",
  "health.detail.side.only_in_legacy": "Only legacy",
  "health.detail.noRows": "Every row matches.",
  "health.detail.truncated": "Showing the first {n} rows that do not match.",
  "health.detail.withheld.not_kept":
    "The rows are kept from runs through the API or MCP since the server started. Run the case again to see them.",
  "health.detail.withheld.superseded":
    "The latest result comes from a run whose rows were not kept. Run the case again to see them.",
  "health.detail.withheld.case_changed": "The case changed since its last run. Run it again to see the rows.",
  "health.detail.withheld.personal_data": "The rows are keyed by personal data; only console admins see them.",
  "health.detail.withheld.row_filters":
    "Row filters apply to this case; its rows are not shown in the console (run `cosmos check` as an operator).",
  "health.detail.withheld.policy": "Your access policies do not allow this case's rows.",
  "health.detail.runNow": "Run now",
  "health.detail.running": "Running…",
  "health.detail.ran": "Ran just now.",
  "usage.title": "Usage and estimated cost",
  "usage.lead": "From the audit log; costs use the rates in connections.yml and are estimates.",
  "usage.forbidden": "Only console admins (COSMOS_CONSOLE_ADMINS) see usage per person.",
  "usage.byMetric": "By metric",
  "usage.byPrincipal": "By person or agent",
  "usage.bySource": "By data source",
  "usage.unused": "Metrics nobody asked for",
  "usage.cost": "Cost",
  "usage.avg": "Avg time",
  "usage.queries": "Queries",
  "reason.rule_tests_fail": "{failed} of {total} rule tests fail",
  "reason.rule_tests_pass": "{total} rule tests pass",
  "reason.no_tests": "The rule has no tests",
  "reason.never_reconciled": "Never compared with a legacy report",
  "reason.reconciliation_failed": "Diverges from “{title}” ({case})",
  "reason.reconciled": "Matches {count} legacy report(s)",
  "reason.reconciliation_stale": "Last reconciled more than {max_age} ago",
  "reason.depends_on_failing": "Depends on {member}, which is failing",
  "cause.filter_difference": "Different filter",
  "cause.different_metric": "Different definition",
  "cause.fan_out": "Rows multiplied by a join",
  "cause.time_shift": "Day cut in another time zone",
  "cause.truncation": "Integer division",
  "cause.inner_join_drop": "Rows lost in an inner join",
  "cause.count_not_distinct": "Counted rows, not distinct",
  "cause.null_group_dropped": "Blank group dropped",
  "cause.rounding": "Rounding",
  "cause.unexplained": "Unexplained",
  "nav.skip": "Skip to content",
  "nav.menu": "Open menu",
  "nav.close": "Close menu",
  "nav.collapse": "Collapse sidebar",
  "nav.expand": "Expand sidebar",
  "nav.docs": "Documentation",
  "theme.label": "Theme",
  "theme.light": "Light",
  "theme.dark": "Dark",
  "theme.system": "System",
  "search.open": "Search…",
  "search.placeholder": "Search metrics, rules, concepts, processes or pages",
  "search.empty": "Nothing matches.",
  "search.hint": "↑ ↓ to move · Enter to open · Esc to close",
  "search.pages": "Pages",
  "search.focus": "Press / to search",
  "table.result": "result",
  "table.results": "results",
  "table.range": "{from}–{to} of {total}",
  "table.previous": "Previous page",
  "table.next": "Next page",
  "table.pageSize": "Rows per page",
  "table.page": "Page {page} of {pages}",
  "table.sortBy": "Sort by {column}",
  "table.name": "Name",
  "table.status": "Status",
  "catalog.colOwner": "Owner or definition",
  "catalog.colUsage": "Usage",
  "catalog.clearFilters": "Clear filters",
  "welcome.title": "Welcome to the console",
  "welcome.lead":
    "This is the read-only console of Cosmos Semantic, on synthetic data from the example model. Three places to start:",
  "welcome.step1": "See which metrics need attention, and why",
  "welcome.step2": "Open an audited answer and the evidence behind it",
  "welcome.step3": "Explore a business process as a graph colored by health",
  "welcome.dismiss": "Dismiss",
  // Get started page (app/start): keep these together.
  "nav.start": "Get started",
  "start.title": "Get started",
  "start.lead":
    "What this server already has, and the next step for each part. Everything here is read from the running server; nothing is changed.",
  "start.checklist": "Checklist",
  "start.progress": "{done} of {total} done",
  "start.status.done": "Done",
  "start.status.todo": "To do",
  "start.status.unavailable": "Not available",
  "start.docs": "Read the docs",
  "start.openExplore": "Open the Query explorer",
  "start.openCatalog": "Open the Catalog",
  "start.connectBelow": "See Connect an agent",
  "start.step.data_source": "Connect a data source",
  "start.step.model": "Load a semantic model",
  "start.step.identity": "Set up sign-in",
  "start.step.first_answer": "Get a first audited answer",
  "start.step.agent_connected": "Connect an AI agent",
  "start.step.checks": "Record a check run",
  "start.step.ownership": "Give every metric an owner and a description",
  "start.code.data_source.no_source": "No data source in `connections.yml`.",
  "start.code.data_source.no_default": "{sources} data sources, and none is the `default`.",
  "start.code.data_source.file_missing": "The DuckDB file of `{source}` does not exist.",
  "start.code.data_source.demo_data":
    "You are on the demo data (`{source}`, DuckDB). Connect your own database.",
  "start.code.data_source.not_verified":
    "`{source}` ({type}) is configured, but no answer or check run has used it yet.",
  "start.code.data_source.connected": "`{source}` ({type}) is connected.",
  "start.code.model.loaded": "{models} models, {metrics} metrics and {rules} business rules.",
  "start.code.model.no_metrics": "{models} models, but no metrics yet.",
  "start.code.identity.oidc": "Sign-in through your identity provider: {issuer}",
  "start.code.identity.api_keys": "Development API keys (`COSMOS_DEV_API_KEYS`).",
  "start.code.identity.anonymous":
    "Anyone who reaches this server can use it (`--allow-anonymous`).",
  "start.code.identity.not_configured": "No sign-in is configured.",
  "start.code.first_answer.answered": "{answers} audited answers.",
  "start.code.first_answer.no_answers": "No audited answer yet.",
  "start.code.first_answer.no_audit_log":
    "The audit log is off (`COSMOS_AUDIT_LOG` is not set).",
  "start.code.agent_connected.agent_answered": "{answers} answers to AI agents over MCP.",
  "start.code.agent_connected.no_agent_answers": "No agent has asked over MCP yet.",
  "start.code.agent_connected.no_audit_log":
    "The audit log is off (`COSMOS_AUDIT_LOG` is not set).",
  "start.code.checks.checked": "{runs} check runs recorded.",
  "start.code.checks.no_runs": "No `cosmos check` run recorded yet.",
  "start.code.checks.no_runs_log":
    "Check runs are not recorded (`COSMOS_RUNS_LOG` is not set).",
  "start.code.ownership.owned": "All {metrics} metrics have an owner and a description.",
  "start.code.ownership.missing_owners":
    "{complete} of {metrics} metrics have both an owner and a description.",
  "start.how.data_source.no_source":
    "Add a source to `connections.yml` and restart `cosmos serve`.",
  "start.how.data_source.no_default":
    "Set `default:` in `connections.yml` and restart `cosmos serve`.",
  "start.how.data_source.file_missing":
    "Load sample data with `cosmos demo-data`, or point `path` at your DuckDB file.",
  "start.how.data_source.demo_data":
    "Add your database to `connections.yml` (credentials from environment variables), then draft a model of it with `cosmos bootstrap`.",
  "start.how.data_source.not_verified":
    "Ask for a metric in the Query explorer, or run `cosmos check`.",
  "start.how.model.no_metrics":
    "Draft metrics from your tables with `cosmos bootstrap`, review the YAML and restart `cosmos serve`.",
  "start.how.identity.api_keys":
    "Fine for a pilot. For production, set `COSMOS_OIDC_ISSUER` and `COSMOS_OIDC_AUDIENCE` (Microsoft Entra ID or another OIDC provider).",
  "start.how.identity.anonymous":
    "Outside a demo, set `COSMOS_OIDC_ISSUER` and `COSMOS_OIDC_AUDIENCE` and restart without `--allow-anonymous`.",
  "start.how.identity.not_configured":
    "Set `COSMOS_OIDC_ISSUER` and `COSMOS_OIDC_AUDIENCE`, or `COSMOS_DEV_API_KEYS` for a pilot.",
  "start.how.first_answer.no_answers": "Ask for a metric in the Query explorer.",
  "start.how.first_answer.no_audit_log":
    "Set `COSMOS_AUDIT_LOG=audit.jsonl` and restart `cosmos serve`.",
  "start.how.agent_connected.no_agent_answers":
    "Connect an agent with the settings below and ask it a question.",
  "start.how.agent_connected.no_audit_log":
    "Set `COSMOS_AUDIT_LOG=audit.jsonl` and restart `cosmos serve`.",
  "start.how.checks.no_runs":
    "Run `cosmos check --cases reconciliations.yml --log runs.jsonl` in CI or cron.",
  "start.how.checks.no_runs_log":
    "Set `COSMOS_RUNS_LOG=runs.jsonl` and run `cosmos check --log runs.jsonl`.",
  "start.how.ownership.missing_owners":
    "Add `owner` and `description` to each metric in the model; the Catalog shows which ones lack them.",
  "start.connect.title": "Connect an agent",
  "start.connect.lead":
    "Point an AI agent or an application at this server. Each call runs as the user who owns the token, with their row filters, and is audited.",
  "start.connect.clients": "Clients",
  "start.auth.header":
    "Send `Authorization: Bearer <token>`, with a token from your identity provider or a development API key. Keep real tokens out of shared files.",
  "start.auth.anonymous":
    "This server runs with `--allow-anonymous`, so no header is needed yet. Add it once sign-in is configured.",
  "start.noMcp": "This server does not serve MCP. Start it with `cosmos serve` to connect agents.",
  "start.demo":
    "In the live demo the addresses point at an example server. Run `cosmos serve` to get yours.",
  "start.tab.claude": "Claude",
  "start.tab.vscode": "VS Code + GitHub Copilot",
  "start.tab.foundry": "Azure AI Foundry",
  "start.tab.rest": "REST",
  "start.claude.code": "Claude Code: add the server from a terminal.",
  "start.claude.desktop":
    "Claude Desktop and claude.ai: in Settings, Connectors, add a custom connector with this URL. Claude finds your identity provider through `/.well-known/oauth-protected-resource` and signs you in; see Claude's docs for the providers it supports.",
  "start.vscode.help":
    "Save as `.vscode/mcp.json` in your workspace. VS Code asks for the token once and keeps it out of the file. Use the tools from Copilot Chat in agent mode.",
  "start.foundry.help":
    "Add an MCP tool to your agent with these values, and pass the header when the agent runs. Field names differ between the portal and the SDKs; see the Azure AI Foundry docs.",
  "start.rest.help":
    "List what you can ask for, then ask for a metric. Each answer carries its evidence.",
  "start.copy": "Copy",
  "start.copied": "Copied",
  "start.copyLabel": "Copy: {name}",
};

type Key = keyof typeof en;

const pt: Record<Key, string> = {
  "app.title": "Cosmos Semantic",
  "app.subtitle": "Console",
  "nav.overview": "Visão geral",
  "nav.processes": "Processos",
  "nav.catalog": "Catálogo",
  "nav.answers": "Respostas",
  "nav.explore": "Explorador de consultas",
  "nav.health": "Verificações",
  "nav.usage": "Uso e custo",
  "lang.switch": "English",
  "auth.title": "Entrar no console",
  "demo.banner": "Demonstração do console de leitura, com dados sintéticos do modelo de exemplo.",
  "answers.demoReplay": "Reproduzir roda a consulta de novo na fonte de dados; experimente com o `cosmos serve`.",
  "auth.help":
    "Cole uma chave de API ou um token de acesso do seu provedor de identidade. Ele fica só neste navegador.",
  "auth.placeholder": "Chave de API ou token",
  "auth.save": "Conectar",
  "auth.cancel": "Cancelar",
  "auth.change": "Trocar credencial",
  "auth.signout": "Sair",
  "common.loading": "Carregando…",
  "common.error": "Não foi possível carregar",
  "common.retry": "Tentar de novo",
  "common.owner": "Dono",
  "common.noOwner": "Sem dono",
  "common.description": "Descrição",
  "common.none": "Nenhum",
  "common.search": "Buscar",
  "common.all": "Todos",
  "common.queries": "consultas",
  "common.query": "consulta",
  "overview.measures": "+ {n} medidas",
  "catalog.version": "versão",
  "catalog.test": "teste",
  "common.back": "Voltar",
  "common.open": "Abrir",
  "common.since": "Últimos 30 dias",
  "state.healthy": "Saudável",
  "state.attention": "Requer atenção",
  "state.failing": "Com falha",
  "state.unchecked": "Não verificado",
  "kind.metric": "Métrica",
  "kind.measure": "Medida",
  "kind.rule": "Regra de negócio",
  "kind.concept": "Conceito",
  "kind.process": "Processo",
  "kind.system": "Sistema",
  "kind.team": "Equipe",
  "kind.model": "Modelo de dados",
  "kind.dimension": "Dimensão",
  "overview.title": "Dá para confiar nos números?",
  "overview.lead":
    "As métricas governadas, as regras de negócio por trás delas, se ainda batem com os relatórios legados e como os agentes de IA as usam.",
  "overview.metrics": "Métricas governadas",
  "overview.rules": "Regras de negócio",
  "overview.concepts": "Conceitos do glossário",
  "overview.processes": "Processos de negócio",
  "overview.ownership": "Donos e testes",
  "overview.withOwner": "Métricas com dono",
  "overview.described": "Métricas com descrição",
  "overview.rulesTested": "Regras com testes",
  "overview.ruleTests": "Testes de regra passando",
  "overview.metricHealth": "Saúde das métricas",
  "overview.lastCheck": "Última verificação",
  "overview.noCheck":
    "Nenhuma verificação rodou ainda. Agende o `cosmos check` (CI ou cron) para registrar testes de regra e reconciliações.",
  "overview.checkOk": "Tudo o que foi verificado passou",
  "overview.checkFail": "Algo verificado falhou",
  "overview.usage": "Perguntas respondidas",
  "overview.noAudit":
    "Nenhum log de auditoria está configurado (COSMOS_AUDIT_LOG), então o uso não aparece.",
  "overview.answers": "Respostas",
  "overview.byAgents": "por agentes de IA",
  "overview.errors": "erros ou recusas",
  "overview.latency": "Tempo típico",
  "overview.topMetrics": "Métricas mais consultadas",
  "overview.daily": "Respostas por dia",
  "overview.agents": "Agentes",
  "overview.people": "Pessoas e aplicações",
  "overview.checks": "Histórico de verificações",
  "processes.title": "Processos de negócio",
  "processes.lead":
    "Cada processo com os sistemas que o alimentam, as métricas e regras que usa e quem é dono de cada parte.",
  "processes.empty": "O modelo ainda não declara processos.",
  "processes.systems": "Sistemas",
  "processes.uses": "métricas · regras",
  "processes.failing": "partes com falha",
  "processes.map": "Mapa do processo",
  "processes.legend": "As cores mostram a saúde; clique numa caixa para ver dono, definição e status.",
  "processes.whole": "Modelo inteiro",
  "catalog.title": "Catálogo",
  "catalog.lead":
    "Todas as métricas, medidas, regras de negócio e conceitos do glossário, em linguagem de negócio, com dono e status.",
  "catalog.filter": "Filtrar por nome, dono ou conceito",
  "catalog.versions": "versões",
  "catalog.tests": "testes",
  "catalog.synonyms": "Sinônimos",
  "catalog.clearState": "Mostrar todos os estados",
  "catalog.mapsTo": "Definido por",
  "member.definition": "Definição",
  "member.formula": "Fórmula",
  "member.status": "Status",
  "member.history": "Versões",
  "member.effective": "Vigente desde",
  "member.current": "Atual",
  "member.impact": "O que depende dela",
  "member.noImpact": "Nada mais depende dela.",
  "member.owners": "Donos afetados",
  "member.sources": "Sistemas de origem",
  "member.consumers": "Quem usou",
  "member.reconciliations": "Reconciliações com relatórios legados",
  "member.noReconciliations": "Nunca comparada com um relatório legado.",
  "member.recent": "Respostas recentes",
  "member.tests": "Testes da regra",
  "member.processes": "Usada pelos processos",
  "member.lastReconciled": "Última reconciliação",
  "member.lastTestsRun": "Testes de regra rodados em",
  "answers.title": "Respostas auditadas",
  "answers.lead":
    "Cada número que um agente ou aplicação recebeu, com a fórmula, as regras, o contexto do usuário e as impressões digitais para reproduzi-lo.",
  "answers.scopeAll": "Mostrando as respostas de todos.",
  "answers.scopeMine": "Mostrando só as suas respostas.",
  "answers.empty": "Nenhuma resposta registrada ainda.",
  "answers.who": "Quem",
  "answers.when": "Quando",
  "answers.what": "O que foi perguntado",
  "answers.result": "Resultado",
  "answers.rows": "linhas",
  "answers.row": "linha",
  "answers.copy": "Clique para copiar",
  "answers.failed": "Recusada ou com erro",
  "answers.asOf": "Data de referência",
  "answers.context": "Contexto do usuário (filtros de linha)",
  "answers.rules": "Regras de negócio aplicadas",
  "answers.sql": "SQL gerado",
  "answers.fingerprints": "Impressões digitais",
  "answers.modelChanged": "O modelo mudou desde esta resposta.",
  "answers.replay": "Reproduzir esta resposta",
  "answers.replaying": "Reproduzindo…",
  "answers.verdict.identical": "Idêntica: mesmo modelo, mesmo SQL, mesmo resultado.",
  "answers.verdict.model_changed": "O modelo semântico mudou desde a resposta original.",
  "answers.verdict.engine_changed": "Mesmo modelo, mas o motor gerou outro SQL.",
  "answers.verdict.data_changed": "Mesmo modelo e mesmo SQL; os dados da fonte mudaram.",
  "explore.title": "Explorador de consultas",
  "explore.lead":
    "Consulte uma métrica governada por dimensões, granularidade de tempo e filtros, e veja o resultado, o SQL e a evidência. Usa a API com a sua credencial: os mesmos filtros de linha valem, e toda execução é auditada.",
  "explore.demo":
    "O explorador roda consultas na fonte de dados, então precisa de um servidor; experimente com o `cosmos serve`.",
  "explore.request": "Pedido",
  "explore.time": "Dimensão de tempo",
  "explore.grain": "Granularidade",
  "explore.grain.none": "Sem granularidade",
  "explore.grain.hour": "Hora",
  "explore.grain.day": "Dia",
  "explore.grain.week": "Semana",
  "explore.grain.month": "Mês",
  "explore.grain.quarter": "Trimestre",
  "explore.grain.year": "Ano",
  "explore.dimensions": "Dimensões",
  "explore.addDimension": "Adicionar uma dimensão…",
  "explore.filters": "Filtros",
  "explore.addFilter": "Adicionar um filtro",
  "explore.operator": "Operador",
  "explore.value": "Valor",
  "explore.remove": "Remover",
  "explore.rules": "Manter só as linhas em que estas regras de negócio valem",
  "explore.limit": "Limite de linhas",
  "explore.run": "Executar",
  "explore.running": "Executando…",
  "explore.showSql": "Ver SQL",
  "explore.incomplete": "Complete ou remova os filtros sem um valor válido.",
  "explore.refused": "Recusada",
  "explore.previewOnly": "Não executado",
  "explore.empty": "Escolha uma métrica e clique em Executar. Ver SQL gera o SQL sem executá-lo.",
  "explore.noRows": "A consulta não retornou linhas.",
  "explore.atLimit": "O resultado atingiu o limite de linhas; pode haver mais.",
  "explore.evidence": "Evidência",
  "explore.openAnswer": "Abrir a resposta auditada",
  "explore.queryId": "Id da consulta",
  "explore.formula": "Fórmula",
  "explore.tests": "{passed} de {total} testes passando",
  "explore.policies": "Políticas",
  "explore.noRowFilters": "Nenhum filtro de linha aplicado.",
  "explore.caveats": "Ressalvas",
  "explore.rawEvidence": "O envelope de evidência completo (JSON)",
  "health.title": "Verificações",
  "health.lead":
    "Cada execução do `cosmos check`: testes das regras de negócio e reconciliações das métricas governadas com os relatórios legados.",
  "health.empty": "Nenhuma verificação registrada (COSMOS_RUNS_LOG).",
  "health.ruleTests": "Testes de regra",
  "health.reconciliations": "Reconciliações",
  "health.case": "Caso",
  "health.outcome": "Resultado",
  "health.causes": "Causa provável",
  "health.difference": "Diferença",
  "health.outcome.pass": "Como esperado",
  "health.outcome.fail": "Diverge",
  "health.outcome.error": "Erro",
  "health.outcome.skipped": "Pulado",
  "health.details": "Detalhes",
  "health.detail.close": "Fechar",
  "health.detail.latest": "Último resultado",
  "health.detail.stale": "Desatualizado: mais antigo que {max_age}",
  "health.detail.never": "Este caso ainda não foi executado.",
  "health.detail.tolerance": "Tolerância",
  "health.detail.tolerance.metric": "declarada pela métrica",
  "health.detail.tolerance.default": "padrão",
  "health.detail.totals": "Totais",
  "health.detail.governed": "Governado",
  "health.detail.legacy": "Legado",
  "health.detail.rows": "Linhas que não batem",
  "health.detail.side": "Lado",
  "health.detail.side.both": "Ambos diferem",
  "health.detail.side.only_in_cosmos": "Só no governado",
  "health.detail.side.only_in_legacy": "Só no legado",
  "health.detail.noRows": "Todas as linhas batem.",
  "health.detail.truncated": "Mostrando as primeiras {n} linhas que não batem.",
  "health.detail.withheld.not_kept":
    "As linhas são guardadas das execuções pela API ou MCP desde que o servidor iniciou. Execute o caso de novo para vê-las.",
  "health.detail.withheld.superseded":
    "O último resultado vem de uma execução cujas linhas não foram guardadas. Execute o caso de novo para vê-las.",
  "health.detail.withheld.case_changed": "O caso mudou desde a última execução. Execute de novo para ver as linhas.",
  "health.detail.withheld.personal_data": "As linhas são identificadas por dados pessoais; só administradores do console as veem.",
  "health.detail.withheld.row_filters":
    "Filtros de linha se aplicam a este caso; as linhas não aparecem no console (execute `cosmos check` como operador).",
  "health.detail.withheld.policy": "Suas políticas de acesso não permitem ver as linhas deste caso.",
  "health.detail.runNow": "Executar agora",
  "health.detail.running": "Executando…",
  "health.detail.ran": "Executado agora há pouco.",
  "usage.title": "Uso e custo estimado",
  "usage.lead": "A partir do log de auditoria; os custos usam as tarifas do connections.yml e são estimativas.",
  "usage.forbidden": "Só administradores do console (COSMOS_CONSOLE_ADMINS) veem o uso por pessoa.",
  "usage.byMetric": "Por métrica",
  "usage.byPrincipal": "Por pessoa ou agente",
  "usage.bySource": "Por fonte de dados",
  "usage.unused": "Métricas que ninguém consultou",
  "usage.cost": "Custo",
  "usage.avg": "Tempo médio",
  "usage.queries": "Consultas",
  "reason.rule_tests_fail": "{failed} de {total} testes da regra falham",
  "reason.rule_tests_pass": "{total} testes da regra passam",
  "reason.no_tests": "A regra não tem testes",
  "reason.never_reconciled": "Nunca comparada com um relatório legado",
  "reason.reconciliation_failed": "Diverge de “{title}” ({case})",
  "reason.reconciled": "Bate com {count} relatório(s) legado(s)",
  "reason.reconciliation_stale": "Última reconciliação há mais de {max_age}",
  "reason.depends_on_failing": "Depende de {member}, que está com falha",
  "cause.filter_difference": "Filtro diferente",
  "cause.different_metric": "Definição diferente",
  "cause.fan_out": "Linhas multiplicadas por um join",
  "cause.time_shift": "Dia cortado em outro fuso",
  "cause.truncation": "Divisão inteira",
  "cause.inner_join_drop": "Linhas perdidas num inner join",
  "cause.count_not_distinct": "Contou linhas, não distintos",
  "cause.null_group_dropped": "Grupo em branco descartado",
  "cause.rounding": "Arredondamento",
  "cause.unexplained": "Sem explicação",
  "nav.skip": "Pular para o conteúdo",
  "nav.menu": "Abrir menu",
  "nav.close": "Fechar menu",
  "nav.collapse": "Recolher barra lateral",
  "nav.expand": "Expandir barra lateral",
  "nav.docs": "Documentação",
  "theme.label": "Tema",
  "theme.light": "Claro",
  "theme.dark": "Escuro",
  "theme.system": "Sistema",
  "search.open": "Buscar…",
  "search.placeholder": "Buscar métricas, regras, conceitos, processos ou páginas",
  "search.empty": "Nada encontrado.",
  "search.hint": "↑ ↓ para mover · Enter para abrir · Esc para fechar",
  "search.pages": "Páginas",
  "search.focus": "Pressione / para buscar",
  "table.result": "resultado",
  "table.results": "resultados",
  "table.range": "{from}–{to} de {total}",
  "table.previous": "Página anterior",
  "table.next": "Próxima página",
  "table.pageSize": "Linhas por página",
  "table.page": "Página {page} de {pages}",
  "table.sortBy": "Ordenar por {column}",
  "table.name": "Nome",
  "table.status": "Status",
  "catalog.colOwner": "Dono ou definição",
  "catalog.colUsage": "Uso",
  "catalog.clearFilters": "Limpar filtros",
  "welcome.title": "Boas-vindas ao console",
  "welcome.lead":
    "Este é o console de leitura do Cosmos Semantic, com dados sintéticos do modelo de exemplo. Três lugares para começar:",
  "welcome.step1": "Veja quais métricas pedem atenção, e por quê",
  "welcome.step2": "Abra uma resposta auditada e a evidência por trás dela",
  "welcome.step3": "Explore um processo de negócio como um grafo colorido pela saúde",
  "welcome.dismiss": "Fechar",
  // Get started page (app/start): keep these together.
  "nav.start": "Começar",
  "start.title": "Começar",
  "start.lead":
    "O que este servidor já tem e o próximo passo de cada parte. Tudo aqui é lido do servidor em execução; nada é alterado.",
  "start.checklist": "Checklist",
  "start.progress": "{done} de {total} concluídos",
  "start.status.done": "Concluído",
  "start.status.todo": "A fazer",
  "start.status.unavailable": "Indisponível",
  "start.docs": "Ler a documentação",
  "start.openExplore": "Abrir o Explorador de consultas",
  "start.openCatalog": "Abrir o Catálogo",
  "start.connectBelow": "Veja Conectar um agente",
  "start.step.data_source": "Conectar uma fonte de dados",
  "start.step.model": "Carregar um modelo semântico",
  "start.step.identity": "Configurar o login",
  "start.step.first_answer": "Obter a primeira resposta auditada",
  "start.step.agent_connected": "Conectar um agente de IA",
  "start.step.checks": "Registrar uma verificação",
  "start.step.ownership": "Dar dono e descrição a toda métrica",
  "start.code.data_source.no_source": "Nenhuma fonte de dados em `connections.yml`.",
  "start.code.data_source.no_default": "{sources} fontes de dados, e nenhuma é a `default`.",
  "start.code.data_source.file_missing": "O arquivo DuckDB de `{source}` não existe.",
  "start.code.data_source.demo_data":
    "Você está nos dados de demonstração (`{source}`, DuckDB). Conecte o seu banco de dados.",
  "start.code.data_source.not_verified":
    "`{source}` ({type}) está configurada, mas nenhuma resposta ou verificação a usou ainda.",
  "start.code.data_source.connected": "`{source}` ({type}) está conectada.",
  "start.code.model.loaded": "{models} modelos, {metrics} métricas e {rules} regras de negócio.",
  "start.code.model.no_metrics": "{models} modelos, mas nenhuma métrica ainda.",
  "start.code.identity.oidc": "Login pelo seu provedor de identidade: {issuer}",
  "start.code.identity.api_keys": "Chaves de API de desenvolvimento (`COSMOS_DEV_API_KEYS`).",
  "start.code.identity.anonymous":
    "Qualquer pessoa que alcance este servidor pode usá-lo (`--allow-anonymous`).",
  "start.code.identity.not_configured": "Nenhum login está configurado.",
  "start.code.first_answer.answered": "{answers} respostas auditadas.",
  "start.code.first_answer.no_answers": "Nenhuma resposta auditada ainda.",
  "start.code.first_answer.no_audit_log":
    "O log de auditoria está desligado (`COSMOS_AUDIT_LOG` não está definida).",
  "start.code.agent_connected.agent_answered": "{answers} respostas a agentes de IA via MCP.",
  "start.code.agent_connected.no_agent_answers": "Nenhum agente perguntou via MCP ainda.",
  "start.code.agent_connected.no_audit_log":
    "O log de auditoria está desligado (`COSMOS_AUDIT_LOG` não está definida).",
  "start.code.checks.checked": "{runs} verificações registradas.",
  "start.code.checks.no_runs": "Nenhuma execução de `cosmos check` registrada ainda.",
  "start.code.checks.no_runs_log":
    "As verificações não são registradas (`COSMOS_RUNS_LOG` não está definida).",
  "start.code.ownership.owned": "Todas as {metrics} métricas têm dono e descrição.",
  "start.code.ownership.missing_owners": "{complete} de {metrics} métricas têm dono e descrição.",
  "start.how.data_source.no_source":
    "Adicione uma fonte a `connections.yml` e reinicie o `cosmos serve`.",
  "start.how.data_source.no_default":
    "Defina `default:` em `connections.yml` e reinicie o `cosmos serve`.",
  "start.how.data_source.file_missing":
    "Carregue dados de exemplo com `cosmos demo-data`, ou aponte `path` para o seu arquivo DuckDB.",
  "start.how.data_source.demo_data":
    "Adicione o seu banco a `connections.yml` (credenciais em variáveis de ambiente) e gere um rascunho do modelo com `cosmos bootstrap`.",
  "start.how.data_source.not_verified":
    "Peça uma métrica no Explorador de consultas, ou rode `cosmos check`.",
  "start.how.model.no_metrics":
    "Gere métricas a partir das suas tabelas com `cosmos bootstrap`, revise o YAML e reinicie o `cosmos serve`.",
  "start.how.identity.api_keys":
    "Serve para um piloto. Em produção, defina `COSMOS_OIDC_ISSUER` e `COSMOS_OIDC_AUDIENCE` (Microsoft Entra ID ou outro provedor OIDC).",
  "start.how.identity.anonymous":
    "Fora de uma demonstração, defina `COSMOS_OIDC_ISSUER` e `COSMOS_OIDC_AUDIENCE` e reinicie sem `--allow-anonymous`.",
  "start.how.identity.not_configured":
    "Defina `COSMOS_OIDC_ISSUER` e `COSMOS_OIDC_AUDIENCE`, ou `COSMOS_DEV_API_KEYS` para um piloto.",
  "start.how.first_answer.no_answers": "Peça uma métrica no Explorador de consultas.",
  "start.how.first_answer.no_audit_log":
    "Defina `COSMOS_AUDIT_LOG=audit.jsonl` e reinicie o `cosmos serve`.",
  "start.how.agent_connected.no_agent_answers":
    "Conecte um agente com as configurações abaixo e faça uma pergunta a ele.",
  "start.how.agent_connected.no_audit_log":
    "Defina `COSMOS_AUDIT_LOG=audit.jsonl` e reinicie o `cosmos serve`.",
  "start.how.checks.no_runs":
    "Rode `cosmos check --cases reconciliations.yml --log runs.jsonl` no CI ou no cron.",
  "start.how.checks.no_runs_log":
    "Defina `COSMOS_RUNS_LOG=runs.jsonl` e rode `cosmos check --log runs.jsonl`.",
  "start.how.ownership.missing_owners":
    "Adicione `owner` e `description` a cada métrica do modelo; o Catálogo mostra quais não têm.",
  "start.connect.title": "Conectar um agente",
  "start.connect.lead":
    "Aponte um agente de IA ou uma aplicação para este servidor. Cada chamada roda como o usuário dono do token, com os filtros de linha dele, e é auditada.",
  "start.connect.clients": "Clientes",
  "start.auth.header":
    "Envie `Authorization: Bearer <token>`, com um token do seu provedor de identidade ou uma chave de API de desenvolvimento. Não coloque tokens reais em arquivos compartilhados.",
  "start.auth.anonymous":
    "Este servidor roda com `--allow-anonymous`, então nenhum cabeçalho é necessário por enquanto. Adicione-o quando o login estiver configurado.",
  "start.noMcp": "Este servidor não serve MCP. Inicie com `cosmos serve` para conectar agentes.",
  "start.demo":
    "Na demonstração os endereços apontam para um servidor de exemplo. Rode `cosmos serve` para ter o seu.",
  "start.tab.claude": "Claude",
  "start.tab.vscode": "VS Code + GitHub Copilot",
  "start.tab.foundry": "Azure AI Foundry",
  "start.tab.rest": "REST",
  "start.claude.code": "Claude Code: adicione o servidor pelo terminal.",
  "start.claude.desktop":
    "Claude Desktop e claude.ai: em Configurações, Conectores, adicione um conector personalizado com esta URL. O Claude encontra o seu provedor de identidade por `/.well-known/oauth-protected-resource` e faz o login; veja a documentação do Claude para os provedores suportados.",
  "start.vscode.help":
    "Salve como `.vscode/mcp.json` no seu workspace. O VS Code pede o token uma vez e o mantém fora do arquivo. Use as ferramentas no Copilot Chat em modo agente.",
  "start.foundry.help":
    "Adicione uma ferramenta MCP ao seu agente com estes valores e passe o cabeçalho quando o agente rodar. Os nomes dos campos variam entre o portal e os SDKs; veja a documentação do Azure AI Foundry.",
  "start.rest.help":
    "Liste o que você pode pedir e depois peça uma métrica. Cada resposta traz a sua evidência.",
  "start.copy": "Copiar",
  "start.copied": "Copiado",
  "start.copyLabel": "Copiar: {name}",
};

const dictionaries: Record<Lang, Record<Key, string>> = { en, pt };

interface I18n {
  lang: Lang;
  setLang: (lang: Lang) => void;
  t: (key: Key, params?: Record<string, string | number>) => string;
  count: (n: number | null | undefined, one: Key, many: Key) => string;
  reason: (reason: Reason) => string;
  state: (state: State | undefined) => string;
  label: (labels: Labels | undefined, fallback: string) => string;
  number: (value: number | null | undefined, digits?: number) => string;
  date: (iso: string | null | undefined) => string;
}

const Context = createContext<I18n | null>(null);
const STORAGE = "cosmos.lang";

function format(text: string, params?: Record<string, string | number>): string {
  if (!params) return text;
  return text.replace(/\{(\w+)\}/g, (_, name) => String(params[name] ?? `{${name}}`));
}

export function I18nProvider({ children }: { children: React.ReactNode }) {
  const [lang, setLangState] = useState<Lang>("en");

  useEffect(() => {
    try {
      const saved = localStorage.getItem(STORAGE);
      if (saved === "en" || saved === "pt") setLangState(saved);
    } catch {
      /* storage unavailable: English */
    }
  }, []);

  useEffect(() => {
    document.documentElement.lang = lang === "pt" ? "pt-BR" : "en";
  }, [lang]);

  const setLang = useCallback((next: Lang) => {
    setLangState(next);
    try {
      localStorage.setItem(STORAGE, next);
    } catch {
      /* not remembered */
    }
  }, []);

  const value = useMemo<I18n>(() => {
    const dict = dictionaries[lang];
    const locale = lang === "pt" ? "pt-BR" : "en-US";
    const t = (key: Key, params?: Record<string, string | number>) =>
      format(dict[key] ?? en[key] ?? key, params);
    return {
      lang,
      setLang,
      t,
      count: (n, one, many) =>
        `${(n ?? 0).toLocaleString(locale)} ${t(n === 1 ? one : many)}`,
      reason: (r) => t(`reason.${r.code}` as Key, r as unknown as Record<string, string | number>),
      state: (s) => t(`state.${s ?? "unchecked"}` as Key),
      label: (labels, fallback) => labels?.[lang] ?? labels?.en ?? fallback,
      number: (v, digits = 0) =>
        v === null || v === undefined
          ? "—"
          : v.toLocaleString(locale, { maximumFractionDigits: digits }),
      date: (iso) =>
        iso
          ? new Date(iso).toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" })
          : "—",
    };
  }, [lang, setLang]);

  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useI18n(): I18n {
  const value = useContext(Context);
  if (!value) throw new Error("useI18n outside I18nProvider");
  return value;
}

export function causeKey(code: string): Key {
  return (`cause.${code}` in en ? `cause.${code}` : "cause.unexplained") as Key;
}

export type { Key };
