"""MCP server for AI agents.

Every tool call validates the token of its own message: the agent queries on behalf of the user
who asked (on-behalf-of flow), never with a service identity. On the stdio transport (local use)
the context comes from ``COSMOS_API_KEY`` (a development key).
"""

from __future__ import annotations

import os
from typing import Any

from mcp.server.mcpserver import Context, MCPServer

from cosmos_semantic.auth import Authenticator, AuthError
from cosmos_semantic.errors import CosmosError, QueryError
from cosmos_semantic.evidence import engine_version
from cosmos_semantic.planner import Filter, Principal, QueryRequest
from cosmos_semantic.service import (
    DEFAULT_CHANGE_VALUES,
    MAX_CHANGE_VALUES,
    MAX_DIMENSION_VALUES,
    MAX_RECONCILE_DIFF_ROWS,
    VALUES_FETCH_CEILING,
    ChangeRequest,
    Period,
    SemanticService,
)

INSTRUCTIONS = """\
Cosmos semantic layer. Before querying:
1. Call `search_concepts` with the terms of the question: synonyms (in any language the
   glossary covers) lead to the concept and to the member (metric, dimension or rule) that
   defines it, with a usage example.
2. Call `list_members` to see the available metrics, dimensions and rules.
3. Call `query` with exact names. Dimensions are `model.dimension`; time accepts `__day`,
   `__week`, `__month`, `__quarter`, `__year`. Predicate business rules are used as the
   filter `{rule.name}`. Filter by a value with an object
   `{"dimension": "model.dimension", "op": "=", "value": "BR"}` (ops `=`, `!=`, `<`, `<=`,
   `>`, `>=`, `in` and `not in` with a list, `is null`, `is not null`): the server writes the
   value as a literal, so never quote or escape it. Expression strings in standard SQL
   with `{model.dimension}` references also work (double a quote inside a string). Before
   filtering by a value, call `dimension_values` to get the exact values (such as `BR` or
   `Brazil`): a guessed value returns zero rows that look real. For a time dimension it
   returns the first and last day with data, so check it before a relative date range.
Personal data (LGPD) never reaches agents: grouping or filtering by it is denied.
Always answer with the number the tool returned. Every `query` result has an `evidence`
envelope: cite the metric formula, the business rules applied (with owner and test status),
the reference date (`as_of`) and the `query_id`, so the answer can be audited and replayed.
When the evidence has a `stale_data` warning, say that the data only runs through its
`data_through` day.
Call `replay` with a `query_id` the user ran to tell whether the model, the SQL or the data
changed since then. Call `explain_change` to answer "why did this number change?": the
change of a metric between two periods, split by the values of dimensions.
Call `impact` with `kind:name` (such as `rule:active_customer`) to tell
what a change to a member affects, by owner, source systems and processes.
Call `reconcile` with a case id (call it without one to list the declared cases) to check
whether a metric still matches the report a team already uses: it runs the case now and
returns the row diff and the likely causes, and updates the metric's health. Its
`reconcile_id` identifies the run in the audit log; it is not a `query_id` and cannot be
replayed: call `reconcile` again instead."""

MAX_ROWS_FOR_AGENTS = 200


