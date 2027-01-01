"""Evidence envelope (ADR 0008): every answer carries what is needed to verify it.

The envelope states which definitions, rules, policies and data source produced a number,
under which model version and reference date, plus hashes that let anyone replay the query and
check that it still returns the same result. Traceability is not proof of correctness: the
envelope reports rule test results and caveats instead of claiming more than it knows.
"""

from __future__ import annotations

import csv
import datetime as dt
import decimal
import hashlib
import io
import itertools
import json
import math
import os
import re
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from importlib.metadata import PackageNotFoundError, version
from typing import Any

import pyarrow as pa
import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

from cosmos_semantic.compiler import Issue, SemanticGraph
from cosmos_semantic.errors import QueryError
from cosmos_semantic.expressions import REF_RE, USER_RE
from cosmos_semantic.ontology import Glossary, rule_logic, run_rule_tests
from cosmos_semantic.planner import CompiledQuery, Principal, QueryRequest, QueryTrace
from cosmos_semantic.spec import (
    RECOMPUTED_WINDOW_AGGS,
    CumulativeMetric,
    DerivedMetric,
    RatioMetric,
    SimpleMetric,
)

REPRODUCIBILITY_CAVEAT = (
    "Replaying this query with the same model hash and as_of returns the same result only if "
    "the source data has not changed."
)


def engine_version() -> str:
    try:
        return version("cosmos-semantic")
    except PackageNotFoundError:
        return "unknown"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def model_hash(graph: SemanticGraph) -> str:
    """Hash of the compiled project's content; any change to the model changes it."""
    data = graph.project.model_dump(mode="json")
    return _sha256(json.dumps(data, sort_keys=True, ensure_ascii=False))


def sql_hash(sql: str) -> str:
    return _sha256(sql)


def _canonical(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, decimal.Decimal):
        value = float(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        return float(f"{value:.10g}")
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None).isoformat()
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time()).isoformat()
    return value


def result_hash(table: pa.Table) -> str:
    """Order-independent hash of a result, stable across drivers of the same database."""
    return _rows_hash(table.column_names, table.to_pylist())


def _rows_hash(columns: list[str], records: list[dict[str, Any]]) -> str:
    """The hash of rows given as dicts: also how `cosmos verify` recomputes it (DEC-101)."""
    rows = [[_canonical(row[name]) for name in columns] for row in records]
    rows.sort(key=lambda r: json.dumps(r, default=str))
    return _sha256(json.dumps({"columns": columns, "rows": rows}, default=str))


