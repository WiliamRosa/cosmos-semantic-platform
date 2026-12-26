"""Importing and exporting Cube models, static YAML only (ADR 0007).

Import: JavaScript models and YAML with Jinja or Python templates produce a warning and are not
imported, because they would require running user code. Access rules in ``cube.js`` are code
too: the report lists what must be recreated as ``row_filters`` and ``sensitivity``.

Export (first and second slices): one cube per model with ``sql_table``, joins from the
entities, dimensions (the primary key as a hidden dimension when no dimension holds it), measures,
and metrics as measures: a simple metric is a measure with ``filters``, ratio and derived metrics
are ``number`` measures, and a ``grain_to_date`` running total of a ``sum`` or ``count`` measure
is a measure with ``rolling_window: {type: to_date}``. Division and AVG are written with a
``1e0 *`` factor, a floating-point literal in most databases (a high-precision numeric in
Postgres and Oracle), so they are real and division is null on a zero denominator, close to the
planner's ``CAST(x AS DOUBLE)`` without being the same SQL. ``import_cube`` reads the export back
with the same numbers in Cosmos. Metrics spanning cubes are exported with a warning (docs Rule 3).
Third slice (DEC-20): row filters become one ``access_policy`` per cube for every role
(``role: "*"``) with ``row_level`` filters; ``$user.<field>`` becomes
``{ securityContext.<claim> }``; personal and sensitive dimensions become ``member_level``
excludes, with the level in the dimension's ``meta``. Only filters with an exact Cube equivalent
are written (``=``, ``IN``, and ``<``, ``<=``, ``>``, ``>=`` on numbers, joined by AND and OR);
``import_cube`` reads them back as the same row filters and sensitivity, and fails closed on any
other policy (it would grant more access than Cube did) unless the caller accepts the loss.
Fourth slice (DEC-30): a ``window: N days`` over a ``sum``, ``count``, ``min`` or ``max``
measure is a measure with ``rolling_window: {trailing: N day, offset: end}``, which
``import_cube`` reads back as the same window; a ``window: N weeks`` (DEC-27) is written as
its days, ``trailing: 7N day``, because Cube does not render a ``week`` interval the same way
on every database (its Oracle query drops it), so a round trip gives ``7N days``.
Fifth slice (DEC-51): a derived metric with offset inputs is a multi-stage ``number`` measure
with ``time_shift: [{interval, type: prior}]``; a metric that also reads members unshifted (or
through an ``alias``) reads each shifted one through a ``<metric>__<name>`` measure, which
``import_cube`` folds back into the input. Cube adds the interval to each row's time before
truncating it, which at every grain the planner accepts moves whole periods, as the planner
does. The export fails closed on row filters it cannot express, and on metrics it cannot carry
(running totals of other aggregations or without a period, metrics over a cumulative one,
filters beyond the measure's own cube), unless the caller accepts the loss.
Sixth slice (DEC-93): a simple metric whose filter reads a ``predicate`` business rule carries
the rule's current version, bound to the cube's columns, in its ``filters``, and the rule is
written as a segment of that cube, which ``import_cube`` reads back as the rule; a warning names
each exported rule and says its ``history`` is not carried. Classification and derived rules,
the other business rules, the glossary and the business context are not exported yet; each one
present is a warning.
Seventh slice (DEC-173): a metric's display ``format`` (DEC-162) is Cube's named measure
format (``number_N``, ``percent_N``, ``currency_N`` with the ISO 4217 ``currency``); metadata
only, it changes no SQL. ``import_cube`` does not read it back yet.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import sqlglot
import yaml
from sqlglot import exp
from sqlglot.tokens import TokenType

from cosmos_semantic.errors import QueryError
from cosmos_semantic.expressions import REF_RE, USER_RE
from cosmos_semantic.interchange import ExportResult, ImportResult
from cosmos_semantic.ontology import RULE_DIALECT, bind_rule, rule_logic
from cosmos_semantic.spec import (
    RECOMPUTED_WINDOW_AGGS,
    RECOMPUTED_WINDOW_DECISIONS,
    WINDOW_AGGS,
    BusinessRule,
    CumulativeMetric,
    DerivedMetric,
    Project,
    RatioMetric,
    SimpleMetric,
    offset_grain_problem,
    parse_month_window,
    parse_offset,
    window_agg_refusal,
    window_parts,
)

_CUBE_REF = re.compile(r"\$?\{CUBE\}\.")
_MEMBER_REF = re.compile(r"\$?\{([A-Za-z_][A-Za-z0-9_]*)(?:\.([A-Za-z_][A-Za-z0-9_]*))?\}")
_TEMPLATE = re.compile(r"\{%|\{\{")
_DIM_TYPE = {"string": "categorical", "number": "number", "time": "time", "boolean": "boolean"}
_AGG = {
    "count": "count",
    "count_distinct": "count_distinct",
    "count_distinct_approx": "count_distinct",
    "sum": "sum",
    "avg": "avg",
    "min": "min",
    "max": "max",
}
_MANY_TO_ONE = {"many_to_one", "belongs_to", "belongsTo", "one_to_one", "has_one", "hasOne"}
_ONE_TO_MANY = {"one_to_many", "has_many", "hasMany"}


def _strip_cube(sql: str) -> str:
    return _CUBE_REF.sub("", str(sql))


def import_cube(
    path: str | Path, *, schema: str | None = None, allow_policy_loss: bool = False
) -> ImportResult:
    """Reads Cube static YAML. Refuses, unless ``allow_policy_loss``, a cube whose
    ``access_policy`` Cosmos cannot express, since the imported model would grant more access
    than Cube did; with ``allow_policy_loss``, each cube's loss is a warning."""
    from cosmos_semantic.errors import PolicyLossError

    root = Path(path)
    files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
    warnings: list[str] = []
    cubes: list[dict] = []
    extensions: dict[str, Any] = {}
    for file in files:
        if file.suffix in (".js", ".ts"):
            warnings.append(
                f"{file.name}: JavaScript models are not imported (they would require running code)"
            )
            continue
        if file.suffix == ".py":
            warnings.append(f"{file.name}: Cube Python files are not imported")
            continue
        if file.suffix not in (".yml", ".yaml"):
            continue
        text = file.read_text(encoding="utf-8")
        if _TEMPLATE.search(text):
            warnings.append(f"{file.name}: YAML with Jinja/Python templates is not imported")
            continue
        data = yaml.safe_load(text) or {}
        cubes.extend(data.get("cubes") or [])
        if data.get("views"):
            extensions.setdefault("views", []).extend(data["views"])
            warnings.append(
                f"{file.name}: `views` have no MVP equivalent; kept in custom_extensions"
            )
    if any(f.name in ("cube.js", "cube.py") for f in files):
        warnings.append(
            "cube.js/cube.py found: access rules (queryRewrite, contextToAppId) are code; "
            "recreate them as row_filters and sensitivity"
        )

    models: dict[str, dict[str, Any]] = {}
    pk: dict[str, str] = {}
    col_to_dim: dict[str, dict[str, str]] = {}
    metrics: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    user_context: dict[str, dict[str, Any]] = {}
    lost: dict[str, list[str]] = {}  # cube -> why its access_policy is not imported in full
    skipped: set[str] = set()  # measures not imported, so metrics over them are skipped too
    metric_where: dict[str, str] = {}
    notes: dict[str, str] = {}  # measure -> the conditions of its `time_shift` (DEC-51)

    for cube in cubes:
        name = cube["name"]
        where = f"cubes.{name}"
        table = cube.get("sql_table")
        if not table and cube.get("sql"):
            table = _table_from_sql(cube["sql"])
            if not table:
                warnings.append(f"{where}: `sql` is not a SELECT * from a table; cube skipped")
                continue
        if not table:
            warnings.append(f"{where}: no `sql_table`; cube skipped")
            continue
        if schema and "." not in table:
            table = f"{schema}.{table}"
        model: dict[str, Any] = {"name": name, "table": table}
        if cube.get("description"):
            model["description"] = cube["description"]
        owner = _owner(cube)
        if owner:
            model["owner"] = owner
        # Cube's `default` data source is the one used when none is named, as
        # Cosmos's default connection is, so it is not written as a name.
        if isinstance(cube.get("data_source"), str) and cube["data_source"] != "default":
            model["data_source"] = cube["data_source"]
        col_to_dim[name] = {}
        for dim in cube.get("dimensions") or []:
            dname, sql = dim["name"], _strip_cube(dim.get("sql", dim["name"]))
            if _MEMBER_REF.search(sql):
                warnings.append(f"{where}.{dname}: dimension referencing another member; skipped")
                continue
            if dim.get("primary_key"):
                model.setdefault("entities", []).append(
                    {"name": name, "type": "primary", **({"expr": sql} if sql != name else {})}
                )
                pk[name] = sql
                if not dim.get("public", dim.get("shown", True)):
                    continue
            kind = _DIM_TYPE.get(dim.get("type", "string"))
            if kind is None:
                warnings.append(
                    f"{where}.{dname}: type `{dim.get('type')}` is not supported; skipped"
                )
                continue
            item = {"name": dname, "type": kind}
            if sql != dname:
                item["expr"] = sql
            if dim.get("description"):
                item["description"] = dim["description"]
            level = (dim.get("meta") or {}).get("sensitivity")
            if level in ("personal", "sensitive"):
                item["sensitivity"] = level
            model.setdefault("dimensions", []).append(item)
            col_to_dim[name][sql] = dname
        if cube.get("access_policy"):
            filters = _read_policy(where, cube, model, user_context, lost)
            if filters:
                model["row_filters"] = filters
        for key in ("pre_aggregations", "refresh_key", "segments_meta", "hierarchies", "folders"):
            if cube.get(key):
                extensions.setdefault("cubes", {}).setdefault(name, {})[key] = cube[key]
                if key == "pre_aggregations":
                    warnings.append(
                        f"{where}: pre_aggregations kept in custom_extensions (no cache in the MVP)"
                    )
        models[name] = model

    for cube in cubes:
        name = cube["name"]
        if name not in models:
            continue
        model = models[name]
        for measure in cube.get("measures") or []:
            metric_where[measure["name"]] = f"cubes.{name}.measures.{measure['name']}"
            if not _measure(name, model, measure, col_to_dim[name], metrics, warnings, notes):
                skipped.add(measure["name"])
        for segment in cube.get("segments") or []:
            rule = _segment(name, segment, col_to_dim[name], models[name], warnings)
            same = next((r for r in rules if rule and r["name"] == rule["name"]), None)
            if same and (same["logic"], same["inputs"]) == (rule["logic"], rule["inputs"]):
                # One rule on several cubes (as `cosmos export cube` writes it): one more binding.
                same["applies_to"] += rule["applies_to"]
            elif same:
                warnings.append(
                    f"cubes.{name}.segments.{rule['name']}: a segment of another cube has this "
                    "name with other SQL; skipped"
                )
            elif rule:
                rules.append(rule)
        for join in cube.get("joins") or []:
            _join(name, join, models, pk, warnings)

    where_of = lambda m: metric_where.get(m, m)  # noqa: E731
    measure_names = {x["name"] for m in models.values() for x in m.get("measures", [])}
    _fold_shifts(metrics, measure_names)
    folded = {m["name"] for m in metrics}
    metrics = _skip_invalid_offsets(metrics, skipped, warnings, where_of)
    metrics = skip_dependents(metrics, skipped, warnings, where_of)
    dropped = folded - {m["name"] for m in metrics}
    warnings += [text for name, text in notes.items() if name not in dropped]
    if lost and not allow_policy_loss:
        reasons = "; ".join(f"cubes.{c}: {', and '.join(r)}" for c, r in lost.items())
        raise PolicyLossError(
            f"the access_policy of {_plural(len(lost), 'cube')} ({', '.join(lost)}) would NOT "
            f"be imported in full ({reasons}); the Cosmos model would grant more access than "
            "Cube did. Pass --allow-policy-loss to import anyway"
        )
    for cube_name, reasons in lost.items():
        for reason in reasons:
            warnings.append(
                f"cubes.{cube_name}: access_policy not imported in full ({reason}); the Cosmos "
                "model grants more access than Cube did, so recreate it as row_filters and "
                "sensitivity"
            )

    project = Project.model_validate(
        {
            "version": 1,
            "semantic_models": list(models.values()),
            "metrics": metrics,
            "business_rules": rules,
            "user_context": user_context,
            "custom_extensions": {"cube": extensions} if extensions else {},
        }
    )
    return ImportResult(project, warnings)