def build_mcp(service: SemanticService, authenticator: Authenticator | None) -> MCPServer:
    mcp = MCPServer(name="cosmos-semantic", instructions=INSTRUCTIONS, version=engine_version())

    def principal(ctx: Context) -> Principal:
        headers = ctx.headers
        if headers is None:
            key = os.environ.get("COSMOS_API_KEY")
            if authenticator and key:
                return authenticator.authenticate(api_key=key, channel="mcp")
            raise AuthError("on stdio, set COSMOS_API_KEY to a development key")
        if authenticator is None or not authenticator.settings.enabled:
            raise AuthError("authentication is not configured on the server")
        lower = {k.lower(): v for k, v in headers.items()}
        auth = lower.get("authorization", "")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        return authenticator.authenticate(
            bearer=bearer, api_key=lower.get("x-api-key"), channel="mcp"
        )

    def guarded(fn):
        def run(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except CosmosError as exc:
                return {"error": type(exc).__name__, "detail": str(exc)}

        return run

    @mcp.tool(description="Search glossary concepts by term or synonym, and tell how to use them.")
    def search_concepts(text: str, ctx: Context, limit: int = 5) -> dict[str, Any]:
        return guarded(
            lambda: {
                "concepts": _check(principal(ctx), service.catalog.search_concepts(text, limit))
            }
        )()

    @mcp.tool(
        description=(
            "Explain a metric, business rule, dimension, concept, team, system or process: "
            "definition, owner, source systems, processes and logic. Metrics, measures, rules "
            "and processes also carry `health`: whether the number is checked (`healthy`, "
            "`attention`, `failing` or `unchecked`), with the reasons (rule tests, last "
            "reconciliation) and `last_reconciled_at`. Mention it when you quote a number that "
            "is not healthy or was last reconciled long ago."
        )
    )
    def explain(name: str, ctx: Context) -> dict[str, Any]:
        return guarded(lambda: _check(principal(ctx), service.explain(name)))()

    @mcp.tool(description="List the available metrics, dimensions and business rules.")
    def list_members(ctx: Context) -> dict[str, Any]:
        return guarded(lambda: _check(principal(ctx), service.catalog.members()))()

    @mcp.tool(
        description=(
            "Run a metrics request with the user's policies applied. `filters` restrict the "
            "facts before aggregation, ANDed with the user's row filters: objects "
            '`{"dimension": "orders.status", "op": "in", "value": ["shipped", "delivered"]}` '
            "(the server writes the value as a literal; do not quote it) or expression strings "
            "such as `{rule.active_customer}`. `metric_filters` keep "
            "only the rows where a requested metric meets a condition, after aggregation, such "
            "as `{revenue} > 1000`: a metric compared with a number (`=`, `<>`, `<`, `<=`, `>`, "
            "`>=`) or `IS NULL` / `IS NOT NULL`, joined by AND; `limit` applies after them. "
            "`fill_periods: true` returns every period between the bounds of the date filter, "
            "including periods with no facts (counts are 0 there, sums and ratios null): it "
            "needs exactly one dimension, a time dimension at day, week or month grain, and "
            "filters on it with a lower bound (`>=`) and an upper bound (`<` or `<=`); "
            "cumulative metrics and offsets are refused with it. "
            f"Returns at most {MAX_ROWS_FOR_AGENTS} rows."
        )
    )
    def query(
        metrics: list[str],
        ctx: Context,
        dimensions: list[str] | None = None,
        filters: list[str | Filter] | None = None,
        metric_filters: list[str] | None = None,
        order_by: list[str] | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        rules_as_of: str | None = None,
        fill_periods: bool = False,
    ) -> dict[str, Any]:
        def run():
            request = QueryRequest(
                metrics=metrics,
                dimensions=dimensions or [],
                filters=filters or [],
                metric_filters=metric_filters or [],
                order_by=order_by or [],
                limit=limit,
                as_of=as_of,
                rules_as_of=rules_as_of,
                fill_periods=fill_periods,
            )
            return service.query(request, principal(ctx), max_rows=MAX_ROWS_FOR_AGENTS)

        return guarded(run)()

    @mcp.tool(
        description=(
            "Distinct values of a categorical or boolean dimension (`model.dimension`), with the "
            "number of rows of its model carrying each one, most frequent first, after the "
            "user's row filters. Use it to filter by an exact value. Personal data is refused. "
            f"Returns at most {MAX_DIMENSION_VALUES} values; ties in count are ordered by value. "
            f"Past {VALUES_FETCH_CEILING} distinct values the list is marked truncated, and ties "
            "at that cut-off may differ between databases. For a time dimension it returns its "
            "date range instead: `min` and `max` (the first and last day holding rows, ISO dates "
            "in the model's time zone) and `distinct_days`; null, null and 0 when no row is "
            "visible. Call it before answering 'last month' or 'since launch'. `filters`, as in "
            "`query`, narrow the rows counted (the cities of one state)."
        )
    )
    def dimension_values(
        name: str,
        ctx: Context,
        limit: int | None = None,
        filters: list[str | Filter] | None = None,
    ) -> dict[str, Any]:
        return guarded(
            lambda: service.dimension_values(name, principal(ctx), limit=limit, filters=filters)
        )()

    @mcp.tool(
        description=(
            "Why did a number change? Compare a metric between two periods (`before` and "
            '`after`, each `{"start": "2026-10-01", "end": "2026-10-31"}`, days included) and '
            "split the change by the values of each dimension in `dimensions`, largest "
            "contribution (absolute change) first. `before.value` and `after.value` are the "
            "numbers `query` returns; a value present in one period only counts as zero in the "
            "other. Only "
            "simple metrics over `sum` and `count` measures are explained; ratios, averages, "
            "distinct counts and other metrics are refused with the reason (explain a ratio's "
            "numerator and denominator instead). `time_dimension` defaults to the only time "
            "dimension of the metric's model; `filters`, as in `query`, apply to both periods, "
            "with the user's row filters. Returns at most `limit` values per dimension "
            f"(default {DEFAULT_CHANGE_VALUES}, at most {MAX_CHANGE_VALUES}), the rest summed "
            "in `other`. The evidence carries the `query_id`s of its four queries: cite them. "
            "When `evidence.checks.contributions_sum_to_total` is false, the splits do not add "
            "up to the change (the caveats say why): say so instead of presenting them as the "
            "full explanation."
        )
    )
    def explain_change(
        metric: str,
        before: Period,
        after: Period,
        dimensions: list[str],
        ctx: Context,
        time_dimension: str | None = None,
        filters: list[str | Filter] | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        rules_as_of: str | None = None,
    ) -> dict[str, Any]:
        def run():
            change = ChangeRequest(
                metric=metric,
                before=before,
                after=after,
                dimensions=dimensions,
                time_dimension=time_dimension,
                filters=filters or [],
                limit=limit,
                as_of=as_of,
                rules_as_of=rules_as_of,
            )
            return service.explain_change(change, principal(ctx))

        return guarded(run)()

    @mcp.tool(description="Show the SQL the engine generates for a request, without running it.")
    def show_sql(
        metrics: list[str],
        ctx: Context,
        dimensions: list[str] | None = None,
        filters: list[str | Filter] | None = None,
    ) -> dict[str, Any]:
        def run():
            request = QueryRequest(
                metrics=metrics, dimensions=dimensions or [], filters=filters or []
            )
            compiled = service.compile(request, principal(ctx))
            return {"sql": compiled.sql, "dialect": compiled.dialect}

        return guarded(run)()

    @mcp.tool(
        description=(
            "Replay one of the user's audited queries, by `query_id`, with its original request, "
            "user context and as_of, and tell whether the model, the SQL or the data changed."
        )
    )
    def replay(query_id: str, ctx: Context) -> dict[str, Any]:
        def run():
            requester = principal(ctx)
            # Check ownership before anything else, and answer a query of another user exactly
            # like an unknown id, so an agent cannot learn which ids exist or how they ended.
            record = service.find_audit(query_id)
            owner = (record.get("principal") or {}).get("subject")
            if requester.subject is None or owner != requester.subject:
                raise QueryError(f"query `{query_id}` is not in the audit log")
            return service.replay(query_id, requester=requester)

        return guarded(run)()

    @mcp.tool(
        description=(
            "What a change to a metric, measure, rule, dimension, model, concept, system or "
            "process affects, as `kind:name` (for example `rule:active_customer`): affected "
            "members grouped by owner, source systems and processes. Who queried them (from the "
            "audit log) is included only for admins."
        )
    )
    def impact(name: str, ctx: Context) -> dict[str, Any]:
        return guarded(lambda: service.impact(name, requester=principal(ctx)))()

    @mcp.tool(
        description=(
            "Run a reconciliation case the operator declared, by `case` id: compare a governed "
            "metric with the legacy report SQL a team already uses, now. Returns `outcome` "
            "(`pass` or `fail`), `status` (`match` or `divergent`), row counts and totals, the "
            f"row diff (at most {MAX_RECONCILE_DIFF_ROWS} rows that do not match), the likely "
            "causes and the evidence, and records a check run so the metric's `health` "
            "updates. Without `case`, lists the declared cases. Only declared cases run, never "
            "SQL you send; a case that reads data under row filters is refused."
        )
    )
    def reconcile(ctx: Context, case: str | None = None) -> dict[str, Any]:
        def run():
            user = principal(ctx)
            if case is None:
                return service.reconcile_cases()
            return service.reconcile(case, user, max_rows=MAX_RECONCILE_DIFF_ROWS)

        return guarded(run)()

    return mcp


def _check(_principal: Principal, value: Any) -> Any:
    """Metadata requires a valid identity, but does not depend on it."""
    return value