class EvidenceBuilder:
    """Builds envelopes for one compiled model; rule tests run once per model version."""

    def __init__(self, graph: SemanticGraph, *, served_model_hash: str | None = None) -> None:
        self.graph = graph
        self.glossary = Glossary(graph.project)
        # A builder for a model derived from the served one (View as, DEC-109) names the
        # served model in its envelopes.
        self._served_model_hash = served_model_hash

    @cached_property
    def model_hash(self) -> str:
        return self._served_model_hash or model_hash(self.graph)

    @cached_property
    def rule_tests(self) -> dict[tuple[str, dt.date | None], dict[str, Any]]:
        """Test status per rule version."""
        status: dict[tuple[str, dt.date | None], dict[str, Any]] = {}
        for result in run_rule_tests(self.graph.project):
            entry = status.setdefault(
                (result.rule, result.version), {"total": 0, "passed": 0, "failures": []}
            )
            entry["total"] += 1
            entry["passed"] += result.passed
            if not result.passed:
                entry["failures"].append(result.detail)
        return status

    def build(
        self,
        *,
        request: QueryRequest,
        compiled: CompiledQuery,
        principal: Principal,
        data_source: str | None,
        table: pa.Table,
        query_id: str | None = None,
        freshness: list[dict[str, Any]] | None = None,
        check_freshness: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        g = self.graph
        trace = compiled.trace
        caveats = [REPRODUCIBILITY_CAVEAT]
        metrics = [
            self._metric(name) | {"time": self.time(name, request, trace)}
            for name in request.metrics
        ]
        for entry in metrics:
            ignored = trace.shares.get(entry["name"])
            if ignored is None:
                continue
            # A share of the total (DEC-79): the dimensions its denominator ignores. Only on
            # shares, so other envelopes keep their shape.
            entry["denominator_over"] = {"over": "all", "ignores": ignored}
            grouping = ", ".join(f"`{d}`" for d in ignored) or "no dimension (none requested)"
            caveats.append(
                f"`{entry['name']}` is a share of the total: its denominator ignores the "
                f"grouping by {grouping} and is computed over every row the request's filters, "
                "the metric's filter and the row filters keep, so each row reads its share of "
                "that total."
            )
        for item in trace.one_to_many:
            what = ", ".join(item["dimensions"]) or "filters " + ", ".join(item["filters"])
            caveats.append(
                f"{what} is attributed to `{item['base']}` through `{item['via']}`: each "
                f"`{item['base']}` row counts once in every value it relates to, so totals "
                "across those values can exceed the overall total."
            )
        if trace.metric_filters:
            kept = " AND ".join(f["text"] for f in trace.metric_filters)
            caveats.append(
                f"Only the rows where {kept} are returned (metric_filters, applied after "
                "aggregation at the requested grain): a sum of the returned rows is not the "
                "metric's total. A comparison with a NULL value keeps no row."
            )
            shifted = [m["name"] for m in metrics if m["time"] is not None]
            if shifted:
                # DEC-58: the filter removes output rows only, after the window or shift.
                caveats.append(
                    "The metric_filters apply after the running totals, rolling windows and "
                    f"earlier periods of {', '.join(f'`{n}`' for n in shifted)} are computed: "
                    "a row they remove still counts in the window or as the earlier period "
                    "of the rows returned."
                )
        filled = trace.filled_periods
        if filled:
            caveats.append(
                f"Every {filled['grain']} of `{filled['dimension']}` between the bounds of the "
                "date filter is returned (fill_periods), periods with no facts included: count "
                "metrics are 0 there and the other metrics null, and a ratio or derived metric "
                "is computed from those values."
            )
        rules = []
        for name, uses in sorted(trace.rules.items()):
            rule = g.rules[name]
            version = rule.version_at(compiled.rules_as_of or dt.date.today())
            tests = self.rule_tests.get(
                (name, version.effective_from), {"total": 0, "passed": 0, "failures": []}
            )
            status = (
                "untested"
                if tests["total"] == 0
                else "passed"
                if tests["passed"] == tests["total"]
                else "failing"
            )
            if status != "passed":
                caveats.append(f"Rule `{name}` has {status} tests.")
            if not rule.owner or not rule.effective_from:
                caveats.append(f"Rule `{name}` has no owner or effective date.")
            current = version.effective_from == rule.effective_from
            if not current:
                caveats.append(
                    f"Rule `{name}` used its version effective from {version.effective_from}, "
                    f"not the current one (effective from {rule.effective_from})."
                )
            rules.append(
                {
                    "name": name,
                    "kind": rule.kind,
                    "used_as": sorted(uses),
                    "owner": rule.owner,
                    "effective_from": version.effective_from.isoformat()
                    if version.effective_from
                    else None,
                    "current_version": current,
                    "versions": len(rule.history) + 1,
                    "logic": rule_logic(version),
                    "tests": {"status": status, "passed": tests["passed"], "total": tests["total"]},
                    "concepts": [c.concept for c in self.glossary.for_target(f"rule:{name}")],
                }
            )
        dimensions = []
        for column in compiled.columns:
            if column.kind != "dimension":
                continue
            ref = g.resolve_dimension(column.member)
            dim = g.dimension(ref)
            dimensions.append(
                {
                    "member": column.member,
                    "column": column.name,
                    "type": dim.type,
                    "description": dim.description,
                    "rule": ref.name if ref.name in trace.rules else None,
                }
            )
        envelope = {
            "query_id": query_id or new_query_id(),
            "generated_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "engine_version": engine_version(),
            "model_hash": self.model_hash,
            "as_of": compiled.as_of.isoformat() if compiled.as_of else None,
            "rules_as_of": compiled.rules_as_of.isoformat() if compiled.rules_as_of else None,
            "timezone": g.project.timezone or "UTC",
            "data_source": {"name": data_source, "dialect": compiled.dialect},
            "request": request.model_dump(mode="json", exclude_defaults=True),
            "principal": {
                "subject": principal.subject,
                "channel": principal.channel,
                "user_context": principal.user,
            },
            "metrics": metrics,
            "dimensions": dimensions,
            "rules": rules,
            # Conditions on metric values (DEC-29), after the row filters and aggregation.
            "metric_filters": trace.metric_filters,
            # Periods with no facts (DEC-72); absent without `fill_periods`.
            **({"filled_periods": filled} if filled else {}),
            "policies": {
                "row_filters": merge_row_filters(trace.row_filters),
                # Row filters the caller's claims activate that this query does not touch
                # (DEC-83): they do not restrict the numbers.
                "row_filters_not_applied": row_filters_not_applied(g, principal, trace.row_filters),
                # Row filters this query applies to the facts of some requested metrics and
                # not to others (DEC-100): they restrict only part of the answer.
                "row_filters_partially_applied": row_filters_partially_applied(
                    g,
                    {name: self._leaf_measures(name) for name in request.metrics},
                    trace.row_filters,
                    compiled.sql,
                    compiled.dialect,
                ),
                "sensitive_data_blocked_for_agents": principal.is_agent,
            },
            "lineage": {
                "models": compiled.models,
                "joins": trace.joins,
                "one_to_many": trace.one_to_many,
            },
            "sql": {"text": compiled.sql, "hash": sql_hash(compiled.sql)},
            "result": {
                "row_count": table.num_rows,
                "columns": table.column_names,
                "hash": result_hash(table),
            },
            "caveats": caveats,
        }
        for item in envelope["policies"]["row_filters_not_applied"]:
            caveats.append(
                f"row_filter_not_applied: the row filter `{item['model']}.{item['name']}` "
                "does not restrict this answer, because the query does not read "
                f"`{item['model']}` (a row filter applies only where its model takes part). "
                f"Group or filter by a dimension of `{item['model']}` to apply it."
            )
        for item in envelope["policies"]["row_filters_partially_applied"]:
            metrics = ", ".join(f"`{m}`" for m in item["metrics_not_restricted"])
            models = ", ".join(f"`{m}`" for m in item["models_not_restricted"])
            caveats.append(
                f"row_filter_partially_applied: the row filter `{item['model']}.{item['name']}` "
                f"restricts only part of this answer: it does not restrict {metrics}, whose "
                f"facts of {models} are aggregated in this query without joining "
                f"`{item['model']}` (a row filter applies only where its model takes part, in "
                "each part of the query). A row filter declared on the fact model itself "
                "applies to every part of it."
            )
        if freshness:
            # Only when a model the answer reads declares `freshness` (DEC-64), so the other
            # envelopes keep their shape.
            entries = [freshness_entry(item, compiled.as_of) for item in freshness]
            envelope["freshness"] = entries
            warnings = [stale_warning(e) for e in entries if e["stale"]]
            if warnings:
                envelope["warnings"] = warnings
            for entry in entries:
                for item in entry.get("row_filters_not_applied", []):
                    # DEC-91: the freshness query applies the model's own row filters only.
                    caveats.append(
                        f"The data_through of `{entry['model']}` is checked under its own row "
                        f"filters only: `{item['model']}.{item['name']}`, which restricts this "
                        "answer through a join, does not apply to it."
                    )
                if entry["stale"]:
                    caveats.append(
                        f"stale_data: `{entry['model']}` has rows through "
                        f"{entry['data_through']}, {entry['age_days']} days before as_of "
                        f"{compiled.as_of}, older than its freshness max_age of "
                        f"{entry['max_age']}."
                    )
                elif entry.get("error"):
                    caveats.append(
                        f"The freshness of `{entry['model']}` could not be checked: "
                        f"{entry['error']}."
                    )
        if check_freshness:
            # DEC-178: the latest `cosmos check`'s judgment of the models the answer reads,
            # as `data_freshness` gives it (DEC-129). Only when one of them declares
            # `freshness`, so the other envelopes keep their shape.
            envelope["check_freshness"] = check_freshness
        return envelope

    # -- definitions -----------------------------------------------------------

    def _metric(self, name: str) -> dict[str, Any]:
        g = self.graph
        concepts = [c.concept for c in self.glossary.for_target(f"metric:{name}")]
        if name in g.measure_owner:
            owner = g.measure_owner[name]
            measure = g.models[owner].measures[name]
            return {
                "name": name,
                "type": "measure",
                "description": measure.description,
                "formula": self.formula(name),
                "measures": [self._measure(name)],
                "concepts": concepts,
            }
        metric = g.metrics[name]
        entry = {
            "name": name,
            "type": metric.type,
            "description": metric.description,
            "formula": self.formula(name),
            "measures": [self._measure(m) for m in sorted(self._leaf_measures(name))],
            "concepts": concepts,
        }
        if metric.reconciliation is not None:
            # The tolerance reconciliation and check runs use for this metric (DEC-39). Only
            # present when the metric declares one, so other envelopes keep their shape.
            abs_tol, rel_tol = metric.reconciliation.tolerances()
            entry["reconciliation"] = {"abs_tolerance": abs_tol, "rel_tolerance": rel_tol}
        if metric.format is not None:
            # How the metric's values are displayed (DEC-162); only present when declared.
            entry["format"] = metric.format.metadata()
        return entry

    def time(
        self, name: str, request: QueryRequest, trace: QueryTrace | None = None
    ) -> dict[str, Any] | None:
        """The time semantics of a cumulative or offset metric (DEC-37), None for the others.

        ``kind`` is ``grain_to_date`` (``period`` null for a running total over all time),
        ``window`` (``window`` as written and its ``days``, or, for a window in months, null
        ``days`` and its ``months``, DEC-59; with ``from_facts`` true when the
        window is recomputed from the facts of each window, as a distinct count is, DEC-49, and
        an average is, DEC-60, rather than combined from daily values) or ``offset`` (each
        input read at an earlier period, through nested metrics too). ``time_dimension`` and
        ``query_grain``
        are the request's time dimension and its grain. ``filters_applied`` says when the
        request's ``filters`` and the row filters restrict the rows: ``before`` the running
        total, so a filter on the time dimension also leaves out the earlier periods it would
        read; or, for a rolling window (DEC-34), ``time_after``: the filters on the time
        dimension choose the output days and the window still reads the N - 1 days before
        them, while the other filters restrict the facts first. The same holds for a year-,
        quarter-, month-, week- or day-to-date metric (DEC-48): the filters on the time
        dimension choose the output rows and each row still reads its period from the start;
        and for an offset (DEC-54): they choose the output rows and each shifted input still
        reads the whole earlier period. Each is ``before`` only when ``trace`` (the query's)
        shows a filter on its time dimension whose shape the planner could not split. A running
        total over all time stays ``before``. With ``metric_filters`` in the request,
        ``metric_filters_applied`` is ``after`` (DEC-58): they remove output rows once the
        window or shift is computed, so a row they remove still feeds the others.
        """
        g = self.graph
        metric = g.metrics.get(name) if name not in g.measure_owner else None
        if isinstance(metric, CumulativeMetric):
            if metric.window:
                time: dict[str, Any] = {
                    "kind": "window",
                    "window": metric.window,
                    "days": metric.window_days(),
                }
                months = metric.window_months()
                if months is not None:
                    # Only present for a window in months (DEC-59), whose `days` is null.
                    time["months"] = months
                if self._recomputed(metric):
                    # Only present for such a window, so other envelopes keep their shape.
                    time["from_facts"] = True
            else:
                time = {"kind": "grain_to_date", "period": metric.grain_to_date}
        else:
            shifts = self._shifts(name)
            if not shifts:
                return None
            time = {"kind": "offset", "shifts": shifts}
        refs = [g.resolve_dimension(d) for d in request.dimensions]
        times = [r for r in refs if g.dimension(r).type == "time"]
        ref = times[0] if len(times) == 1 else None
        applied = "before"
        if time["kind"] in ("window", "offset") or (
            time["kind"] == "grain_to_date" and time["period"]
        ):
            split = trace.window_filters.get(name) if trace else None
            applied = "before" if split and split["before"] else "time_after"
        time |= {
            "time_dimension": request.dimensions[refs.index(ref)] if ref else None,
            "query_grain": ref.grain if ref else None,
            "filters_applied": applied,
        }
        if request.metric_filters:
            # DEC-58: metric filters keep output rows after the window or shift is computed.
            time["metric_filters_applied"] = "after"
        return time

    def _recomputed(self, metric: CumulativeMetric) -> bool:
        """Whether a rolling window is recomputed from the facts of each window: a distinct
        count (DEC-49) or an average (DEC-60)."""
        owner = self.graph.measure_owner.get(metric.measure)
        if owner is None:
            return False
        return self.graph.models[owner].measures[metric.measure].agg in RECOMPUTED_WINDOW_AGGS

    def _shifts(self, name: str, seen: frozenset[str] = frozenset()) -> list[dict[str, str]]:
        """The inputs read at an earlier period under ``name`` (DEC-18), each with the metric
        that reads it, the input and the offset, and the alias ``expr`` reads it by when it
        has one (DEC-44): ``name``'s own shifts first, in ``expr`` order, then those of the
        metrics it references, depth-first in ``expr`` order, each listed once."""
        g = self.graph
        if name in seen or name in g.measure_owner or name not in g.metrics:
            return []
        metric = g.metrics[name]
        seen = seen | {name}
        refs: list[str] = []
        own: list[dict[str, str]] = []
        if isinstance(metric, RatioMetric):
            refs = [metric.numerator, metric.denominator]
        elif isinstance(metric, DerivedMetric):
            used = list(dict.fromkeys(REF_RE.findall(metric.expr)))
            offsets = metric.offsets()
            aliases = metric.aliases()
            own = [
                {"metric": name, "input": metric.target(ref), "offset": offsets[ref]}
                | ({"alias": ref} if ref in aliases else {})
                for ref in used
                if ref in offsets
            ]
            refs = list(dict.fromkeys(metric.target(ref) for ref in used))
        out = own
        for ref in refs:
            for shift in self._shifts(ref, seen):
                if shift not in out:
                    out.append(shift)
        return out

    def _measure(self, name: str) -> dict[str, Any]:
        owner = self.graph.measure_owner[name]
        measure = self.graph.models[owner].measures[name]
        return {
            "name": name,
            "model": owner,
            "table": self.graph.models[owner].spec.table,
            "agg": measure.agg,
            "expr": measure.expr,
        }

    def _leaf_measures(self, name: str, seen: frozenset[str] = frozenset()) -> set[str]:
        g = self.graph
        if name in g.measure_owner:
            return {name}
        if name in seen or name not in g.metrics:
            return set()
        metric = g.metrics[name]
        refs: list[str] = []
        if isinstance(metric, SimpleMetric | CumulativeMetric):
            refs = [metric.measure]
        elif isinstance(metric, RatioMetric):
            refs = [metric.numerator, metric.denominator]
        elif isinstance(metric, DerivedMetric):
            refs = [metric.target(ref) for ref in REF_RE.findall(metric.expr)]
        out: set[str] = set()
        for ref in refs:
            out |= self._leaf_measures(ref, seen | {name})
        return out

    def formula(self, name: str, seen: frozenset[str] = frozenset()) -> str:
        """The metric's definition expanded down to aggregations over model columns."""
        g = self.graph
        if name in g.measure_owner:
            owner = g.measure_owner[name]
            m = g.models[owner].measures[name]
            if m.expr is None and m.agg == "count":
                return f"COUNT({owner}.*)"
            from cosmos_semantic.expressions import qualify

            column = qualify(m.expr or m.name, owner, "postgres").sql()
            if m.agg == "count_distinct":
                return f"COUNT(DISTINCT {column})"
            return f"{m.agg.upper()}({column})"
        if name in seen:
            return name
        metric = g.metrics[name]
        seen = seen | {name}
        if isinstance(metric, SimpleMetric):
            inner = self.formula(metric.measure, seen)
            return f"{inner} WHERE {metric.filter}" if metric.filter else inner
        if isinstance(metric, RatioMetric):
            num = self.formula(metric.numerator, seen)
            den = self.formula(metric.denominator, seen)
            where = f" WHERE {metric.filter}" if metric.filter else ""
            if metric.denominator_over is not None:
                # A share of the total (DEC-79).
                return f"({num}) / ({den} over all groups){where}"
            return f"({num}) / ({den}){where}"
        if isinstance(metric, DerivedMetric):
            offsets = metric.offsets()

            def part(match) -> str:
                ref = match.group(1)
                inner = f"({self.formula(metric.target(ref), seen)})"
                if ref in offsets:
                    return f"{inner} {offsets[ref]} earlier"
                return inner

            return REF_RE.sub(part, metric.expr)
        if isinstance(metric, CumulativeMetric):
            inner = self.formula(metric.measure, seen)
            if metric.window:
                each = "month" if metric.window_months() is not None else "day"
                if self._recomputed(metric):
                    owner = g.measure_owner[metric.measure]
                    if g.models[owner].measures[metric.measure].agg == "avg":
                        # The window's sum over its count of non-null values (DEC-60), never an
                        # average of daily averages.
                        column = inner.removeprefix("AVG(").removesuffix(")")
                        inner = f"SUM({column}) / COUNT({column})"
                    return f"{inner} recomputed over the {metric.window} ending on each {each}"
                return f"{inner} over the {metric.window} ending on each {each}"
            period = metric.grain_to_date or "all time"
            owner = g.measure_owner.get(metric.measure)
            agg = g.models[owner].measures[metric.measure].agg if owner else None
            running = {"min": "running minimum", "max": "running maximum"}.get(agg, "running total")
            return f"{running} of {inner} within each {period}"
        return name


CONTRIBUTION_CAVEAT = (
    "Each split adds up to the total change: a value present in one period only counts as "
    "zero in the other, and values past the limit are summed into `other`."
)
SHIFT_SHARE_CAVEAT = (
    "A ratio's or an average's change is split per value into a rate effect (the value's own "
    "ratio moved, weighted by its average share of the denominator) and a mix effect (its "
    "share of the denominator moved, weighted by its average ratio), the midpoint shift-share; "
    "they add up to the value's contribution. A value present in one period only is all mix; "
    "one with a numerator but no denominator in a period is all rate. Each dimension splits "
    "the same change into its own rate and mix effects."
)
# How far a split's sum may be from the change of the independent totals when the metric's
# values are floats (summed in a different order by the database), relative to the larger of
# the two periods' values. Integers must match exactly.
CONTRIBUTION_REL_TOLERANCE = 1e-9


def _number(value: Fraction, integral: bool) -> int | float:
    return int(value) if integral and value.denominator == 1 else float(value)


def row_filter_gap_caveat(row_filters: list[str]) -> str:
    """The caveat of an `explain_change` answer whose split a row filter restricts and whose
    totals it does not (DEC-119, after DEC-83). It names the caller's own row filters by
    ``model.name`` only, never a filter's text or another user's filter."""
    names = ", ".join(f"`{name}`" for name in row_filters)
    models = ", ".join(dict.fromkeys(f"`{name.split('.')[0]}`" for name in row_filters))
    return (
        f"row_filter_gap: the row filter {names} restricts the split, which reads "
        f"{models}, but not the periods' totals, which do not (a row filter applies only "
        "where its model takes part). The `row_filter_gap` line of each split is the part of "
        "the totals outside the split's rows (each total minus the sum of the split's "
        "values), so each split and that line add up to the totals and to the change; "
        "`contributions_sum_to_total` checks the split's values alone. Filter by a dimension "
        f"of {models} to restrict the totals too."
    )


def change_evidence(
    grids: dict[str, dict[str, Any]],
    totals_evidence: dict[str, dict[str, Any]],
    *,
    totals: dict[str, Fraction],
    splits: dict[str, list[Fraction]],
    integral: bool,
    shift_share: bool = False,
    row_filter_gap: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The evidence of an `explain_change` answer (DEC-63): the envelopes of its four queries
    (each a `query` envelope, replayable by its `query_id`): per period, the metric grouped by
    the dimensions (``grids``) and the metric alone (``totals_evidence``, whose values are
    ``totals``).

    ``contributions_sum_to_total`` checks, for every dimension, that the contributions of all
    its values (``splits``, exact) add up to the change of the independent totals: exactly for
    integers, within ``CONTRIBUTION_REL_TOLERANCE`` of the larger period value for floats. A
    mismatch is not refused: the check fails and a caveat names the dimensions. A ratio or an
    average (``shift_share``, DEC-84) adds the caveat on its rate and mix effects.

    ``row_filter_gap`` (DEC-119), given only when the caller's row filters restrict the grouped
    queries but not the totals and the two differ, is ``{"change", "row_filters"}``: the exact
    change of the part of the totals outside the split's rows, and the names of the row
    filters responsible (``model.name``, the caller's own, as ``policies.row_filters`` shows
    them). It adds ``checks.contributions.row_filter_gap`` and the `row_filter_gap` caveat;
    the check itself is unchanged and still checks the split's values alone."""
    total_change = totals["after"] - totals["before"]
    tolerance = 0.0 if integral else CONTRIBUTION_REL_TOLERANCE
    allowed = Fraction(tolerance) * max(abs(totals["before"]), abs(totals["after"]))
    by_dimension = {}
    for dim, changes in splits.items():
        summed = sum(changes, Fraction(0))
        by_dimension[dim] = {
            "sum": int(summed) if integral else float(summed),
            "passed": abs(summed - total_change) <= allowed,
        }
    passed = all(d["passed"] for d in by_dimension.values())
    queries = {
        "before": grids["before"],
        "after": grids["after"],
        "before_total": totals_evidence["before"],
        "after_total": totals_evidence["after"],
    }
    caveats = [CONTRIBUTION_CAVEAT, *([SHIFT_SHARE_CAVEAT] if shift_share else [])]
    for envelope in queries.values():
        caveats += [c for c in envelope["caveats"] if c not in caveats]
    if not passed:
        failed = ", ".join(f"`{d}`" for d, c in by_dimension.items() if not c["passed"])
        caveats.append(
            f"The contributions of {failed} do not add up to the change of the periods' "
            "totals; the split does not fully explain the change."
        )
    if row_filter_gap is not None:
        caveats.append(row_filter_gap_caveat(row_filter_gap["row_filters"]))
    first = grids["before"]
    warnings: list[dict[str, Any]] = []
    for envelope in queries.values():
        warnings += [w for w in envelope.get("warnings", []) if w not in warnings]
    out = {
        "query_ids": {side: envelope["query_id"] for side, envelope in queries.items()},
        "model_hash": first["model_hash"],
        "as_of": first["as_of"],
        "rules_as_of": first["rules_as_of"],
        "data_source": first["data_source"],
        "metric": first["metrics"][0],
        "rules": first["rules"],
        "policies": first["policies"],
        "checks": {
            "contributions_sum_to_total": passed,
            "contributions": {
                "total_change": int(total_change) if integral else float(total_change),
                "relative_tolerance": tolerance,
                "by_dimension": by_dimension,
                **(
                    {"row_filter_gap": _number(row_filter_gap["change"], integral)}
                    if row_filter_gap is not None
                    else {}
                ),
            },
        },
        "queries": queries,
        "caveats": caveats,
    }
    if warnings:
        # The `stale_data` warnings of the four queries (DEC-64), each listed once.
        out["warnings"] = warnings
    return out


def freshness_entry(item: dict[str, Any], as_of: dt.date | None) -> dict[str, Any]:
    """A model's freshness in the evidence (DEC-64): ``data_through`` (the latest local day
    with rows of the model under its own row filters for the caller, ISO date), ``age_days``
    (days from it to ``as_of``) and ``stale`` (``age_days`` above ``max_age``). Both are null
    when no row passes those filters or the freshness query failed (``error``). The query
    reads no day after ``as_of``; a later ``data_through`` is reported as an error rather
    than as a negative age."""
    item = dict(item)
    through = item.get("data_through")
    age = None
    if through is not None and as_of is not None:
        age = (as_of - dt.date.fromisoformat(through)).days
        if age < 0:
            item["error"] = f"data_through {through} is after as_of {as_of}"
            through = age = None
    entry = {
        "model": item["model"],
        "time_dimension": item["time_dimension"],
        "max_age": item["max_age"],
        "data_through": through,
        "age_days": age,
        "stale": None if age is None else age > item["max_age_days"],
    }
    for key in ("error", "sql", "row_filters_not_applied"):
        if key in item:
            entry[key] = item[key]
    return entry


def stale_warning(entry: dict[str, Any]) -> dict[str, Any]:
    """The ``stale_data`` warning of a stale model, as a code with parameters (DEC-64)."""
    return {
        "code": "stale_data",
        "model": entry["model"],
        "data_through": entry["data_through"],
        "age_days": entry["age_days"],
        "max_age": entry["max_age"],
    }


def merge_row_filters(applied: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per row filter, listing every CTE where it was applied."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for item in applied:
        key = (item["model"], item["name"])
        entry = merged.setdefault(
            key, {k: v for k, v in item.items() if k != "applied_in"} | {"applied_in": []}
        )
        if item["applied_in"] not in entry["applied_in"]:
            entry["applied_in"].append(item["applied_in"])
    return list(merged.values())


def row_filters_not_applied(
    graph: SemanticGraph, principal: Principal, applied: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The row filters that ``principal``'s claims activate but that a query did not apply
    (DEC-83), because their model takes no part in it: ``{"model", "name", "user_fields"}``
    as in ``policies.row_filters``, in model order. A filter is activated when it reads at
    least one `$user` field and the caller has a value for every field it reads, so the list
    names only the caller's own restrictions, with the caller's own values: never a filter on
    a claim the caller does not carry, a filter without `$user` fields, or a filter's text."""
    done = {(item["model"], item["name"]) for item in applied}
    out = []
    for model, node in graph.models.items():
        for row_filter in node.spec.row_filters:
            fields = list(dict.fromkeys(USER_RE.findall(row_filter.filter)))
            if not fields or (model, row_filter.name) in done:
                continue
            if any(principal.user.get(f) is None for f in fields):
                continue
            out.append(
                {
                    "model": model,
                    "name": row_filter.name,
                    "user_fields": {f: principal.user[f] for f in fields},
                }
            )
    return out


def row_filters_partially_applied(
    graph: SemanticGraph,
    leaves: dict[str, set[str]],
    applied: list[dict[str, Any]],
    sql: str,
    dialect: str,
) -> list[dict[str, Any]]:
    """The row filters a query applies to the facts of some requested metrics and not to
    others (DEC-100): ``{"model", "name", "user_fields", "metrics_not_restricted",
    "models_not_restricted"}``, in the order of ``policies.row_filters``.

    Reach is decided per aggregation CTE, not per model: the planner builds several CTEs of
    one model (the aggregate, earlier periods, look-backs, period starts, the facts of a
    distinct window), each with its own joins, and the trace's ``applied_in`` names the CTEs
    a filter restricted. A metric is not restricted when any aggregation CTE it reads, read
    from the compiled SQL, was built without the filter, so a derived metric over two models
    is listed when the filter reaches only one of them. A filter applied only in a bridge
    does not count as reaching its CTE, as the bridge is left-joined to the facts: the
    metrics reading that CTE are listed. When the CTEs of a metric
    cannot be identified, every aggregation CTE of its models counts, and when the SQL cannot
    be read at all the metric is listed: the answer never claims a restriction it cannot
    show. ``user_fields`` are the values ``policies.row_filters`` already shows the caller;
    nothing else is named."""
    owners = {name: {graph.measure_owner[m] for m in measures} for name, measures in leaves.items()}
    sources = _metric_sources(graph, owners, sql, dialect)
    used: set[str] = set().union(*(s for s in sources.values() if s is not None))
    # Unreadable SQL: the CTEs the trace names for the metrics' models stand for the answer.
    unknown = set().union(*(owners[n] for n, s in sources.items() if s is None))
    used |= {
        cte
        for item in applied
        if _cte_model(graph, cte := item["applied_in"].lower().split(" bridge via ")[0]) in unknown
    }
    out = []
    for item in merge_row_filters(applied):
        labels = {label.lower() for label in item["applied_in"]}
        reached = {label for label in labels if " bridge via " not in label} & used
        bridged = {label.split(" bridge via ")[0] for label in labels} & used
        if not reached and not bridged:
            continue
        missed = [name for name, ctes in sources.items() if ctes is None or not ctes <= reached]
        if not missed:
            continue
        models: set[str] = set()
        for name in missed:
            ctes = sources[name]
            if ctes is None:
                models |= owners[name]
            else:
                models |= {m for c in ctes - reached if (m := _cte_model(graph, c)) is not None}
        out.append(
            {
                "model": item["model"],
                "name": item["name"],
                "user_fields": item["user_fields"],
                "metrics_not_restricted": missed,
                "models_not_restricted": sorted(models),
            }
        )
    return out


def _metric_sources(
    graph: SemanticGraph, owners: dict[str, set[str]], sql: str, dialect: str
) -> dict[str, set[str] | None]:
    """The aggregation CTEs (lower-cased) each requested metric reads in the compiled SQL
    (DEC-100), following the window and running-total CTEs down to the aggregates they read;
    None for every metric when the SQL cannot be parsed, so every metric is listed: the check
    fails closed, never an empty list."""
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except (ParseError, TokenError, ValueError, RecursionError):
        # RecursionError: a request filter nested deeper than sqlglot's parser can follow.
        return dict.fromkeys(owners)
    ctes = {cte.alias_or_name.lower(): cte.this for cte in tree.find_all(exp.CTE)}
    aggregates = {name for name in ctes if _cte_model(graph, name) is not None}

    def reads(start: str) -> set[str]:
        # Iterative walk with one visited set: a chain of CTEs of any length cannot exhaust
        # the stack, and a CTE read by several others is followed once.
        out: set[str] = set()
        seen = {start}
        stack = [start]
        while stack:
            name = stack.pop()
            if name in aggregates:
                out.add(name)
                continue
            for table in ctes[name].find_all(exp.Table):
                ref = table.name.lower()
                if not table.db and ref in ctes and ref not in seen:
                    seen.add(ref)
                    stack.append(ref)
        return out

    projections = {
        p.alias_or_name.lower(): p for p in (tree.selects if isinstance(tree, exp.Select) else [])
    }
    sources: dict[str, set[str] | None] = {}
    for name, models in owners.items():
        projection = projections.get(name.lower())
        tables = {c.table.lower() for c in projection.find_all(exp.Column)} if projection else set()
        if tables and tables <= set(ctes):
            sources[name] = set().union(*(reads(t) for t in tables))
        else:
            # Not identified: every aggregation CTE of the metric's models.
            sources[name] = {c for c in aggregates if _cte_model(graph, c) in models}
    return sources


def _cte_model(graph: SemanticGraph, label: str) -> str | None:
    """The model whose facts a planner CTE aggregates, from its name (DEC-100): an aggregate
    ``<model>_agg[_...]`` or the facts of a measure ``<measure>_facts[_...]``; None for the
    other CTEs (windows, running totals, dimensions)."""
    cte = label.lower()
    for model in sorted(graph.models, key=len, reverse=True):
        if cte == f"{model}_agg" or cte.startswith(f"{model}_agg_"):
            return model
    for measure in sorted(graph.measure_owner, key=len, reverse=True):
        if cte == f"{measure}_facts" or cte.startswith(f"{measure}_facts_"):
            return graph.measure_owner[measure]
    return None


def row_filter_gaps(graph: SemanticGraph) -> list[Issue]:
    """Warnings for `cosmos validate` (DEC-83): a model with measures joins a model with row
    filters, and no row filter of its own brings that model into its queries. A query on it
    that does not group or filter by the joined model is then not restricted by those filters,
    since a row filter applies only where its model takes part. The fix is to declare the
    filter on the model with measures, referencing the joined model's dimensions."""
    issues = []
    for name, node in graph.models.items():
        if not node.measures:
            continue
        covered = _joined_by_own_filters(graph, name)
        for target in sorted(graph.reachable(name) - covered):
            filters = graph.models[target].spec.row_filters
            if not filters:
                continue
            names = ", ".join(f"`{f.name}`" for f in filters)
            example = REF_RE.sub(
                lambda m, t=target: m.group(0) if "." in m.group(1) else f"{{{t}.{m.group(1)}}}",
                filters[0].filter,
            )
            issues.append(
                Issue(
                    "warning",
                    f"semantic_models.{name}",
                    f"joins `{target}`, whose row filters ({names}) apply only when a query "
                    f"reads `{target}`: a query on `{name}` that does not group or filter by "
                    f"`{target}` is not restricted by them. To restrict `{name}` too, declare "
                    f'the filter on `{name}` with `{target}` references, such as `filter: "'
                    f'{example}"` (see docs/architecture.md)',
                )
            )
    return issues


def _joined_by_own_filters(graph: SemanticGraph, base: str) -> set[str]:
    """``base`` and the models a query on it alone joins because of row filters: those its
    own row filters reference, and so on through theirs, as the planner adds them."""
    covered, pending = {base}, [base]
    while pending:
        model = pending.pop()
        for row_filter in graph.models[model].spec.row_filters:
            for ref in REF_RE.findall(row_filter.filter):
                try:
                    target = graph.resolve_dimension(ref, context=model).model
                    path = graph.join_path(base, target)
                except QueryError:
                    continue
                for edge in path:
                    if edge.target not in covered:
                        covered.add(edge.target)
                        pending.append(edge.target)
    return covered


def new_query_id() -> str:
    return f"q_{uuid.uuid4().hex[:20]}"


# -- signed evidence (DEC-101) -----------------------------------------------------------------
#
# With an Ed25519 private key in COSMOS_EVIDENCE_SIGNING_KEY, every `query` envelope carries
# `signature: {alg, key_id, value}` over its canonical JSON (the envelope without `signature`),
# so an exported answer can be checked offline with `cosmos verify`. The key is read from the
# environment only and is never logged or returned; an unusable key fails at startup without
# being shown. Without the variable, answers are unchanged byte for byte.

SIGNING_KEY_ENV = "COSMOS_EVIDENCE_SIGNING_KEY"
SIGNING_KEY_ID_ENV = "COSMOS_EVIDENCE_KEY_ID"
SIGNATURE_ALG = "Ed25519"
CRYPTOGRAPHY_MISSING = (
    "signed evidence needs the `cryptography` package; install the `server` extra "
    "(pip install 'cosmos-semantic[server]')"
)
# An ISO date or timestamp, as a JSON answer writes the dates and timestamps of its rows.
_ISO_DATETIME_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}(:?\d{2})?)?)?"
)
# Integral floats below this size are written as integers in the canonical JSON, as JavaScript
# writes them, so an envelope saved by the console verifies like the one the API returned.
_MAX_EXACT_INTEGER = 2**53