def _metric_refs(metric: dict[str, Any]) -> list[str]:
    """The measures and metrics a metric (as an import writes it) uses."""
    if metric.get("type") == "ratio":
        return [metric.get("numerator"), metric.get("denominator")]
    if metric.get("type") == "derived":
        return REF_RE.findall(metric.get("expr", ""))
    return [metric.get("measure")]


def skip_dependents(
    metrics: list[dict[str, Any]],
    skipped: set[str],
    warnings: list[str],
    where: Callable[[str], str],
) -> list[dict[str, Any]]:
    """The metrics without those that use a skipped member, directly or through another
    skipped metric; each one dropped is a warning naming what it depends on. Left in, they
    would make the imported model fail validation."""
    skipped = set(skipped)
    kept = list(metrics)
    changed = True
    while changed:
        changed = False
        for metric in list(kept):
            missing = [ref for ref in _metric_refs(metric) if ref in skipped]
            if missing:
                kept.remove(metric)
                skipped.add(metric["name"])
                changed = True
                warnings.append(
                    f"{where(metric['name'])}: depends on `{missing[0]}`, which was not "
                    "imported; skipped"
                )
    return kept


def _table_from_sql(sql: str) -> str | None:
    try:
        tree = sqlglot.parse_one(sql)
    except sqlglot.errors.ParseError:
        return None
    if (
        isinstance(tree, exp.Select)
        and len(tree.expressions) == 1
        and isinstance(tree.expressions[0], exp.Star)
        and not tree.args.get("where")
        and not tree.args.get("joins")
        and isinstance(tree.args.get("from_") or tree.args.get("from"), exp.From)
    ):
        source = (tree.args.get("from_") or tree.args.get("from")).this
        if isinstance(source, exp.Table):
            return ".".join(p.name for p in source.parts)
    return None


def _cube_filter(sql: str, dims: dict[str, str]) -> str:
    """``{CUBE}.status = 'x'`` becomes ``{status} = 'x'`` when the column is a dimension."""
    text = _strip_cube(sql)
    tree = sqlglot.parse_one(text)

    def swap(node):
        if isinstance(node, exp.Column) and not node.table and node.name in dims:
            return exp.column(f"__dim_{dims[node.name]}")
        return node

    out = tree.transform(swap).sql()
    return re.sub(r"__dim_([a-z0-9_]+)", lambda m: "{" + m.group(1) + "}", out)


def _trailing_window(window: dict[str, Any]) -> tuple[int, str] | None:
    """``(N, unit)`` for a Cube rolling window with ``trailing: N day`` or ``N week`` (plural
    too), None otherwise. A ``trailing: N week`` is read as the Cosmos ``window: N weeks``
    (7N days, DEC-27), its meaning where Cube renders the interval; the export never writes
    weeks, since Cube's Oracle query drops a ``week`` interval."""
    if window.get("type") not in (None, "fixed"):
        return None
    return window_parts(str(window.get("trailing", "")))


def _month_window(window: dict[str, Any]) -> tuple[int | None, str | None]:
    """``(N, None)`` for a Cube rolling window that reads the calendar months M - (N - 1) to
    M of each month bucket M, as the Cosmos ``window: N months`` does (DEC-59, DEC-69);
    ``(None, why)`` for another window with a month interval; ``(None, None)`` otherwise.

    Cube compares the time dimension with the bucket's bounds moved by the intervals: with
    ``offset: start``, ``time >= start - trailing`` and ``time < start + leading``; with
    ``offset: end``, ``time > end - trailing`` and ``time <= end + leading``, where ``end`` is
    the bucket's last instant (``23:59:59.999`` on the month's last day). From a month's first
    instant, whole months stay whole, so ``offset: start`` with ``leading: 1 month`` and
    ``trailing: N - 1 month`` (none for one month) is the calendar months. From its last
    instant, subtracting months clamps the day: April 30 minus 3 months is January 30, so a
    ``trailing: 3 month`` with ``offset: end`` also reads 31 January for April."""
    kind = window.get("type")
    if kind == "to_date":
        return None, None
    trailing, leading = window.get("trailing"), window.get("leading")
    back = parse_month_window(str(trailing)) if trailing is not None else 0
    ahead = parse_month_window(str(leading)) if leading is not None else 0
    if not back and not ahead:
        return None, None
    if kind not in (None, "fixed"):
        return None, f"a window of `type: {kind}` is not supported (only `fixed` or `to_date`)"
    span = "the calendar months M - (N - 1) to M"
    if window.get("offset", "end") == "start" and ahead == 1 and back is not None:
        return back + 1, None
    if window.get("offset", "end") == "end" and back and leading is None:
        hint = "leading: 1 month" if back == 1 else f"trailing: {back - 1} month, leading: 1 month"
        return None, (
            f"Cube subtracts `{trailing}` from the last instant of each month bucket, clamping "
            f"the day, so where month M - {back} has more days than month M the window also "
            "reads its last days (30 April minus 3 months is 30 January), while Cosmos "
            f"combines {span} (DEC-59); written as `{hint}, offset: start`, it reads whole "
            "months and is imported"
        )
    return None, (
        "the window does not cover the calendar months ending with the row's month: only "
        "`offset: start` with `leading: 1 month` and `trailing: N - 1 month` (none for one "
        f"month) reads {span}, as Cosmos's `window: N months` does (DEC-59)"
    )


_SHIFT = re.compile(r"(\d+) (day|week|month|quarter|year)s?")


def _shift_offset(shift: Any) -> tuple[str | None, str | None]:
    """``(offset, None)`` for a Cube ``time_shift`` Cosmos reads as an offset: a single
    ``prior`` shift (the default) of ``N day``, ``week``, ``month``, ``quarter`` (as ``3N
    months``) or ``year``, singular or plural, without ``time_dimension`` or ``name``, so it
    moves the query's time dimension as the planner does; ``(None, why)`` otherwise."""
    items = shift if isinstance(shift, list) else [shift]
    if len(items) != 1 or not isinstance(items[0], dict):
        return None, "a `time_shift` with several shifts"
    item = items[0]
    if item.get("time_dimension") or item.get("name"):
        key = "time_dimension" if item.get("time_dimension") else "name"
        return None, f"a `time_shift` with `{key}`"
    if item.get("type", "prior") != "prior":
        return None, f"a `time_shift` of type `{item.get('type')}`"
    match = _SHIFT.fullmatch(str(item.get("interval", "")).strip())
    count = int(match.group(1)) if match else 0
    if count <= 0:
        return None, f"a `time_shift` of `{item.get('interval')}`"
    unit = match.group(2)
    if unit == "quarter":
        count, unit = count * 3, "month"
    return (f"{count} {unit}" if count == 1 else f"{count} {unit}s"), None


