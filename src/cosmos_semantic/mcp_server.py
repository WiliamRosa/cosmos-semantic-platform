"""MCP server for AI agents.

Every tool call validates the token of its own message: the agent queries on behalf of the user
who asked (on-behalf-of flow), never with a service identity. On the stdio transport (local use)
the context comes from ``COSMOS_API_KEY`` (a development key).
"""

from __future__ import annotations

import datetime as dt
import os
import re
from collections.abc import Callable
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_PARAMS
from pydantic import Field

from cosmos_semantic.auth import Authenticator, AuthError
from cosmos_semantic.compiler import SemanticGraph, metric_refs, metrics_under
from cosmos_semantic.errors import CosmosError, QueryError, RateLimitError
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
from cosmos_semantic.spec import CumulativeMetric, DerivedMetric, offset_grain_problem

INSTRUCTIONS = """\
Cosmos semantic layer. Before querying:
1. Call `search_concepts` with the terms of the question: synonyms (in any language the
   glossary covers) lead to the concept and to the member (metric, dimension or rule) that
   defines it, with a usage example.
2. Call `list_members` to see the available metrics, dimensions and rules, and
   `verified_questions` for questions already tied to a checked request: when one asks
   what the user asks, reuse its request.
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
`data_through` day. Call `data_freshness` to tell, before quoting a number, whether the data
of each model was current at the latest `cosmos check`; `unknown` means no check says so.
A `query`'s evidence carries the same judgment for the models it reads in `check_freshness`.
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
    mcp = _Server(name="cosmos-semantic", instructions=INSTRUCTIONS, version=engine_version())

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
            except RateLimitError as exc:
                # DEC-158: over the caller's query rate limit; say when to ask again.
                error = {"error": type(exc).__name__, "detail": str(exc)}
                if exc.retry_after is not None:
                    error["retry_after_seconds"] = exc.retry_after
                return error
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
            "Verified questions (DEC-104): questions people ask, each with the request that "
            "answers it, which `cosmos check` proves. When one asks what the user asks, reuse "
            "its request, changing only the filters or the period the user gave. `metric` "
            "keeps the questions that ask for that metric."
        )
    )
    def verified_questions(ctx: Context, metric: str | None = None) -> dict[str, Any]:
        from cosmos_semantic.readiness import agent_examples

        return guarded(
            lambda: _check(
                principal(ctx),
                {"verified_questions": agent_examples(service.engine.graph, metric)},
            )
        )()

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
            "needs a time dimension at day, week or month grain, and filters on it with a "
            "lower bound (`>=`) and an upper bound (`<` or `<=`); one other dimension may come "
            "with it (every period for each of its values in the answer); "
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
            "other. Simple metrics over `sum` and `count` measures are explained; so are "
            "ratios of two of those and `avg` measures whose model declares their `sum` and "
            "`count`: then each value's `before` and `after` are its part of the metric (its "
            "numerator over the period's whole denominator) and `effects` splits its change "
            "into `rate` (its own ratio moved) and `mix` (its share of the denominator moved), "
            "which add up to it; `decomposition` names the numerator and denominator. Distinct "
            "counts and other metrics are refused with the reason. `time_dimension` defaults "
            "to the only time "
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

    @mcp.tool(
        description=(
            "Whether the data behind answers is current (DEC-129), as the latest `cosmos check` "
            "with a data source measured it, without running a query: per model that declares "
            "`freshness`, `status` (`yes` fresh, `no` stale, `warn` the check failed or the "
            "model changed since, `unknown` not checked, record too old or aged since), the "
            "`reason` code, `checked_at`, `data_through` and `age_days` in days before "
            "`today`. The top `status` is the worst model's, `unknown` when no check ran. Say "
            "so when you quote a number whose model is not `yes`."
        )
    )
    def data_freshness(ctx: Context) -> dict[str, Any]:
        return guarded(lambda: service.data_freshness(principal(ctx)))()

    _register_prompts(mcp, service, principal)
    return mcp


# Prompts (DEC-102): text templates that chain the tools above. They carry no data, query
# nothing and add no permission; every number still comes from a tool call the agent makes
# with the user's own credential. Arguments go into the text as plain text, so each one is
# checked first: a metric must be a name of the loaded model and a period must match one of
# the formats below, which leaves no room for free text (or instructions) in a prompt.

MAX_PROMPT_ARGUMENT = 200

PERIOD_FORMATS = (
    "`2026-10` (a month), `2026-Q3` (a quarter), `2026` (a year) or "
    "`2026-10-01..2026-10-15` (a range of days, both included)"
)

_YEAR = re.compile(r"(\d{4})")
_QUARTER = re.compile(r"(\d{4})-Q([1-4])")
_MONTH = re.compile(r"(\d{4})-(\d{2})")
_RANGE = re.compile(r"(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})")


def _invalid(message: str) -> MCPError:
    return MCPError(INVALID_PARAMS, message)


class _Server(MCPServer):
    """Answers an unknown prompt or a missing argument with an invalid-params error that says
    which, where the library answers with a generic internal error."""

    async def get_prompt(self, name: str, arguments: dict[str, Any] | None = None, context=None):
        prompts = {p.name: p for p in await self.list_prompts()}
        prompt = prompts.get(name)
        if prompt is None:
            raise _invalid(f"unknown prompt; the prompts are {', '.join(sorted(prompts))}")
        missing = [
            a.name for a in prompt.arguments or [] if a.required and a.name not in (arguments or {})
        ]
        if missing:
            raise _invalid(f"missing required argument: {', '.join(missing)}")
        return await super().get_prompt(name, arguments, context)


def _argument(name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise _invalid(f"argument `{name}` must be text")
    if len(value) > MAX_PROMPT_ARGUMENT:
        raise _invalid(f"argument `{name}` is longer than {MAX_PROMPT_ARGUMENT} characters")
    text = value.strip()
    if not text:
        raise _invalid(f"argument `{name}` is empty")
    return text


def _metric(service: SemanticService, value: Any) -> str:
    name = _argument("metric", value)
    graph = service.engine.graph
    if name not in graph.metrics and name not in graph.measure_owner:
        # The value is not echoed back: it is not a name the model knows.
        raise _invalid("argument `metric` is not a metric of the model; call `list_members`")
    return name


def _month_end(year: int, month: int) -> dt.date:
    first_of_next = dt.date(year + month // 12, month % 12 + 1, 1)
    return first_of_next - dt.timedelta(days=1)


def _period(name: str, value: Any) -> tuple[dt.date, dt.date, str]:
    """``(start, end, kind)`` of a period argument, both days included."""
    text = _argument(name, value)
    try:
        if m := _YEAR.fullmatch(text):
            year = int(m[1])
            return dt.date(year, 1, 1), dt.date(year, 12, 31), "year"
        if m := _QUARTER.fullmatch(text):
            year, first = int(m[1]), 3 * int(m[2]) - 2
            return dt.date(year, first, 1), _month_end(year, first + 2), "quarter"
        if m := _MONTH.fullmatch(text):
            year, month = int(m[1]), int(m[2])
            return dt.date(year, month, 1), _month_end(year, month), "month"
        if m := _RANGE.fullmatch(text):
            start, end = dt.date.fromisoformat(m[1]), dt.date.fromisoformat(m[2])
            if end < start:
                raise _invalid(f"argument `{name}` ends before it starts")
            return start, end, "range"
    except ValueError:  # a day or month that does not exist, such as 2026-13
        pass
    raise _invalid(f"argument `{name}` is not a period; use {PERIOD_FORMATS}")


def _previous(start: dt.date, end: dt.date, kind: str) -> tuple[dt.date, dt.date]:
    """The period of the same kind (or length, for a range) right before ``start``."""
    try:
        last = start - dt.timedelta(days=1)
        if kind == "year":
            return dt.date(last.year, 1, 1), last
        if kind == "quarter":
            return dt.date(last.year, last.month - 2, 1), last
        if kind == "month":
            return dt.date(last.year, last.month, 1), last
        return last - (end - start), last
    except (OverflowError, ValueError):  # before year 1
        raise _invalid("argument `period` has no previous period") from None


def _span(start: dt.date, end: dt.date) -> str:
    return f'{{"start": "{start.isoformat()}", "end": "{end.isoformat()}"}}'


# The query grain a request for a metric needs (DEC-18, DEC-27): a metric that reads an input
# at an offset, or a cumulative metric, is refused without exactly one time dimension.
_GRAINS = ("month", "day", "week", "quarter", "year")


def _time_needed(graph: SemanticGraph, name: str) -> list[str]:
    """The time dimensions (``model.dimension__grain``) a request for metric ``name`` can
    group by, one of which it must; empty when it needs none."""
    offsets: list[str] = []
    day_grain = needed = False
    owners: list[str] = []
    for member in metrics_under(graph, name) or [name]:
        metric = graph.metrics.get(member)
        if isinstance(metric, DerivedMetric):
            offsets += list(metric.offsets().values())
        elif isinstance(metric, CumulativeMetric):
            needed = True
            day_grain = day_grain or bool(metric.window_days() or metric.grain_to_date)
        refs = metric_refs(metric) if metric else [member]
        owners += [graph.measure_owner[r] for r in refs if r in graph.measure_owner]
    if not offsets and not needed:
        return []
    grains = ("day",) if day_grain else _GRAINS
    grain = next(
        (g for g in grains if all(offset_grain_problem(o, g) is None for o in offsets)), "day"
    )
    return sorted(
        {
            f"{owner}.{d.name}__{grain}"
            for owner in owners
            for d in graph.models[owner].dimensions.values()
            if d.type == "time"
        }
    )


METRIC_HELP = "Exact metric name, as `list_members` lists it, such as `revenue`."
PERIOD_HELP = f"Format: {PERIOD_FORMATS}."


def _register_prompts(
    mcp: MCPServer, service: SemanticService, principal: Callable[[Context], Principal]
) -> None:
    def authenticated(ctx: Context) -> None:
        # Prompts read no data, but they tell whether a metric name exists: ask for the same
        # credential as `list_members`.
        try:
            principal(ctx)
        except CosmosError as exc:
            raise _invalid(f"{type(exc).__name__}: {exc}") from None

    @mcp.prompt(
        title="Why did it change?",
        description=(
            "Explain why a metric changed between two periods: calls `explain_change` and "
            "presents the split with its evidence."
        ),
    )
    def why_did_it_change(
        metric: Annotated[str, Field(description=METRIC_HELP)],
        before: Annotated[str, Field(description=f"The earlier period. {PERIOD_HELP}")],
        after: Annotated[str, Field(description=f"The later period. {PERIOD_HELP}")],
        ctx: Context,
    ) -> str:
        authenticated(ctx)
        name = _metric(service, metric)
        b_start, b_end, _ = _period("before", before)
        a_start, a_end, _ = _period("after", after)
        if b_end >= a_start:
            raise _invalid("argument `before` must end before `after` starts")
        b_days, a_days = (b_end - b_start).days + 1, (a_end - a_start).days + 1
        lengths = (
            f"The periods differ in length ({b_days} days before, {a_days} days after): say "
            "so when you present the change, since part of it comes from the length of the "
            "periods.\n\n"
            if b_days != a_days
            else ""
        )
        return (
            f"Explain why the metric `{name}` changed between {b_start} to {b_end} (before) "
            f"and {a_start} to {a_end} (after), both days included.\n\n"
            f"{lengths}"
            f"1. Call `explain` with `name` `{name}` to read its definition, owner and "
            "health. `explain_change` explains simple metrics over `sum` and `count` "
            "measures, ratios of them and averages; it refuses distinct counts.\n"
            "2. Call `list_members` and choose one to three dimensions that could explain the "
            "change (categorical dimensions of the metric's model or of a model joined to it, "
            "never personal data).\n"
            f"3. Call `explain_change` with `metric` `{name}`, `before` "
            f"{_span(b_start, b_end)}, `after` {_span(a_start, a_end)} and those "
            "`dimensions`.\n"
            "4. Present the evidence: the value in each period and the total change, then for "
            "each dimension the values with the largest contributions, largest first, and "
            "`other`; for a ratio or an average, say for each whether its `rate` or its `mix` "
            "effect moved it. Use only the numbers the tool returned.\n"
            "5. Cite the formula, the business rules applied, `as_of` and the `query_id`s. "
            "When `evidence.checks.contributions_sum_to_total` is false, say that the split "
            "does not add up to the change and give the caveats' reason. Mention the metric's "
            "health when it is not `healthy`."
        )

    @mcp.prompt(
        title="Explain a number",
        description=(
            "Explain how a metric is computed: calls `explain` and `show_sql`, then lists the "
            "caveats."
        ),
    )
    def explain_a_number(
        metric: Annotated[str, Field(description=METRIC_HELP)],
        ctx: Context,
    ) -> str:
        authenticated(ctx)
        name = _metric(service, metric)
        times = _time_needed(service.engine.graph, name)
        why = "it reads earlier periods or a window, so the request needs one time dimension"
        if len(times) == 1:
            dimensions = f' and `dimensions` ["{times[0]}"] ({why})'
        elif times:
            options = ", ".join(f"`{t}`" for t in times)
            dimensions = f" and exactly one of {options} in `dimensions` ({why})"
        else:
            dimensions = ""
        return (
            f"Explain how the metric `{name}` is computed, for a business reader.\n\n"
            f"1. Call `explain` with `name` `{name}`: give its definition, formula, owner, "
            "source systems and the business rules it depends on.\n"
            f'2. Call `show_sql` with `metrics` ["{name}"]{dimensions} and show the SQL the '
            "engine generates (with the user's row filters already applied), explaining each "
            "part in plain words.\n"
            "3. List the caveats: its `health` and the reasons when it is not `healthy`, "
            "`last_reconciled_at` when it is old or missing, rules whose tests fail, the row "
            "filters that apply to this user, and what the description or the rules leave "
            "out.\n"
            "Do not call `query` unless the user asks for the number itself."
        )

    @mcp.prompt(
        title="KPI review",
        description=(
            "Review the governed metrics for a period against the previous period, with each "
            "metric's owner."
        ),
    )
    def kpi_review(
        period: Annotated[
            str,
            Field(description=f"The period to review, compared with the one before. {PERIOD_HELP}"),
        ],
        ctx: Context,
    ) -> str:
        authenticated(ctx)
        start, end, kind = _period("period", period)
        p_start, p_end = _previous(start, end, kind)
        grain = {"year": "__year", "quarter": "__quarter", "month": "__month"}.get(kind)
        grouping = f", grouped by the same time dimension at `{grain}` grain" if grain else ""
        offset = {"year": "12 months", "quarter": "3 months", "month": "1 month"}.get(kind)
        offsets = (
            f"A derived metric whose input has an `offset` of `{offset}` reads that input in "
            "the previous period: when one exists for a metric, query it too, in the same "
            "request, and check it against the previous period's value."
            if offset
            else "No offset matches a range of days; compare the two queries only."
        )
        return (
            f"Prepare a KPI review of {start} to {end} compared with the previous period, "
            f"{p_start} to {p_end} (days included).\n\n"
            "1. Call `list_members` and take the governed metrics: the `metrics` entries "
            "whose `type` is not `measure`.\n"
            "2. For each one, call `explain` for its owner, its health, its time dimension "
            "and whether a derived metric reads it at an offset (an input with an `offset`).\n"
            "3. Query each metric for both periods, one `query` per period. Filter on the day "
            "of the metric model's time dimension, `<model>.<time_dimension>__day`, never on "
            "the time dimension itself (a timestamp at `<=` a day drops the rest of that "
            'day): `{"dimension": "<model>.<time_dimension>__day", "op": ">=", "value": '
            '"<first day>"}` and the same with `"<="` and the last day, the dates written as '
            f"above{grouping}. {offsets}\n"
            "4. Present a table: metric, owner, value in the period, value in the previous "
            "period, absolute and relative change, health. Use only the numbers the tools "
            "returned; when a tool refuses a metric, leave its cells empty and say why.\n"
            "5. Point out the largest changes, suggest `explain_change` for them, and cite "
            "each `query_id` and `as_of`."
        )


def _check(_principal: Principal, value: Any) -> Any:
    """Metadata requires a valid identity, but does not depend on it."""
    return value