class SignatureError(Exception):
    """The signature cannot be checked: no `cryptography`, an unusable public key, or no
    signature in the envelope. Never carries key material."""


class DuplicateKeyError(ValueError):
    """Evidence JSON with an object that repeats a key (DEC-193): parsers disagree on which
    value wins, so a signed answer could read one way here and another way elsewhere."""

    def __init__(self, key: str) -> None:
        super().__init__(f"evidence JSON has a duplicate key: {json.dumps(key)}")
        self.key = key


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise DuplicateKeyError(key)
        obj[key] = value
    return obj


# The most characters of a rejected number an error message quotes.
MAX_LITERAL_SHOWN = 40


class NonFiniteNumberError(ValueError):
    """Evidence JSON with the literal `NaN`, `Infinity` or `-Infinity`, or a number too large
    for a float such as `1e400` (DEC-201). The literals are not JSON, so other parsers fail on
    them or read them differently; an overflowing number reads as infinity, which the canonical
    JSON writes as null, so it would verify against a signature made over null. The server never
    writes either (it writes a non-finite number as null)."""

    def __init__(self, literal: str) -> None:
        # The literal comes from the file: an overflowing number can be any length.
        shown = literal if len(literal) <= MAX_LITERAL_SHOWN else literal[:MAX_LITERAL_SHOWN] + "…"
        super().__init__(f"evidence JSON has a non-finite number: {shown}")
        self.literal = literal