def _fold_shifts(metrics: list[dict[str, Any]], measures: set[str]) -> None:
    """Reads ``<metric>__<name>`` measures back as the metric's offset input (DEC-51): the
    export writes one for each shifted read of a metric that also reads members unshifted, or
    reads one through an ``alias``. A helper used elsewhere, or whose name cannot be an input
    or an alias, stays a metric of its own, with the same numbers."""
    by_name = {m["name"]: m for m in metrics}
    uses: dict[str, int] = {}
    for metric in metrics:
        for ref in set(_metric_refs(metric)):
            uses[ref] = uses.get(ref, 0) + 1
    for main in list(metrics):
        if main.get("type") != "derived" or main.get("inputs"):
            continue
        refs = REF_RE.findall(main["expr"])
        for ref in dict.fromkeys(refs):
            helper = by_name.get(ref)
            key = ref.removeprefix(main["name"] + "__")
            if key == ref or helper is None or uses.get(ref) != 1:
                continue
            inputs = helper.get("inputs") or []
            if len(inputs) != 1 or helper["expr"].strip() != "{" + inputs[0]["metric"] + "}":
                continue
            target = inputs[0]["metric"]
            if key == target:
                if target in refs:
                    continue  # also read unshifted: only an alias tells them apart
                item = {"metric": target, "offset": inputs[0]["offset"]}
            elif _FIELD.fullmatch(key) and key not in by_name and key not in measures:
                item = {"metric": target, "offset": inputs[0]["offset"], "alias": key}
            else:
                continue
            main["expr"] = main["expr"].replace("{" + ref + "}", "{" + key + "}")
            main.setdefault("inputs", []).append(item)
            metrics.remove(helper)
            del by_name[ref]


def _skip_invalid_offsets(
    metrics: list[dict[str, Any]], skipped: set[str], warnings: list[str], where
) -> list[dict[str, Any]]:
    """The metrics without those whose offsets Cosmos cannot compute: a shift of a cumulative
    metric or of a metric with offsets of its own (Cube adds nested shifts), and offsets that
    mix days or weeks with months or years, which no grain answers. The conditions are the
    validator's own; the metrics that use a skipped one go too."""
    by_name = {m["name"]: m for m in metrics}

    def under(name: str, seen: set[str]):
        metric = by_name.get(name)
        if metric is None or name in seen:
            return
        seen.add(name)
        yield metric
        for ref in _metric_refs(metric):
            if ref:
                yield from under(ref, seen)

    def units(name: str) -> set[str]:
        return {
            parse_offset(i["offset"])[1]
            for found in under(name, set())
            for i in found.get("inputs") or []
        }

    mixed = {m["name"] for m in metrics if len(units(m["name"])) > 1}
    kept = []
    for metric in metrics:
        reason = None
        for item in metric.get("inputs") or []:
            for found in under(item["metric"], set()):
                if found["type"] == "cumulative":
                    reason = (
                        f"it shifts the cumulative metric `{found['name']}`, and Cosmos does "
                        "not shift cumulative metrics"
                    )
                elif found["type"] == "derived" and found.get("inputs"):
                    reason = (
                        f"it shifts `{found['name']}`, which is shifted itself, and Cosmos "
                        "offsets do not combine"
                    )
                if reason:
                    break
            if reason:
                break
        if reason is None and metric["name"] in mixed:
            if not any(ref in mixed for ref in _metric_refs(metric)):
                reason = "its shifts mix days or weeks with months or years, which no grain answers"
        if reason:
            warnings.append(f"{where(metric['name'])}: {reason}; skipped")
            skipped.add(metric["name"])
        else:
            kept.append(metric)
    return kept


def _owner(item: dict[str, Any]) -> str | None:
    """The owner the export writes in a cube's or a measure's ``meta``."""
    owner = (item.get("meta") or {}).get("owner")
    return owner if isinstance(owner, str) and owner else None


def _metric_fields(measure: dict[str, Any]) -> dict[str, Any]:
    """The label, description and owner of the metric a measure becomes, as the export writes
    them: ``title``, ``description`` and ``meta.owner``."""
    fields: dict[str, Any] = {}
    if isinstance(measure.get("title"), str) and measure["title"]:
        fields["label"] = measure["title"]
    if measure.get("description"):
        fields["description"] = measure["description"]
    owner = _owner(measure)
    if owner:
        fields["owner"] = owner
    return fields


def _measure(cube, model, measure, dims, metrics, warnings, notes) -> bool:
    """Adds the measure (and its metric) to the model; False when it is skipped. A measure
    with a ``title`` or an owner in ``meta`` is a metric, so its label and owner are kept."""
    name, kind = measure["name"], measure.get("type", "count")
    where = f"cubes.{cube}.measures.{name}"
    sql = measure.get("sql")
    shift = measure.get("time_shift")
    offset = None
    if shift is not None:
        offset, problem = _shift_offset(shift)
        if kind != "number":
            problem = f"a `time_shift` on a measure of type `{kind}`"
        if problem:
            warnings.append(
                f"{where}: {problem} has no Cosmos offset (only one `type: prior` shift of a "
                "whole number of days, weeks, months, quarters or years, on every time "
                "dimension of the query); measure skipped"
            )
            return False
    if kind == "number":
        refs = _MEMBER_REF.findall(str(sql or ""))
        if not refs:
            warnings.append(f"{where}: `number` measure without measure references; skipped")
            return False
        expr = _MEMBER_REF.sub(lambda m: "{" + (m.group(2) or m.group(1)) + "}", str(sql))
        metric = {"name": name, "type": "derived", "expr": _strip_cube(expr)}
        metric.update(_metric_fields(measure))
        if offset:
            # A time shift moves every member the measure reads (DEC-51).
            used = dict.fromkeys(REF_RE.findall(metric["expr"]))
            metric["inputs"] = [{"metric": ref, "offset": offset} for ref in used]
            grains = [
                g
                for g in ("day", "week", "month", "quarter", "year")
                if not offset_grain_problem(offset, g)
            ]
            notes[name] = (
                f"{where}: `time_shift` read as the offset `{offset}`, queried by "
                f"{' or '.join(grains)}, where the periods both return have the same numbers. "
                "Cube also answers other grains and returns periods without facts whose earlier "
                "period has some, and it applies a date range to the shifted time, so a range "
                "that cuts a period reads the same dates moved back, while Cosmos reads the "
                "whole earlier period of each row the filter keeps"
            )
        metrics.append(metric)
        return True
    if kind not in _AGG:
        warnings.append(f"{where}: type `{kind}` is not supported; skipped")
        return False
    window = measure.get("rolling_window")
    trailing = _trailing_window(window) if window else None
    if trailing and (window.get("offset", "end") != "end" or "leading" in window):
        warnings.append(
            f"{where}: a trailing window in days or weeks with `offset: start` or `leading` "
            "does not end on the row's day, as Cosmos windows do; measure skipped"
        )
        return False
    months, problem = _month_window(window) if window else (None, None)
    if months is not None and _AGG[kind] in WINDOW_AGGS:
        problem = None
    elif months is not None:
        problem = window_agg_refusal(_AGG[kind], in_months=True)
    if problem:
        # Only the windows that read calendar months are imported (DEC-69); the others would
        # change the metric's numbers.
        warnings.append(f"{where}: a trailing window in months: {problem}; measure skipped")
        return False
    if window and _AGG[kind] not in WINDOW_AGGS:
        # Cosmos accumulates per-period values, which only sums, counts, minima and maxima
        # allow (DEC-21), so model validation refuses any running total or window over this
        # measure (spec.cumulative_agg_problem, spec.window_agg_refusal). Importing it would
        # make the model fail validation (DEC-32). A trailing window over a distinct count
        # (DEC-49) or an average (DEC-60) is valid in Cosmos, but is not imported until Cube's
        # numbers are checked.
        if window.get("type") == "to_date":
            warnings.append(
                f"{where}: a to-date window over a measure of type `{kind}` cannot be "
                "accumulated from per-period values in Cosmos (use sum, count, min or max); an "
                "average or a distinct count to date must be computed over the whole period; "
                "measure skipped"
            )
        elif _AGG[kind] in RECOMPUTED_WINDOW_AGGS:
            warnings.append(
                f"{where}: a trailing window over a measure of type `{kind}` is recomputed from "
                f"the facts of each window in Cosmos ({RECOMPUTED_WINDOW_DECISIONS[_AGG[kind]]}), "
                "and the Cube import does not carry it until Cube's numbers are checked against "
                "the engine's; measure skipped"
            )
        else:
            warnings.append(
                f"{where}: a trailing window over a measure of type `{kind}` cannot be combined "
                "from daily values in Cosmos (use sum, count, min or max); measure skipped"
            )
        return False
    if kind == "count_distinct_approx":
        warnings.append(f"{where}: count_distinct_approx imported as an exact count")
    filters = [f["sql"] for f in measure.get("filters") or [] if f.get("sql")]
    fields = _metric_fields(measure)
    labelled = "label" in fields or "owner" in fields
    base_name = f"{name}__base" if filters or window or labelled else name
    item: dict[str, Any] = {"name": base_name, "agg": _AGG[kind]}
    if sql is not None and str(sql).strip() not in ("*", "1"):
        item["expr"] = _strip_cube(sql)
    if measure.get("description") and base_name == name:
        item["description"] = measure["description"]
    model.setdefault("measures", []).append(item)
    if window:
        metric: dict[str, Any] = {"name": name, "type": "cumulative", "measure": base_name}
        if window.get("type") == "to_date" and window.get("granularity"):
            metric["grain_to_date"] = window["granularity"]
        elif trailing:
            # Cube's trailing window with `offset: end` ends at the end of each bucket: at day
            # grain, the N days (or 7N for weeks) ending on the row's day, as the planner's
            # `window: N days` (or `N weeks`).
            count, unit = trailing
            metric["window"] = f"{count} {unit}" if count == 1 else f"{count} {unit}s"
        elif months is not None:
            metric["window"] = "1 month" if months == 1 else f"{months} months"
            warnings.append(
                f"{where}: read as `window: {metric['window']}`, the calendar months "
                "M - (N - 1) to M of each month M, as Cube reads them by month; queried by "
                "month only (Cube also answers other grains, with other windows), and only "
                "months with data appear"
            )
        else:
            metric["window"] = str(window.get("trailing", "unbounded"))
            warnings.append(
                f"{where}: a trailing window not in days, weeks or months is kept as written; "
                "queries using the metric will be refused"
            )
        if filters:
            warnings.append(f"{where}: filters on a cumulative measure were dropped")
        metric.update(fields)
        metrics.append(metric)
    elif filters or labelled:
        metric = {"name": name, "type": "simple", "measure": base_name}
        if filters:
            metric["filter"] = " AND ".join(f"({_cube_filter(f, dims)})" for f in filters)
        metric.update(fields)
        metrics.append(metric)
    return True