# Arrays and objects nested deeper than this are refused (DEC-201). Evidence is a few levels
# deep; past about a thousand, Python's json fails with RecursionError, and well before that
# the recursive steps after parsing (the canonical JSON, the row hash) would.
MAX_EVIDENCE_DEPTH = 200


class NestingTooDeepError(ValueError):
    """Evidence JSON whose arrays or objects are nested deeper than `MAX_EVIDENCE_DEPTH`, or
    than the parser can follow (DEC-201)."""

    def __init__(self) -> None:
        super().__init__("evidence JSON is nested too deeply")


def _reject_non_finite(literal: str) -> Any:
    raise NonFiniteNumberError(literal)


def _finite_float(literal: str) -> float:
    value = float(literal)
    if math.isinf(value):  # an overflowing number such as 1e400; NaN cannot be written
        raise NonFiniteNumberError(literal)
    return value


def _check_depth(value: Any) -> None:
    """NestingTooDeepError when ``value`` nests lists or dicts deeper than
    `MAX_EVIDENCE_DEPTH`. Iterative, so it cannot itself run out of stack."""
    stack = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, dict):
            children = item.values()
        elif isinstance(item, list):
            children = item
        else:
            continue
        if depth >= MAX_EVIDENCE_DEPTH:
            raise NestingTooDeepError()
        stack.extend((child, depth + 1) for child in children)


def loads_evidence(text: str) -> Any:
    """Evidence JSON text (an answer or an envelope) as Python values, for verification.
    DuplicateKeyError when any object, at any depth, repeats a key; NonFiniteNumberError on the
    literals `NaN`, `Infinity` and `-Infinity` and on numbers that overflow a float (`1e400`); NestingTooDeepError when arrays or objects are
    nested deeper than `MAX_EVIDENCE_DEPTH` (or than the parser can follow); ValueError when
    the text is not JSON."""
    try:
        data = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
            parse_float=_finite_float,
        )
    except RecursionError:
        raise NestingTooDeepError() from None
    _check_depth(data)
    return data


def json_ready(value: Any) -> Any:
    """``value`` as plain JSON types, as the API and MCP send it: dates as ISO text, decimals as
    floats, non-finite floats as null, bytes as hex, anything else as text."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, dict):
        return {str(k): json_ready(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [json_ready(v) for v in value]
    if isinstance(value, decimal.Decimal):
        value = float(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _canonical_numbers(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _canonical_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_canonical_numbers(v) for v in value]
    if isinstance(value, float) and value.is_integer() and abs(value) < _MAX_EXACT_INTEGER:
        return int(value)
    return value


def canonical_json(envelope: dict[str, Any]) -> bytes:
    """The bytes an evidence signature covers: the envelope without its top-level `signature`,
    as JSON with keys sorted, no whitespace, non-ASCII characters as UTF-8 (not escaped), and
    integral floats below 2**53 written as integers (1.0 as 1)."""
    body = {k: v for k, v in envelope.items() if k != "signature"}
    text = json.dumps(
        _canonical_numbers(json_ready(body)),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return text.encode("utf-8")


def _ed25519() -> Any:
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError:
        raise SignatureError(CRYPTOGRAPHY_MISSING) from None
    return ed25519


def public_key_id(public_key: Any) -> str:
    """The default `key_id`: `ed25519:` and the first 16 hex digits of the SHA-256 of the raw
    32-byte public key."""
    from cryptography.hazmat.primitives import serialization

    raw = public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return f"ed25519:{hashlib.sha256(raw).hexdigest()[:16]}"


def _pem(text: str) -> bytes:
    text = text.strip()
    if "\\n" in text and "\n" not in text:
        # A PEM written on one line of an environment file, with `\n` escapes.
        text = text.replace("\\n", "\n")
    return text.encode("utf-8")


class EvidenceSigner:
    """Signs evidence envelopes with an Ed25519 private key."""

    def __init__(self, private_key: Any, key_id: str | None = None) -> None:
        self._private_key = private_key
        self.key_id = key_id or public_key_id(private_key.public_key())

    def __repr__(self) -> str:
        return f"EvidenceSigner(key_id={self.key_id!r})"

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> EvidenceSigner | None:
        """The signer of ``COSMOS_EVIDENCE_SIGNING_KEY`` (an unencrypted Ed25519 private key in
        PEM), with ``COSMOS_EVIDENCE_KEY_ID`` as its `key_id` when set; None without the key.
        An unusable key is a ModelError that never shows the value."""
        from cosmos_semantic.errors import ModelError

        env = os.environ if environ is None else environ
        raw = env.get(SIGNING_KEY_ENV) or ""
        if not raw.strip():
            return None
        try:
            ed25519 = _ed25519()
        except SignatureError:
            raise ModelError(f"{SIGNING_KEY_ENV} is set, but {CRYPTOGRAPHY_MISSING}") from None
        from cryptography.hazmat.primitives import serialization

        try:
            key = serialization.load_pem_private_key(_pem(raw), password=None)
        except Exception:  # noqa: BLE001 - a parse error is never shown, it may quote the key
            key = None
        if not isinstance(key, ed25519.Ed25519PrivateKey):
            raise ModelError(
                f"{SIGNING_KEY_ENV} is not an unencrypted Ed25519 private key in PEM "
                "(BEGIN PRIVATE KEY); its value is not shown. Generate one with "
                "`openssl genpkey -algorithm ed25519 -out key.pem`"
            )
        return cls(key, (env.get(SIGNING_KEY_ID_ENV) or "").strip() or None)

    def sign(self, envelope: dict[str, Any]) -> dict[str, Any]:
        """The envelope as plain JSON types, with its `signature`."""
        import base64

        signed = json_ready({k: v for k, v in envelope.items() if k != "signature"})
        value = self._private_key.sign(canonical_json(signed))
        signed["signature"] = {
            "alg": SIGNATURE_ALG,
            "key_id": self.key_id,
            "value": base64.b64encode(value).decode("ascii"),
        }
        return signed


def load_public_key(pem: bytes) -> Any:
    """An Ed25519 public key from PEM (BEGIN PUBLIC KEY); SignatureError otherwise."""
    ed25519 = _ed25519()
    from cryptography.hazmat.primitives import serialization

    try:
        key = serialization.load_pem_public_key(pem)
    except Exception:  # noqa: BLE001
        key = None
    if not isinstance(key, ed25519.Ed25519PublicKey):
        raise SignatureError(
            "the public key is not an Ed25519 public key in PEM (BEGIN PUBLIC KEY); derive it "
            "from the private key with `openssl pkey -in key.pem -pubout -out key.pub`"
        )
    return key


def signature_valid(envelope: dict[str, Any], public_key: Any) -> bool:
    """Whether the envelope's `signature` was made with the private key of ``public_key`` over
    its canonical JSON. SignatureError when the envelope carries no Ed25519 signature.

    Parse the envelope from text with `loads_evidence`, which rejects duplicate keys
    (DEC-193): a dict cannot show which of two repeated keys the JSON text held."""
    import base64
    import binascii

    from cryptography.exceptions import InvalidSignature

    signature = envelope.get("signature")
    if not isinstance(signature, dict) or "value" not in signature:
        raise SignatureError("the evidence is not signed (it has no `signature`)")
    if signature.get("alg") != SIGNATURE_ALG:
        raise SignatureError(f"unsupported signature algorithm {signature.get('alg')!r}")
    try:
        value = base64.b64decode(str(signature["value"]), validate=True)
        public_key.verify(value, canonical_json(envelope))
    except (InvalidSignature, binascii.Error, ValueError, TypeError):
        return False
    return True


def _decode_cell(value: Any, parse_dates: bool) -> Any:
    if parse_dates and isinstance(value, str) and _ISO_DATETIME_RE.fullmatch(value):
        try:
            return dt.datetime.fromisoformat(value)
        except ValueError:
            return value
    return value


def rows_match_result_hash(evidence: dict[str, Any], rows: list[dict[str, Any]]) -> bool:
    """Whether the JSON ``rows`` of an answer hash to its evidence's `result.hash`, computed as
    `result_hash` computes it. JSON writes dates and timestamps as text, so the rows are read
    three ways: ISO text as timestamps in the columns of time dimensions, in every column, and
    as it is; a match on any of them counts, each being a reading of the same rows."""
    result = evidence.get("result") or {}
    columns, expected = result.get("columns"), result.get("hash")
    if not isinstance(columns, list) or not isinstance(expected, str):
        return False
    if not all(isinstance(c, str) for c in columns):
        return False
    # Each row must have exactly the signed columns: an extra or missing field is a change.
    if not all(isinstance(row, dict) and set(row) == set(columns) for row in rows):
        return False
    times = {d.get("column") for d in evidence.get("dimensions") or [] if d.get("type") == "time"}
    readings = ({c for c in columns if c in times}, set(columns), set())
    try:
        for parsed in readings:
            decoded = [{c: _decode_cell(row[c], c in parsed) for c in columns} for row in rows]
            if _rows_hash(columns, decoded) == expected:
                return True
    except (KeyError, TypeError, AttributeError):
        return False
    return False


# -- CSV answers (DEC-115) -----------------------------------------------------------------
# `cosmos verify answer.csv --evidence answer-evidence.json` recomputes `result.hash` from the
# CSV the console's "Download CSV" writes (DEC-94, `console/lib/download.ts`): UTF-8 with a
# byte order mark, RFC 4180 fields, a header of the column labels (the requested member, such
# as `orders.status`), null as an empty cell, and a single quote before any text that starts
# with `=`, `+`, `-`, `@`, a tab, CR or LF and is not a plain number (the formula guard). The
# rows went through JSON first, so a CSV cell is the text of a JSON value. A cell's type is not
# in the file, and the evidence records only the type of each dimension (a metric is a
# number), so each column is read in the ways its cells allow, the declared type first, and a
# match on any combination counts, as `rows_match_result_hash` does for JSON.

CSV_BOM = "﻿"
# `neutralizeFormula` in console/lib/download.ts: a text it prefixes with a single quote.
_FORMULA_START = re.compile(r"[=+\-@\t\r\n]")
# Written without nested quantifiers that can match the same digits two ways, so a long cell
# cannot make the match quadratic (the same language as the console's `PLAIN_NUMBER`).
_PLAIN_NUMBER = re.compile(r"-?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", re.ASCII)
# Numbers and booleans exactly as JavaScript's `String()` writes them, as the console does
# (and the server's CSV, DEC-113): `-12`, `0.5`, `1e-7`, `1.5e+21`, `true`, `false`.
_INT_TEXT = re.compile(r"-?(0|[1-9]\d*)", re.ASCII)
_FLOAT_TEXT = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?(e[+-][1-9]\d*)?", re.ASCII)
_BOOL_TEXT = {"true": 1, "false": 0}  # `_canonical` hashes a boolean as 1 or 0
# A cell longer than this is read as text only: no number, date or boolean is that long, and
# parsing a huge cell as a number would cost time (or fail, past Python's int digit limit).
MAX_TYPED_CELL = 64
# The most combinations of column readings tried, and the most cells hashed over all of them,
# before the rows are reported as not verified (exit 3): a bound on the time `verify` takes.
MAX_CSV_READINGS = 1024
MAX_CSV_CELL_WORK = 20_000_000


def formula_guarded(text: str) -> bool:
    """Whether the console's CSV writes ``text`` with a leading single quote: it starts with a
    character a spreadsheet would run as a formula and is not a plain number."""
    return bool(_FORMULA_START.match(text)) and not _PLAIN_NUMBER.fullmatch(text)


def unguard_formula(cell: str) -> str:
    """A CSV text cell with the formula guard taken off: the leading quote of a guarded text."""
    if cell.startswith("'") and formula_guarded(cell[1:]):
        return cell[1:]
    return cell


def read_csv_answer(text: str) -> tuple[list[str], list[list[str]]]:
    """The header and the rows of an answer CSV (RFC 4180, an optional byte order mark).
    ValueError when the text is not a CSV with a header."""
    if text.startswith(CSV_BOM):
        text = text[len(CSV_BOM) :]
    try:
        records = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except csv.Error as exc:
        raise ValueError(f"not a valid CSV: {exc}") from None
    if not records or not records[0]:
        raise ValueError("the CSV has no header")
    return records[0], records[1:]


@dataclass(frozen=True)
class CsvCheck:
    """The outcome of checking CSV rows against a signed `result.hash`.

    ``status`` is ``match``; ``changed`` (the header, a row or a value differs, exit 1);
    ``truncated`` (fewer rows than the signed `row_count`, exit 3); or ``unverifiable`` (no
    reading matches, but the CSV lost information the server hashed, so a change cannot be
    told apart, exit 3). ``detail`` says why, in a sentence fragment."""

    status: str
    detail: str
    rows: int


def _texts(cells: list[str], guard: bool, empty: Any) -> list[Any]:
    return [empty if c == "" else unguard_formula(c) if guard else c for c in cells]


def _parsed(cells: list[str], parse: Callable[[str], Any]) -> list[Any] | None:
    out = []
    for cell in cells:
        if cell == "":
            out.append(None)
            continue
        value = parse(cell)
        if value is None:
            return None
        out.append(value)
    return out


def _int(cell: str) -> int | None:
    if len(cell) > MAX_TYPED_CELL or not _INT_TEXT.fullmatch(cell):
        return None
    return int(cell)


def _float(cell: str) -> float | None:
    if len(cell) > MAX_TYPED_CELL or not _FLOAT_TEXT.fullmatch(cell):
        return None
    return float(cell)


def _negative_zero(cell: str) -> float | None:
    """A float with `0` read as -0.0: JavaScript writes -0 as `0`, while the hash keeps it."""
    value = _float(cell)
    return -0.0 if value == 0 else value


def _bool(cell: str) -> int | None:
    return _BOOL_TEXT.get(cell)


def _time(cell: str) -> dt.datetime | None:
    if len(cell) > MAX_TYPED_CELL or not cell.isascii():
        return None
    value = _decode_cell(cell, True)
    return value if isinstance(value, dt.datetime) else None


def _csv_readings(kind: str, cells: list[str]) -> list[list[Any]]:
    """The ways one column's cells can be read back to the values the server hashed, the most
    likely first for the column's declared ``kind`` (a dimension type, or ``metric``)."""
    numbers = [_parsed(cells, _int), _parsed(cells, _float)]
    if "0" in cells:
        numbers.append(_parsed(cells, _negative_zero))
    texts: list[list[Any]] = []
    if kind != "metric":  # a metric is always a number
        guards = (True, False) if any(unguard_formula(c) != c for c in cells) else (True,)
        empties = (None, "") if "" in cells else (None,)
        texts = [_texts(cells, g, e) for g in guards for e in empties]
    times, bools = [_parsed(cells, _time)], [_parsed(cells, _bool)]
    order = {
        "metric": numbers,
        "number": numbers + texts,
        "time": times + texts + numbers,
        "boolean": bools + numbers + texts,
    }.get(kind, texts + numbers + times + bools)
    return [reading for reading in order if reading is not None]