def _segment(cube, segment, dims, model, warnings) -> dict | None:
    name = segment["name"]
    sql = _strip_cube(segment.get("sql", ""))
    try:
        tree = sqlglot.parse_one(sql)
    except sqlglot.errors.ParseError:
        warnings.append(f"cubes.{cube}.segments.{name}: invalid SQL; skipped")
        return None
    columns = sorted({c.name for c in tree.find_all(exp.Column)})
    types = {d["name"]: d["type"] for d in model.get("dimensions", [])}
    inputs, bind = {}, {}
    for col in columns:
        dim = dims.get(col)
        inputs[col] = types.get(dim, "categorical") if dim else "categorical"
        bind[col] = dim or col
    logic = tree.transform(
        lambda n: exp.column(f"__in_{n.name}") if isinstance(n, exp.Column) and not n.table else n
    ).sql()
    logic = re.sub(r"__in_([A-Za-z0-9_]+)", lambda m: "{" + m.group(1) + "}", logic)
    warnings.append(
        f"cubes.{cube}.segments.{name}: became rule `{name}`; set `owner` and `effective_from`"
    )
    return {
        "name": name,
        "kind": "predicate",
        "description": segment.get("description") or f"Segment `{name}` imported from Cube",
        "inputs": inputs,
        "logic": logic,
        "applies_to": [{"model": cube, "bind": bind}],
    }


def _join(cube, join, models, pk, warnings) -> None:
    target = join["name"]
    where = f"cubes.{cube}.joins.{target}"
    if target not in models:
        warnings.append(f"{where}: target cube was not imported; join skipped")
        return
    sides = _equality(join.get("sql", ""), cube, target)
    if sides is None:
        warnings.append(f"{where}: only simple equality joins between two columns are imported")
        return
    local_col, remote_col = sides
    relationship = join.get("relationship", "many_to_one")
    if relationship in _MANY_TO_ONE:
        _link(models, pk, source=cube, source_col=local_col, target=target, target_col=remote_col)
    elif relationship in _ONE_TO_MANY:
        _link(models, pk, source=target, source_col=remote_col, target=cube, target_col=local_col)
    else:
        warnings.append(f"{where}: unknown relationship `{relationship}`; join skipped")


def _link(models, pk, *, source, source_col, target, target_col) -> None:
    target_model = models[target]
    if pk.get(target) == target_col:
        entity = target
    else:
        entity = f"{target}_{target_col}"
        if not any(e["name"] == entity for e in target_model.get("entities", [])):
            target_model.setdefault("entities", []).append(
                {"name": entity, "type": "unique", "expr": target_col}
            )
    source_model = models[source]
    if not any(e["name"] == entity for e in source_model.get("entities", [])):
        source_model.setdefault("entities", []).append(
            {"name": entity, "type": "foreign", "expr": source_col}
        )