def _hash_columns(columns: list[str], values: tuple[list[Any], ...]) -> str:
    """`_rows_hash` of rows given column by column, already canonical."""
    rows = [list(row) for row in zip(*values, strict=True)] if values else []
    rows.sort(key=lambda r: json.dumps(r, default=str))
    return _sha256(json.dumps({"columns": columns, "rows": rows}, default=str))


def _ranked(sizes: list[int]) -> Iterator[tuple[int, ...]]:
    """Every combination of one reading index per column, by the sum of the indexes: the
    combinations of the most likely readings (index 0 is the declared type's) first."""

    if 0 in sizes:  # a column no reading fits: no combination
        return
    # The most the columns from i on can add, so a branch that cannot reach the sum stops.
    room = [sum(size - 1 for size in sizes[i:]) for i in range(len(sizes) + 1)]

    def spread(i: int, left: int) -> Iterator[tuple[int, ...]]:
        if left > room[i]:
            return
        if i == len(sizes):
            yield ()
            return
        for k in range(min(left, sizes[i] - 1) + 1):
            for rest in spread(i + 1, left - k):
                yield (k, *rest)

    for total in range(room[0] + 1):
        yield from spread(0, total)


def csv_rows_match_result_hash(
    evidence: dict[str, Any], header: list[str], rows: list[list[str]]
) -> CsvCheck:
    """Whether the rows of an answer CSV hash to the evidence's `result.hash`, as
    `result_hash` computes it (see the comment above `CSV_BOM`)."""
    result = evidence.get("result") or {}
    columns, expected = result.get("columns"), result.get("hash")
    row_count = result.get("row_count")
    if (
        not isinstance(columns, list)
        or not all(isinstance(c, str) for c in columns)
        or not isinstance(expected, str)
    ):
        return CsvCheck("changed", "the evidence has no signed result columns and hash", 0)
    dimensions = [d for d in evidence.get("dimensions") or [] if isinstance(d, dict)]
    labels = {c: c for c in columns}
    for dim in dimensions:
        if dim.get("column") in labels and isinstance(dim.get("member"), str):
            labels.setdefault(dim["member"], dim["column"])
    named = [labels.get(unguard_formula(h)) for h in header]
    if None in named or sorted(named) != sorted(columns):  # type: ignore[type-var]
        return CsvCheck(
            "changed",
            f"the header names {len(header)} columns that are not the signed "
            f"{len(columns)} result columns ({', '.join(columns)})",
            len(rows),
        )
    width = len(header)
    for number, row in enumerate(rows, start=2):
        if not row and width == 1:
            row.append("")  # a lone null cell is an empty line
        if len(row) != width:
            return CsvCheck(
                "changed", f"line {number} has {len(row)} fields, the header {width}", len(rows)
            )
    if isinstance(row_count, int) and len(rows) < row_count:
        return CsvCheck(
            "truncated",
            f"the CSV has {len(rows)} of the {row_count} signed rows (an answer cut at its "
            "row limit, or rows removed)",
            len(rows),
        )
    if len(rows) != row_count:
        return CsvCheck(
            "changed",
            f"the CSV has {len(rows)} rows, the evidence signs {row_count}",
            len(rows),
        )
    kinds = {d.get("column"): d.get("type") for d in dimensions}
    cells = {name: [row[i] for row in rows] for i, name in enumerate(named)}
    readings = {name: _csv_readings(kinds.get(name, "metric"), cells[name]) for name in columns}
    canonical = {name: [[_canonical(v) for v in r] for r in readings[name]] for name in columns}
    budget = MAX_CSV_CELL_WORK // max(1, len(rows) * len(columns))
    limit = max(1, min(MAX_CSV_READINGS, budget))
    sizes = [len(canonical[name]) for name in columns]
    tried = 0
    for indexes in itertools.islice(_ranked(sizes), limit):
        tried += 1
        values = tuple(canonical[name][k] for name, k in zip(columns, indexes, strict=True))
        if _hash_columns(columns, values) == expected:
            return CsvCheck("match", f"result_hash matches the {len(rows)} rows", len(rows))
    reasons = _csv_losses(columns, kinds, cells)
    total = math.prod(sizes)
    if total > tried:
        reasons.append(
            f"only {tried} of its {total} possible readings were tried (the limit for "
            f"{len(rows)} rows of {len(columns)} columns)"
        )
    if reasons:
        return CsvCheck("unverifiable", "; ".join(reasons), len(rows))
    return CsvCheck("changed", "a value was changed", len(rows))


def _csv_losses(
    columns: list[str],
    kinds: dict[Any, Any],
    cells: dict[str, list[str]],
) -> list[str]:
    """What the CSV may have lost of the rows the server hashed, column by column: why a
    mismatch may not be a change."""
    reasons = []
    for name in columns:
        column = cells[name]
        empty = column.count("")
        kind = kinds.get(name, "metric")
        # A NaN or an infinity is a float: of a metric, a number or a numeric text column.
        numeric = kind in ("metric", "number") or (
            kind == "categorical" and _parsed(column, _float) is not None and empty < len(column)
        )
        if empty and numeric:
            reasons.append(
                f"`{name}` has empty cells, and a NaN or infinity the server hashed is written "
                "as an empty cell (non-finite values are not representable in JSON)"
            )
        elif empty > 1 and kind != "metric":
            reasons.append(f"`{name}` has {empty} empty cells, and each may be null or empty text")
        if sum(unguard_formula(c) != c for c in column) > 1:
            reasons.append(
                f"`{name}` has cells that start with a quote and `=`, `+`, `-` or `@`, and each "
                "may or may not carry the formula guard"
            )
        if numeric and column.count("0") > 1 and _parsed(column, _float) is not None:
            reasons.append(
                f"`{name}` has several cells `0`, and each may be a -0.0 the server hashed "
                "(JavaScript writes -0 as 0)"
            )
        if numeric and any(
            (value := _float(c)) is not None and math.isfinite(value) and abs(value) >= 2**53
            for c in column
        ):
            reasons.append(
                f"`{name}` has numbers of 2^53 or more, whose last digits a JSON reader such as "
                "the console's may have rounded"
            )
    return reasons