def _equality(sql: str, cube: str, target: str) -> tuple[str, str] | None:
    """Reads ``{CUBE}.a = {target}.b`` (in either order) and returns (a, b)."""
    text = re.sub(r"\$?\{CUBE\}", f"__c_{cube}", sql)
    text = re.sub(
        r"\$?\{([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\}",
        lambda m: f"__c_{m.group(1)}.{m.group(2)}",
        text,
    )
    text = re.sub(r"\$?\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: f"__c_{m.group(1)}", text)
    try:
        tree = sqlglot.parse_one(text)
    except sqlglot.errors.ParseError:
        return None
    if not isinstance(tree, exp.EQ):
        return None
    left, right = tree.this, tree.expression
    if not (isinstance(left, exp.Column) and isinstance(right, exp.Column)):
        return None
    owners = {
        left.table.removeprefix("__c_"): left.name,
        right.table.removeprefix("__c_"): right.name,
    }
    if cube not in owners or target not in owners:
        return None
    return owners[cube], owners[target]


# -- access policies --------------------------------------------------------------------------

# Cube row_level operators the export writes, with their SQL. `notEquals` and `notIn` are not
# among them: Cube keeps the rows where the member is null, and SQL's `<>` does not.
_POLICY_OPS = {"equals": "=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
_SQL_OPS = {exp.EQ: "equals", exp.GT: "gt", exp.GTE: "gte", exp.LT: "lt", exp.LTE: "lte"}
_FLIPPED = {"equals": "equals", "gt": "lt", "gte": "lte", "lt": "gt", "lte": "gte"}
_CONTEXT = re.compile(r"^\{\s*securityContext\.([A-Za-z_][A-Za-z0-9_]*)\s*\}$")
_NUMBER = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
_FIELD = re.compile(r"^[a-z_][a-z0-9_]*$")


class _ClaimClash(ValueError):
    """Two security context attributes that would become the same ``$user`` field."""


def _read_policy(where, cube, model, user_context, lost) -> list[dict[str, Any]]:
    """The row filters of an ``access_policy`` of the shape ``export_cube`` writes: one policy
    for every role, with ``row_level`` filters and ``member_level`` excludes. What Cosmos cannot
    express goes in ``lost`` (cube -> reasons): importing without it grants more access than
    Cube did, so ``import_cube`` refuses it unless the caller accepts the loss."""
    policies = cube["access_policy"]
    policy = policies[0] if isinstance(policies, list) and len(policies) == 1 else None
    policy = policy if isinstance(policy, dict) else {}
    row, member = policy.get("row_level") or {}, policy.get("member_level") or {}
    if (
        not isinstance(row, dict)
        or not isinstance(member, dict)
        or policy.get("role") != "*"
        or set(policy) - {"role", "row_level", "member_level"}
        or set(row) - {"filters"}
        or set(member) - {"includes", "excludes"}
        or member.get("includes", "*") != "*"
        or not isinstance(member.get("excludes") or [], list)
    ):
        lost.setdefault(cube["name"], []).append(
            'it is not one policy for every role (`role: "*"`) with row_level filters and '
            "member_level excludes"
        )
        return []
    dims = {d["name"]: d for d in model.get("dimensions", [])}
    for name in member.get("excludes") or []:
        if not dims.get(name, {}).get("sensitivity"):
            lost.setdefault(cube["name"], []).append(
                f"it hides `{name}` from every user, which Cosmos expresses only as "
                "`sensitivity` (the dimension's `meta.sensitivity`)"
            )
    found: dict[str, dict[str, Any]] = {}
    try:
        texts = [
            _policy_sql(f, dims, found, cube["name"], top=True) for f in row.get("filters") or []
        ]
    except _ClaimClash as exc:
        raise _ClaimClash(f"{where}: {exc}") from None
    except ValueError as exc:
        lost.setdefault(cube["name"], []).append(f"its row_level filters cannot be read: {exc}")
        return []
    for field, spec in found.items():
        known = user_context.get(field)
        if known and known["claim"] != spec["claim"]:
            raise _ClaimClash(
                f"{where}: securityContext.{spec['claim']} and securityContext."
                f"{known['claim']} (another cube) would both become `$user.{field}`"
            )
        user_context[field] = spec
    names = (cube.get("meta") or {}).get("row_filters")
    if not (isinstance(names, list) and len(names) == len(texts)):
        names = [f"access_policy_{i + 1}" for i in range(len(texts))]
    return [{"name": n, "filter": t} for n, t in zip(names, texts, strict=True)]


def _policy_member(member: Any, cube: str) -> str:
    """The dimension a filter names: plain, or after the cube's own name, ``CUBE``,
    ``{CUBE}`` or ``${CUBE}``."""
    match = re.fullmatch(
        r"(?:(\$?\{CUBE\}|CUBE|[A-Za-z_][A-Za-z0-9_]*)\.)?([A-Za-z_]\w*)", str(member)
    )
    if not match or match.group(1) not in (None, cube, "CUBE", "{CUBE}", "${CUBE}"):
        raise ValueError(f"`{member}`, not a member of this cube")
    return match.group(2)


def _policy_sql(item, dims, found, cube: str, *, top: bool = False) -> str:
    """A row_level filter or ``and``/``or`` group as a row filter expression."""
    if not isinstance(item, dict):
        raise ValueError(f"`{item}` is not a filter")
    for key in ("and", "or"):
        if key in item:
            if set(item) != {key} or not isinstance(item[key], list) or not item[key]:
                raise ValueError(f"an `{key}` group with other keys or without filters")
            text = f" {key.upper()} ".join(_policy_sql(f, dims, found, cube) for f in item[key])
            return text if top else f"({text})"
    if set(item) != {"member", "operator", "values"}:
        raise ValueError(f"a filter with keys {', '.join(sorted(item))}")
    name = _policy_member(item["member"], cube)
    dim = dims.get(name)
    if dim is None or dim["type"] not in ("categorical", "number"):
        raise ValueError(f"`{item['member']}` is not a string or number dimension of the cube")
    op = _POLICY_OPS.get(item["operator"])
    if op is None:
        raise ValueError(f"the operator `{item['operator']}`")
    if op != "=" and dim["type"] != "number":
        raise ValueError(f"the operator `{item['operator']}` on `{name}`")
    values = item["values"]
    if not isinstance(values, list) or not values or (op != "=" and len(values) != 1):
        raise ValueError(f"the values of `{name}`")
    sql = [_policy_value(v, dim, found) for v in values]
    if len(sql) > 1:
        return f"{{{name}}} IN ({', '.join(sql)})"
    return f"{{{name}}} {op} {sql[0]}"


def _policy_value(value, dim, found) -> str:
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise ValueError(f"the value `{value}`")
    text = str(value)
    context = _CONTEXT.match(text)
    if context:
        claim = context.group(1)
        field = claim.lower()
        if not _FIELD.match(field):
            raise ValueError(f"the security context attribute `{claim}`")
        if found.get(field, {"claim": claim})["claim"] != claim:
            raise _ClaimClash(
                f"securityContext.{claim} and securityContext.{found[field]['claim']} would "
                f"both become `$user.{field}`"
            )
        found[field] = {"claim": claim}
        return f"$user.{field}"
    if "{" in text or "}" in text:
        raise ValueError(f"the template `{text}`")
    if dim["type"] == "number":
        if not _NUMBER.match(text):
            raise ValueError(f"`{text}` is not a number")
        return text
    return "'" + text.replace("'", "''") + "'"


# -- export -----------------------------------------------------------------------------------

_CUBE_TYPE = {"categorical": "string", "number": "number", "time": "time", "boolean": "boolean"}
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Members of the authoring format that a later slice maps to Cube.
_CUBE_LATER = ("business_rules", "glossary", "teams", "systems", "processes")
_SPANS_CUBES = (
    "Cube must aggregate each cube at its own grain to return the same numbers (Rule 3 of "
    "docs/interoperability.md); check them in Cube"
)


# Cube's named numeric formats (DEC-173) take a precision suffix up to `_6`.
_CUBE_MAX_DECIMALS = 6


def _cube_format(metric) -> tuple[dict[str, Any], str | None]:
    """A metric's display ``format`` (DEC-162) as Cube measure keys, and a warning when Cube
    cannot hold it exactly. Cube's named formats render as the console does: ``percent``
    multiplies the value by 100 (a fraction, 0.25 displays as 25%), ``currency`` takes the ISO
    4217 code from the measure's ``currency``, and ``_N`` fixes up to N decimals. Without
    ``decimals``, each type gets the console's default: ``number`` (up to 2), ``percent_1``
    (up to 1) and ``currency`` (the currency's own); ``integer`` is ``number_0``."""
    fmt = metric.format
    if fmt is None:
        return {}, None
    base = "number" if fmt.type == "integer" else fmt.type
    decimals = 0 if fmt.type == "integer" else fmt.decimals
    if decimals is None and fmt.type == "percent":
        decimals = 1
    note = None
    if decimals is not None and decimals > _CUBE_MAX_DECIMALS:
        note = (
            f"metrics.{metric.name}: `format` has {decimals} decimals; Cube's named formats "
            f"stop at {_CUBE_MAX_DECIMALS}, so it is written as `{base}_{_CUBE_MAX_DECIMALS}`"
        )
        decimals = _CUBE_MAX_DECIMALS
    keys: dict[str, Any] = {"format": base if decimals is None else f"{base}_{decimals}"}
    if fmt.currency:
        keys["currency"] = fmt.currency
    return keys, note


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _prefixed(text: str, prefix: str) -> str:
    """Model SQL with ``prefix.`` before each bare column; the rest of the text is kept as
    written, so ``import_cube`` gets the same expression back by removing ``{CUBE}.``."""
    if _IDENT.fullmatch(text):
        return f"{prefix}.{text}"
    try:
        tree = sqlglot.parse_one(text)
        tokens = sqlglot.Tokenizer().tokenize(text)
    except sqlglot.errors.SqlglotError:
        return text
    names = {c.name for c in tree.find_all(exp.Column) if not c.table}
    out, last = [], 0
    for i, token in enumerate(tokens):
        if token.text not in names or token.token_type == TokenType.STRING:
            continue
        if i and tokens[i - 1].token_type == TokenType.DOT:
            continue
        if i + 1 < len(tokens) and tokens[i + 1].token_type in (TokenType.DOT, TokenType.L_PAREN):
            continue
        out += [text[last : token.start], f"{prefix}."]
        last = token.start
    return "".join(out) + text[last:]


def _cube_sql(text: str) -> str:
    return _prefixed(text, "{CUBE}")


def refuse_policy_loss(project: Project, target: str, allow: bool, warnings: list[str]) -> None:
    """Refuses, unless ``allow``, an export to ``target`` that would drop row filters or
    sensitivity; with ``allow``, each one dropped is a warning."""
    from cosmos_semantic.errors import PolicyLossError

    row_filters = [f"{m.name}.{f.name}" for m in project.semantic_models for f in m.row_filters]
    sensitive = [
        f"{m.name}.{d.name}" for m in project.semantic_models for d in m.dimensions if d.sensitivity
    ]
    if (row_filters or sensitive) and not allow:
        parts = []
        if row_filters:
            parts.append(f"{_plural(len(row_filters), 'row filter')} ({', '.join(row_filters)})")
        if sensitive:
            parts.append(
                f"the sensitivity of {_plural(len(sensitive), 'dimension')} "
                f"({', '.join(sensitive)})"
            )
        raise PolicyLossError(
            f"{' and '.join(parts)} would NOT be exported: the {target} export does not carry "
            f"access or personal-data policies yet; the {target} model would not have this "
            "row-level security or personal-data marking. Pass --allow-policy-loss to export anyway"
        )
    for name in row_filters:
        model, member = name.split(".", 1)
        warnings.append(
            f"semantic_models.{model}.row_filters.{member}: not exported to {target}; the "
            f"{target} model does not have this row-level security"
        )
    for name in sensitive:
        model, member = name.split(".", 1)
        warnings.append(
            f"semantic_models.{model}.dimensions.{member}: its sensitivity is not exported to "
            f"{target}; the {target} model does not mark it as personal data"
        )


def real_division(tree: exp.Expression) -> exp.Expression:
    """Each division as the planner computes it: real, and null on a zero denominator.
    Innermost first, so a division inside another one is rewritten too."""
    for node in reversed(list(tree.find_all(exp.Div, bfs=False))):
        real = exp.Div(
            this=exp.Mul(this=exp.Literal.number("1e0"), expression=node.this.copy()),
            expression=exp.Nullif(this=node.expression.copy(), expression=exp.Literal.number(0)),
        )
        if node is tree:
            tree = exp.Paren(this=real)
        else:
            node.replace(exp.Paren(this=real))
    return tree


# Measures whose running total a Cube ``to_date`` window computes as the planner does: the sum
# of the rows from the start of the period equals the running sum of the per-bucket values.
_TO_DATE_AGGS = ("sum", "count")


def _cube_interval(offset: str) -> str:
    """A Cosmos offset as a Cube ``time_shift`` interval, in its own unit (``1 month``,
    ``12 months``, ``1 year``), except weeks, written as their days (``2 weeks`` is
    ``14 days``): Cube's Oracle query drops a ``week`` interval, as for trailing windows."""
    match = re.fullmatch(r"\s*(\d+)\s+(day|week|month|year)s?\s*", offset, re.IGNORECASE)
    if match is None or parse_offset(offset) is None:
        raise AssertionError(offset)  # the model validated
    count, unit = int(match.group(1)), match.group(2).lower()
    if unit == "week":
        count, unit = count * 7, "day"
    return f"{count} {unit}" if count == 1 else f"{count} {unit}s"


class _NotExported(Exception):
    """A metric the Cube export cannot carry; the message is the reason."""


_CLOCK = tuple(
    getattr(exp, name)
    for name in ("CurrentDate", "CurrentTimestamp", "CurrentDatetime", "CurrentTime")
    if hasattr(exp, name)
)
_RULE_INPUT = re.compile(r"\{\s*([a-z_][a-z0-9_]*)\s*\}")


def rule_refusal(rule: BusinessRule, text: str) -> str | None:
    """Why a metric filter that reads ``rule`` (as ``text``) is not exported, or None for a
    predicate rule, whose current version the Cube and dbt exports write into the filter
    (DEC-93)."""
    if rule.kind != "predicate":
        return (
            f"its filter uses the {rule.kind} business rule `{text}`; only predicate rules are "
            "exported in filters"
        )
    return None


def rule_sql(graph, rule: BusinessRule, model: str) -> str:
    """The rule's current version bound to ``model``'s columns, as the rule's dimension holds
    it: each input in parentheses (``bind_rule``)."""
    return bind_rule(rule_logic(rule), graph.rule_bindings[(rule.name, model)])


def rule_note(rule: BusinessRule, target: str, written: str, metrics: list[str]) -> str:
    """The warning for an exported rule: where it is written, the version, that its history is
    not carried, and, when it reads the clock, whose clock that is (DEC-93)."""
    since = f"effective_from {rule.effective_from}" if rule.effective_from else "no effective_from"
    earlier = len(rule.history)
    history = (
        f"its history ({_plural(earlier, 'earlier version')}) is not carried"
        if earlier
        else "it has no history to carry"
    )
    note = (
        f"business_rules.{rule.name}: exported with its current version ({since}) {written}"
        f"the filter of {_plural(len(metrics), 'metric')} ({', '.join(metrics)}); {history}: "
        f"{target} applies this version to every date, where Cosmos applies the version in "
        "effect on each query's `rules_as_of`. Its logic is written as Cosmos reads rules "
        f"(PostgreSQL syntax), and {target} passes it to the database as written"
    )
    today = dt.date.today()
    if rule.history and rule.effective_from and rule.effective_from > today:
        # Before its first date a rule's version is the latest earlier one (`version_at`).
        note += (
            f". Its current version takes effect on {rule.effective_from}, after today: "
            "today's Cosmos answers still use the earlier version, while the export writes the "
            "future one"
        )
    try:
        tree = sqlglot.parse_one(_RULE_INPUT.sub(r"\1", rule_logic(rule)), read=RULE_DIALECT)
    except sqlglot.errors.SqlglotError:
        return note
    if tree.find(*_CLOCK):
        note += (
            f"; it reads the clock, which in {target} follows the database, not the query's `as_of`"
        )
    return note


def export_cube(
    project: Project,
    *,
    allow_policy_loss: bool = False,
    allow_metric_loss: bool = False,
) -> ExportResult:
    """Writes the project as Cube static YAML, with a warning for each member this slice does
    not export. Refuses, unless ``allow_policy_loss``, a project with row filters Cube's
    ``access_policy`` cannot express, and, unless ``allow_metric_loss``, one with metrics Cube
    cannot carry here."""
    from cosmos_semantic.compiler import compile_project
    from cosmos_semantic.errors import MetricLossError, PolicyLossError

    graph = compile_project(project)  # only valid models are exported
    warnings: list[str] = []

    writer = _CubeWriter(graph, warnings)
    if writer.policy_lost and not allow_policy_loss:
        reasons = "; ".join(f"{k}: {v}" for k, v in writer.policy_lost.items())
        raise PolicyLossError(
            f"{_plural(len(writer.policy_lost), 'row filter')} "
            f"({', '.join(writer.policy_lost)}) would NOT be exported ({reasons}); the Cube "
            "model would show those rows to every user. Pass --allow-policy-loss to export anyway"
        )
    for name, reason in writer.policy_lost.items():
        model, member = name.split(".", 1)
        warnings.append(
            f"semantic_models.{model}.row_filters.{member}: {reason}; it is not exported to "
            "Cube, and the Cube model does not have this row-level security"
        )
    if writer.lost and not allow_metric_loss:
        reasons = "; ".join(f"{k}: {v}" for k, v in writer.lost.items())
        raise MetricLossError(
            f"{_plural(len(writer.lost), 'metric')} ({', '.join(writer.lost)}) would NOT be "
            f"exported ({reasons}); the Cube model would not have them. Pass "
            "--allow-metric-loss to export anyway"
        )
    for name, reason in writer.lost.items():
        warnings.append(f"metrics.{name}: {reason}; it is not exported to Cube")

    if writer.claims:
        fields = ", ".join(f"$user.{f} as securityContext.{c}" for f, c in writer.claims.items())
        warnings.append(
            f"user_context: the row filters read {fields}. Cosmos denies a query when the user "
            "lacks one; Cube must reject such a security context too (in checkAuth), or its "
            "filters may not hide the rows"
        )
    if project.timezone:
        warnings.append(
            f"timezone: not exported to Cube. Model timestamps are local time, so keep Cube's "
            "query timezone at UTC (Cube would otherwise convert them and shift day, week and "
            "month buckets); relative dates such as today then follow UTC in Cube, not "
            f"{project.timezone}"
        )
    out = writer.cubes()  # also finds the segments a measure's name keeps out
    for name, cubes in writer.rules.items():
        segments = [c for c in cubes if c not in writer.clashes.get(name, set())]
        written = (
            f"as the segment `{name}` of the {'cube' if len(segments) == 1 else 'cubes'} "
            f"{', '.join(segments)} and in "
            if segments
            else "in "
        )
        metrics = [m for c in cubes for m in cubes[c]]
        warnings.append(rule_note(writer.graph.rules[name], "Cube", written, metrics))
        for cube in sorted(writer.clashes.get(name, set())):
            warnings.append(
                f"business_rules.{name}: not written as a segment of the cube `{cube}`, which "
                "has a measure of the same name; the filters that read it still carry it"
            )
    for key in _CUBE_LATER:
        items = getattr(project, key)
        if key == "business_rules" and writer.rules:
            rest = [r.name for r in items if r.name not in writer.rules]
            if rest:
                warnings.append(
                    f"{key}: not exported to Cube yet ({len(rest)} in the project that no "
                    f"exported metric's filter reads: {', '.join(rest)})"
                )
            continue
        if items:
            warnings.append(f"{key}: not exported to Cube yet ({len(items)} in the project)")
    if project.custom_extensions:
        warnings.append(
            f"custom_extensions: {', '.join(project.custom_extensions)} not exported to Cube yet"
        )
    text = yaml.safe_dump({"cubes": out}, sort_keys=False, allow_unicode=True, width=100)
    return ExportResult(text, list(dict.fromkeys(warnings)))


class _CubeWriter:
    """Builds the cubes from a compiled graph and decides where each metric goes."""

    def __init__(self, graph, warnings: list[str]) -> None:
        self.graph = graph
        self.warnings = warnings
        self.lost: dict[str, str] = {}
        self.placed: dict[str, str] = {}  # member -> cube it is written on
        self.leaves: dict[str, set[str]] = {}  # member -> cubes whose measures it aggregates
        self.staged: set[str] = set()  # multi-stage measures (offsets and what uses them)
        # predicate rule -> cube -> metrics whose filter reads it there (DEC-93)
        self.rules: dict[str, dict[str, list[str]]] = {}
        self.clashes: dict[str, set[str]] = {}  # rule -> cubes with a measure of its name
        self._helpers: dict[str, list[tuple[str, dict[str, Any], set[str]]]] = {}
        self.measures: dict[str, list[dict[str, Any]]] = {m: [] for m in graph.models}
        for node in graph.models.values():
            for measure in node.spec.measures:
                self.placed[measure.name] = node.name
                self.leaves[measure.name] = {node.name}
                self.measures[node.name].append(self._measure(measure))
        for metric in graph.project.metrics:
            self._place(metric.name)
        self.policy_lost: dict[str, str] = {}  # model.row_filter -> why it is not exported
        self.claims: dict[str, str] = {}  # $user field -> security context attribute
        self.policies = {name: self._policy(node.spec) for name, node in graph.models.items()}

    # -- cubes ------------------------------------------------------------------------------

    def cubes(self) -> list[dict[str, Any]]:
        out = []
        for node in self.graph.models.values():
            spec = node.spec
            cube: dict[str, Any] = {"name": spec.name, "sql_table": spec.table}
            if spec.data_source:
                cube["data_source"] = spec.data_source
            if spec.description:
                cube["description"] = spec.description
            policy, names = self.policies[spec.name]
            meta = {"owner": spec.owner} if spec.owner else {}
            if names:
                meta["row_filters"] = names  # so `cosmos import cube` gets the names back
            if meta:
                cube["meta"] = meta
            joins = self._joins(spec.name)
            if joins:
                cube["joins"] = joins
            cube["dimensions"] = self._dimensions(spec)
            if self.measures[spec.name]:
                cube["measures"] = self.measures[spec.name]
            segments = self._segments(spec.name)
            if segments:
                cube["segments"] = segments
            if policy:
                cube["access_policy"] = [policy]
            out.append(cube)
        return out

    def _segments(self, cube: str) -> list[dict[str, Any]]:
        """Each predicate rule an exported metric's filter reads on this cube, as a segment
        with the rule's current version, which ``import_cube`` reads back as the rule (DEC-93).
        """
        out = []
        taken = {m["name"] for m in self.measures[cube]}
        for name, cubes in self.rules.items():
            if cube not in cubes:
                continue
            if name in taken:
                self.clashes.setdefault(name, set()).add(cube)
                continue
            rule = self.graph.rules[name]
            sql = _cube_sql(rule_sql(self.graph, rule, cube))
            item: dict[str, Any] = {"name": name, "sql": sql}
            if rule.description:
                item["description"] = rule.description
            out.append(item)
        return out

    # -- access policy ----------------------------------------------------------------------

    def _policy(self, spec) -> tuple[dict[str, Any] | None, list[str]]:
        """One policy for every role: Cube grants each matching policy's rows, so two
        policies would OR the row filters, and a role without a policy would see nothing or,
        with ``role: "*"`` missing, bypass it. All row filters go in one ``row_level`` list,
        which Cube ANDs, as the planner does."""
        filters, names = [], []
        for row_filter in spec.row_filters:
            try:
                filters.append(self._row_filter(row_filter.filter, spec))
            except _NotExported as exc:
                self.policy_lost[f"{spec.name}.{row_filter.name}"] = str(exc)
                continue
            names.append(row_filter.name)
        hidden = [d.name for d in spec.dimensions if d.sensitivity]
        if not (filters or hidden):
            return None, []
        policy: dict[str, Any] = {"role": "*"}
        if filters:
            policy["row_level"] = {"filters": filters}
        if hidden:
            policy["member_level"] = {"includes": "*", "excludes": hidden}
        return policy, names

    def _row_filter(self, text: str, spec) -> dict[str, Any]:
        refs: list[str] = []
        users: list[str] = []

        def mask_ref(match):
            refs.append(match.group(1))
            return f"__ref_{len(refs) - 1}"

        def mask_user(match):
            users.append(match.group(1))
            return f"__user_{len(users) - 1}"

        for ref in REF_RE.findall(text):
            if ref.startswith("rule."):
                raise _NotExported(f"it reads the business rule `{ref}`")
        try:
            tree = sqlglot.parse_one(USER_RE.sub(mask_user, REF_RE.sub(mask_ref, text)))
        except sqlglot.errors.SqlglotError:
            raise _NotExported("its filter does not parse") from None

        def shown(node: exp.Expression) -> str:
            sql = re.sub(r"__ref_(\d+)", lambda m: "{" + refs[int(m.group(1))] + "}", node.sql())
            return re.sub(r"__user_(\d+)", lambda m: "$user." + users[int(m.group(1))], sql)

        def member(node: exp.Expression):
            if not (
                isinstance(node, exp.Column) and not node.table and node.name.startswith("__ref_")
            ):
                raise _NotExported(f"`{shown(node)}` is not a dimension of the cube")
            text = refs[int(node.name.removeprefix("__ref_"))]
            try:
                dim = self.graph.resolve_dimension(text, context=spec.name)
            except QueryError as exc:
                raise _NotExported(f"`{text}` does not resolve ({exc})") from None
            if dim.model != spec.name:
                raise _NotExported(f"it uses `{text}` from another cube ({dim.model})")
            if dim.grain:
                raise _NotExported(f"it uses a time grain (`{text}`)")
            own = next((d for d in spec.dimensions if d.name == dim.name), None)
            if own is None:
                raise _NotExported(f"it reads the business rule `{text}`")
            if own.type not in ("categorical", "number"):
                raise _NotExported(f"it filters the {own.type} dimension `{text}`")
            if own.sensitivity:
                raise _NotExported(
                    f"it filters `{text}`, which member_level hides, and a policy on a hidden "
                    "member is not checked against Cube's runtime"
                )
            return own

        def value(node: exp.Expression, dim) -> str:
            if isinstance(node, exp.Column) and node.name.startswith("__user_"):
                field = users[int(node.name.removeprefix("__user_"))]
                claim = self.graph.project.user_context[field].claim
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", claim):
                    raise _NotExported(
                        f"`$user.{field}` reads the claim `{claim}`, not a plain security "
                        "context attribute"
                    )
                self.claims[field] = claim
                return "{ securityContext." + claim + " }"
            if isinstance(node, exp.Literal):
                # Braces would read as a Cube template; masked names inside a string are not
                # what the planner sees.
                plain = not re.search(r"[{}]|__ref_|__user_", node.this)
                if node.is_string and dim.type == "categorical" and plain:
                    return node.this
                # Plain numbers only (no exponent), the ones `cosmos import cube` reads back.
                if not node.is_string and dim.type == "number" and _NUMBER.match(node.this):
                    return node.this
            raise _NotExported(
                f"it compares `{dim.name}` with `{shown(node)}`; only $user, a string for a "
                "categorical dimension and a number for a number dimension are exported"
            )

        def build(node: exp.Expression) -> dict[str, Any]:
            if isinstance(node, exp.Paren):
                return build(node.this)
            if isinstance(node, exp.And | exp.Or):
                key = "and" if isinstance(node, exp.And) else "or"
                items: list[dict[str, Any]] = []
                for part in (node.this, node.expression):
                    sub = build(part)
                    items.extend(sub[key] if set(sub) == {key} else [sub])
                return {key: items}
            if isinstance(node, exp.In) and not any(
                v for k, v in node.args.items() if k not in ("this", "expressions")
            ):
                dim = member(node.this)
                values = [value(v, dim) for v in node.expressions]
                return {"member": dim.name, "operator": "equals", "values": values}
            op = _SQL_OPS.get(type(node))
            if op is None:
                raise _NotExported(
                    f"its condition `{shown(node)}` has no exact Cube filter (=, IN, and <, <=, "
                    ">, >= on numbers, joined by AND and OR; Cube's notEquals and notIn keep "
                    "null rows that SQL drops)"
                )
            left, right = node.this, node.expression
            if isinstance(right, exp.Column) and right.name.startswith("__ref_"):
                left, right, op = right, left, _FLIPPED[op]
            dim = member(left)
            if op != "equals" and dim.type != "number":
                raise _NotExported(f"it orders the {dim.type} dimension `{dim.name}`")
            return {"member": dim.name, "operator": op, "values": [value(right, dim)]}

        return build(tree)

    def _dimensions(self, spec) -> list[dict[str, Any]]:
        dims: list[dict[str, Any]] = []
        for dim in spec.dimensions:
            item: dict[str, Any] = {
                "name": dim.name,
                "sql": _cube_sql(dim.expr or dim.name),
                "type": _CUBE_TYPE[dim.type],
            }
            if dim.description:
                item["description"] = dim.description
            if dim.sensitivity:
                item["meta"] = {"sensitivity": dim.sensitivity}
            dims.append(item)
        primary = next((e for e in spec.entities if e.type == "primary"), None)
        if primary is None:
            return dims
        # Cube's primary key is a dimension: the one with the key's expression, or a hidden one.
        key = primary.expr or primary.name
        same = next((d for d in dims if d["sql"] == _cube_sql(key)), None)
        if same is not None:
            same["primary_key"] = True
            return dims
        taken = {d.name for d in spec.dimensions} | {m["name"] for m in self.measures[spec.name]}
        base = key if _IDENT.fullmatch(key) else f"{primary.name}_key"
        name, n = base, 2
        while name in taken:
            name, n = f"{base}_{n}", n + 1
        hidden = {"name": name, "sql": _cube_sql(key), "type": "string"}
        return [{**hidden, "primary_key": True, "public": False}, *dims]

    def _joins(self, model: str) -> list[dict[str, Any]]:
        """The many-to-one joins the engine infers from entities, on the many side."""
        out = []
        for edge in self.graph.edges.get(model, []):
            local, remote = edge.source_expr, edge.target_expr
            if not (_IDENT.fullmatch(local) and _IDENT.fullmatch(remote)):
                self.warnings.append(
                    f"semantic_models.{model}.entities.{edge.entity}: the join to "
                    f"{edge.target} uses an expression; Cube gets it, but `cosmos import cube` "
                    "reads back only joins between two columns"
                )
            target = _prefixed(remote, "{" + edge.target + "}")
            out.append(
                {
                    "name": edge.target,
                    "relationship": "many_to_one",
                    "sql": f"{_cube_sql(local)} = {target}",
                }
            )
        return out

    # -- measures and metrics ---------------------------------------------------------------

    def _measure(self, measure, *, name: str | None = None) -> dict[str, Any]:
        item: dict[str, Any] = {"name": name or measure.name, "type": measure.agg}
        text = measure.expr or (None if measure.agg == "count" else measure.name)
        if text is not None:
            sql = _cube_sql(text)
            if measure.agg == "avg":
                # Real, as the planner averages: an integer AVG truncates in SQL Server.
                sql = f"1e0 * {sql}" if _IDENT.fullmatch(text) else f"1e0 * ({sql})"
            item["sql"] = sql
        if name is None and measure.description:
            item["description"] = measure.description
        return item

    def _ref(self, member: str, cube: str) -> str:
        where = self.placed[member]
        return "{" + (member if where == cube else f"{where}.{member}") + "}"

    def _use(self, ref: str) -> str:
        """A member a metric references, placed first when it is a metric."""
        name = ref.split(".")[-1]
        metric = self.graph.metrics.get(name)
        if isinstance(metric, CumulativeMetric):
            # The planner refuses a cumulative metric inside another metric, so its numbers
            # are not defined in Cosmos; Cube must not get a definition of its own.
            raise _NotExported(
                f"it uses the cumulative metric `{name}`, and Cosmos does not compute a "
                "cumulative metric inside another one"
            )
        if name not in self.placed and metric is not None:
            self._place(name)
        if name not in self.placed:
            raise _NotExported(f"it uses `{name}`, which is not exported")
        return name

    def _place(self, name: str) -> None:
        if name in self.placed or name in self.lost:
            return
        metric = self.graph.metrics[name]
        try:
            cube, item, leaves = self._metric(metric)
            helpers = self._helpers.pop(name, [])
        except _NotExported as exc:
            self._helpers.pop(name, None)
            self.lost[name] = str(exc)
            return
        for where, helper, under in helpers:
            # The shifted reads of a metric that also reads members unshifted (DEC-51).
            self.placed[helper["name"]] = where
            self.leaves[helper["name"]] = under
            self.staged.add(helper["name"])
            self.measures[where].append(helper)
        if item.get("multi_stage"):
            self.staged.add(name)
        if metric.label:
            item["title"] = metric.label
        if metric.description:
            item["description"] = metric.description
        if metric.owner:
            item["meta"] = {"owner": metric.owner}
        display, note = _cube_format(metric)
        item.update(display)
        if note:
            self.warnings.append(note)
        self.placed[name] = cube
        self.leaves[name] = leaves
        self.measures[cube].append(item)
        if len(leaves) > 1:
            self.warnings.append(
                f"metrics.{name}: it spans cubes ({', '.join(sorted(leaves))}); {_SPANS_CUBES}"
            )

    def _metric(self, metric) -> tuple[str, dict[str, Any], set[str]]:
        if isinstance(metric, SimpleMetric):
            node, measure = self.graph.measure(metric.measure)
            item = self._measure(measure, name=metric.name)
            if metric.filter:
                sql, rules = self._condition(metric.filter, node.name)
                item["filters"] = [{"sql": sql}]
                for rule in rules:
                    self.rules.setdefault(rule, {}).setdefault(node.name, []).append(metric.name)
            return node.name, item, {node.name}
        if isinstance(metric, RatioMetric):
            if metric.denominator_over is not None:
                raise _NotExported(
                    "it is a share of the total (`denominator_over: all`, DEC-79), whose denominator ignores the query's grouping; a Cube "
                    "`number` measure cannot express it yet"
                )
            if metric.filter:
                raise _NotExported(
                    "it has a filter, and a Cube `number` measure cannot filter the measures "
                    "it uses"
                )
            num, den = self._use(metric.numerator), self._use(metric.denominator)
            cube = self.placed[num]
            sql = f"1e0 * {self._ref(num, cube)} / NULLIF({self._ref(den, cube)}, 0)"
            item = self._number(metric.name, sql, staged={num, den} & self.staged)
            return cube, item, self.leaves[num] | self.leaves[den]
        if isinstance(metric, DerivedMetric):
            return self._derived(metric)
        return self._cumulative(metric)

    def _cumulative(self, metric: CumulativeMetric) -> tuple[str, dict[str, Any], set[str]]:
        """A ``grain_to_date`` running total of a ``sum`` or ``count`` measure: a measure with a
        ``to_date`` rolling window, which sums the rows from the start of the period to the end
        of each time bucket, as the planner's running total does. A ``window: N days`` over a
        ``sum``, ``count``, ``min`` or ``max`` measure (DEC-30): a measure with
        ``rolling_window: {trailing: N day, offset: end}``, which aggregates the rows after the
        end of the bucket minus N days, up to the end of the bucket; at day grain, the days
        D - (N - 1) to D, as the planner's window. A ``window: N weeks`` (DEC-27) is written as
        its days, ``trailing: 7N day``: Cube's Oracle query drops a ``week`` interval and its
        Presto and Trino queries render one that may not parse, so weeks are never written."""
        if metric.window:
            days = metric.window_days()
            if days is None:
                raise _NotExported(
                    f"it is cumulative over a rolling window (`{metric.window}`) that is not in "
                    "days or weeks, and the Cube export carries only windows in days or weeks"
                )
            node, measure = self.graph.measure(metric.measure)
            if measure.agg in RECOMPUTED_WINDOW_AGGS:
                raise _NotExported(
                    f"it is a rolling window over a `{measure.agg}` measure, which Cosmos "
                    "recomputes from the facts of each window "
                    f"({RECOMPUTED_WINDOW_DECISIONS[measure.agg]}); the Cube export does not "
                    "carry it until Cube's numbers are checked against the engine's"
                )
            if measure.agg not in WINDOW_AGGS:
                raise _NotExported(
                    "it is a rolling window over a measure that aggregates with "
                    f"`{measure.agg}`, and the Cube export carries rolling windows of `sum`, "
                    "`count`, `min` and `max` measures only"
                )
            item = self._measure(measure, name=metric.name)
            item["rolling_window"] = {"trailing": f"{days} day", "offset": "end"}
            return node.name, item, {node.name}
        if not metric.grain_to_date:
            raise _NotExported(
                "it is cumulative without `grain_to_date`, and the Cube export carries only "
                "running totals from the start of a period"
            )
        node, measure = self.graph.measure(metric.measure)
        if measure.agg not in _TO_DATE_AGGS:
            raise _NotExported(
                f"it is cumulative over a measure that aggregates with `{measure.agg}`, and the Cube export carries "
                "running totals of `sum` and `count` measures only"
            )
        item = self._measure(measure, name=metric.name)
        item["rolling_window"] = {"type": "to_date", "granularity": metric.grain_to_date}
        self.warnings.append(
            f"metrics.{metric.name}: exported as a Cube `to_date` window, which gives the same "
            "numbers only for queries with one time dimension at a grain that nests in the "
            f"`{metric.grain_to_date}` period; Cube also returns buckets without rows and leaves "
            'out rows with a null time. See "Running totals" under "Exporting Cube" in '
            "docs/interoperability.md"
        )
        return node.name, item, {node.name}

    def _number(self, name: str, sql: str, *, staged: Any, shift: str | None = None) -> dict:
        """A ``number`` measure; ``multi_stage`` when it reads a multi-stage measure or shifts
        its members with ``time_shift`` (DEC-51), as Cube requires."""
        item: dict[str, Any] = {"name": name, "type": "number"}
        if staged or shift:
            item["multi_stage"] = True
        item["sql"] = sql
        if shift:
            item["time_shift"] = [{"interval": _cube_interval(shift), "type": "prior"}]
        return item

    def _derived(self, metric) -> tuple[str, dict[str, Any], set[str]]:
        refs: list[str] = []

        def mask(match):
            refs.append(match.group(1))
            return f"__ref_{len(refs) - 1}"

        tree = sqlglot.parse_one(REF_RE.sub(mask, metric.expr))
        bare = [c.sql() for c in tree.find_all(exp.Column) if not c.name.startswith("__ref_")]
        if bare:
            raise _NotExported(
                f"its expression uses bare columns ({', '.join(bare)}), and a Cube `number` "
                "measure references measures only"
            )
        offsets = metric.offsets()
        # Every reference read at one offset, with no alias: one measure with `time_shift`,
        # which shifts all the members it reads. Otherwise each shifted read is a measure of
        # its own, `<metric>__<name>`, that the metric reads (DEC-51).
        shift = None
        if (
            offsets
            and not metric.aliases()
            and set(refs) <= set(offsets)
            and len({_cube_interval(o) for o in offsets.values()}) == 1
        ):
            shift = next(iter(offsets.values()))
        placed: dict[str, str] = {}
        helpers: list[tuple[str, dict[str, Any], set[str]]] = []
        names: list[str] = []
        for ref in refs:
            if ref not in offsets or shift:
                names.append(self._use(metric.target(ref)))
                continue
            helper = f"{metric.name}__{ref}"
            if helper not in placed:
                taken = set(self.graph.metrics) | set(self.graph.measure_owner) | set(self.placed)
                if helper in taken:
                    raise _NotExported(
                        f"it reads `{ref}` at an earlier period, and `{helper}`, the name of the "
                        "measure that would shift it, is already taken"
                    )
                target = self._use(metric.target(ref))
                where = self.placed[target]
                placed[helper] = where
                sql = self._ref(target, where)
                item = self._number(helper, sql, staged=True, shift=offsets[ref])
                helpers.append((where, item, self.leaves[target]))
            names.append(helper)

        def ref_of(name: str, cube: str) -> str:
            where = placed.get(name) or self.placed[name]
            return "{" + (name if where == cube else f"{where}.{name}") + "}"

        cube = placed.get(names[0]) or self.placed[names[0]]
        under = {h["name"]: leaves for _, h, leaves in helpers}
        leaves: set[str] = set().union(*(under.get(n) or self.leaves[n] for n in names))
        if not tree.find(exp.Div):
            it = iter(names)
            sql = REF_RE.sub(lambda m: ref_of(next(it), cube), metric.expr)
        else:
            sql = re.sub(
                r"__ref_(\d+)",
                lambda m: ref_of(names[int(m.group(1))], cube),
                real_division(tree).sql(),
            )
        staged = bool(helpers) or bool(set(names) & self.staged)
        item = self._number(metric.name, sql, staged=staged, shift=shift)
        if offsets:
            self._helpers[metric.name] = helpers
            self._warn_offsets(metric)
        return cube, item, leaves

    def _warn_offsets(self, metric: DerivedMetric) -> None:
        """Where Cube's ``time_shift`` gives the planner's numbers, and where not (DEC-51)."""
        offsets, aliases = metric.offsets(), metric.aliases()
        reads = ", ".join(
            f"`{metric.target(ref)}`"
            + (f" (as `{ref}`)" if ref in aliases else "")
            + f" by `{offset}`"
            + (
                f" (`interval: {_cube_interval(offset)}`)"
                if _cube_interval(offset) != offset
                else ""
            )
            for ref, offset in offsets.items()
        )
        grains = [
            g
            for g in ("day", "week", "month", "quarter", "year")
            if all(not offset_grain_problem(o, g) for o in offsets.values())
        ]
        self.warnings.append(
            f"metrics.{metric.name}: Cube shifts {reads} with a multi-stage `time_shift`, which "
            "needs Cube's Tesseract planner (the default from Cube 1.7.0). Cube adds the "
            "interval to each row's time before truncating it to the query's grain; at the "
            f"grains Cosmos accepts ({', '.join(grains)}) the shifted rows fill exactly the "
            "later period, so the periods both return have the same numbers. Cube also answers "
            "grains Cosmos refuses (a month shift by day clamps month ends) and shifts every "
            "time dimension of the query; it full-joins the shifted values, so it also returns "
            "periods without facts whose earlier period has some; and it applies a date range "
            "to the shifted time, so a range that cuts a period reads the same dates moved "
            "back, while Cosmos reads the whole earlier period of each row the range keeps. "
            "A Cube query with no time member applies "
            "no shift and returns the unshifted total, and one with only a date range returns "
            "the earlier period's total; Cosmos refuses both requests"
        )

    def _condition(self, flt: str, model: str) -> tuple[str, list[str]]:
        """A metric filter over the measure's own cube, as Cube SQL, and the predicate rules it
        reads: each one is written as its current version over the cube's columns, in
        parentheses (DEC-93)."""
        if USER_RE.search(flt):
            raise _NotExported("its filter uses $user, which only Cosmos resolves")
        node = self.graph.models[model]
        own = {d.name for d in node.spec.dimensions}
        rules: list[str] = []

        def ref(match):
            text = match.group(1)
            try:
                dim = self.graph.resolve_dimension(text, context=model)
            except QueryError as exc:
                raise _NotExported(
                    f"its filter reference `{text}` does not resolve ({exc})"
                ) from None
            if dim.model != model:
                raise _NotExported(f"its filter uses `{text}` from another cube ({dim.model})")
            if dim.grain:
                raise _NotExported(f"its filter uses a time grain (`{text}`)")
            if dim.name not in own:
                rule = self.graph.rules[dim.name]
                refusal = rule_refusal(rule, text)
                if refusal:
                    raise _NotExported(refusal)
                sql = rule_sql(self.graph, rule, model)
                if re.search(r"[{}]", sql):
                    raise _NotExported(
                        f"its filter uses the business rule `{text}`, whose SQL has braces, "
                        "which Cube reads as member references"
                    )
                rules.append(rule.name)
                return f"({_cube_sql(sql)})"
            spec = node.dimensions[dim.name]
            text = spec.expr or spec.name
            return _cube_sql(text) if _IDENT.fullmatch(text) else f"({_cube_sql(text)})"

        sql = REF_RE.sub(ref, flt)
        return sql, list(dict.fromkeys(rules))
