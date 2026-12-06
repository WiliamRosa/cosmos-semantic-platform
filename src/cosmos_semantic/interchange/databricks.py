"""Exporting to Databricks Unity Catalog metric views (DEC-42, DEC-73).

Layout: one metric view per model that has measures, sourced on the model's table. Its
``joins`` are the model's many-to-one joins one step away (the ones the engine infers from
entities), as ``source.<key> = <model>.<key>``; its ``dimensions`` are the model's own and those
of the joined models (``customers_segment``); its ``measures`` are the model's measures and the
simple, ratio and derived metrics whose measures all live on that model.

Each measure is one aggregate expression, built the way the planner builds it: a metric filter
goes inside the aggregation (``SUM(CASE WHEN status = 'completed' THEN amount END)``), a ratio is
``CAST(num AS DOUBLE) / NULLIF(den, 0)``, every division in a derived metric is real and null on
a zero denominator, and ``avg`` averages ``CAST(x AS DOUBLE)``. Metrics are written inline
rather than with ``MEASURE()`` composition, so they work on every metric view version.

What the export cannot express exactly is refused, unless the caller accepts the loss: running
totals and rolling windows, offsets, metrics spanning models, and filters on another model, a
time grain, a business rule or ``$user``. Row filters and sensitivity are not exported
(governance stays in Cosmos), nor are dimensions reached through more than one join and
owners; each one present is a warning.

Metadata (DEC-73): the export writes metric view YAML version 1.1 by default, which carries a
model's description as the view's ``comment``, a dimension's, measure's or metric's description
as its ``comment``, a metric's label as its ``display_name``, and the labels of the glossary
concepts that map to a dimension, measure or metric as its ``synonyms``. Only fields that are
set are written, and the expressions are the same in both versions. ``yaml_version="0.1"``
writes the first slice's YAML, for workspaces without 1.1, with descriptions and labels as a
warning.

Import (DEC-75, first slice): ``import_databricks`` reads metric view YAML, ``version`` 0.1 and
1.1, one or more documents per file. Each view's ``source`` table becomes a model named after
the table's last part (views on the same table share one model); each ``joins`` entry with an
equality ``on`` (or a one-column ``using``) becomes a many-to-one join through entities: a
foreign entity on the view's model and a primary one (unique, when the model already has
another primary key) on the joined table's model; ``dimensions`` over the view's own columns
become its dimensions, and those over one join's columns become dimensions of the joined model
(``customers_segment`` with ``expr: customers.segment`` comes back as ``customers.segment``);
measures whose ``expr`` is a plain ``SUM``, ``COUNT``, ``COUNT(DISTINCT ...)``, ``AVG``, ``MIN``
or ``MAX`` of one of the source's columns (or ``COUNT(*)``) become measures. ``comment`` becomes
a description and a measure's ``display_name`` a simple metric with that label over a
``<name>__base`` measure. Metric views have no dimension types, so every dimension comes in as
``categorical``. Everything else (window measures, ``FILTER`` clauses, other expressions,
measures that refer to other measures, nested joins, a view ``filter``, SQL sources) is skipped
with a warning that names it.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import Any

import sqlglot
import yaml
from sqlglot import exp

from cosmos_semantic.errors import QueryError
from cosmos_semantic.expressions import (
    STANDARD_SQL,
    parse_template,
    qualify,
    ref_index,
    substitute,
)
from cosmos_semantic.interchange import ExportResult, ImportResult
from cosmos_semantic.interchange.cube import _plural, refuse_policy_loss
from cosmos_semantic.spec import (
    CumulativeMetric,
    DerivedMetric,
    Project,
    RatioMetric,
    SimpleMetric,
)

DIALECT = "databricks"
# The metric view YAML versions this export writes, and the default (DEC-73).
EXPORT_VERSIONS = ("0.1", "1.1")
DEFAULT_VERSION = "1.1"
# Databricks takes at most this many synonyms per dimension or measure.
MAX_SYNONYMS = 10
# The name a metric view gives its own source in join conditions.
SOURCE = "source"
_LATER = ("business_rules", "glossary", "teams", "systems", "processes")
_AGGS = {"sum": exp.Sum, "min": exp.Min, "max": exp.Max, "avg": exp.Avg}


class _NotExported(Exception):
    """A metric the Databricks export cannot carry; the message is the reason."""


def _own(text: str) -> exp.Expression:
    """A column expression of the view's own model, each bare column written ``source.<col>``,
    so it cannot be confused with a joined model's column of the same name."""
    return qualify(text, SOURCE, DIALECT)


# Functions that read the clock: in a metric view they follow the warehouse's clock, while the
# planner pins them to the query's as_of.
_CLOCK = (
    exp.CurrentDate,
    exp.CurrentDatetime,
    exp.CurrentTime,
    exp.CurrentTimestamp,
    exp.CurrentTimestampLTZ,
)
_CLOCK_NAMES = {"NOW", "GETDATE", "SYSDATE", "SYSTIMESTAMP", "CURDATE", "LOCALTIMESTAMP"}


def _reads_clock(tree: exp.Expression) -> bool:
    return any(
        isinstance(node, _CLOCK)
        or (isinstance(node, exp.Anonymous) and str(node.this).upper() in _CLOCK_NAMES)
        for node in tree.walk()
    )


def _sql(tree: exp.Expression) -> str:
    return tree.sql(dialect=DIALECT)


def _double(tree: exp.Expression) -> exp.Expression:
    return exp.Cast(this=tree, to=exp.DataType.build("double"))


def _divide(num: exp.Expression, den: exp.Expression) -> exp.Expression:
    """Real division, null on a zero denominator, as the planner divides."""
    return exp.Div(
        this=_double(num), expression=exp.Nullif(this=den, expression=exp.Literal.number(0))
    )


def export_databricks(
    project: Project,
    *,
    catalog: str | None = None,
    allow_policy_loss: bool = False,
    allow_metric_loss: bool = False,
    yaml_version: str = DEFAULT_VERSION,
) -> ExportResult:
    """Writes one Databricks metric view YAML document per model with measures, each after a
    comment naming its model. See ``metric_views``."""
    views, warnings = metric_views(
        project,
        catalog=catalog,
        allow_policy_loss=allow_policy_loss,
        allow_metric_loss=allow_metric_loss,
        yaml_version=yaml_version,
    )
    docs = [
        f"# Metric view for the model `{name}`\n"
        + yaml.safe_dump(view, sort_keys=False, allow_unicode=True, width=100)
        for name, view in views.items()
    ]
    return ExportResult("---\n".join(docs), warnings)


def metric_views(
    project: Project,
    *,
    catalog: str | None = None,
    allow_policy_loss: bool = False,
    allow_metric_loss: bool = False,
    yaml_version: str = DEFAULT_VERSION,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The metric views (model name -> YAML document) and the warnings. Refuses, unless
    ``allow_policy_loss``, a project with row filters or sensitivity, and, unless
    ``allow_metric_loss``, one with metrics a metric view cannot carry here. ``catalog``
    prefixes each two-part table name (``schema.table``). ``yaml_version`` is ``1.1`` (with
    comments, display names and synonyms) or ``0.1``."""
    from cosmos_semantic.compiler import compile_project
    from cosmos_semantic.errors import MetricLossError

    yaml_version = str(yaml_version)
    if yaml_version not in EXPORT_VERSIONS:
        raise ValueError(
            f"metric view YAML version `{yaml_version}` is not written (only "
            f"{' and '.join(EXPORT_VERSIONS)})"
        )
    metadata = yaml_version != "0.1"
    graph = compile_project(project)  # only valid models are exported
    warnings: list[str] = []
    refuse_policy_loss(project, "Databricks", allow_policy_loss, warnings)

    writer = _Writer(graph, warnings, metadata)
    if writer.lost and not allow_metric_loss:
        reasons = "; ".join(f"{k}: {v}" for k, v in writer.lost.items())
        raise MetricLossError(
            f"{_plural(len(writer.lost), 'metric')} ({', '.join(writer.lost)}) would NOT be "
            f"exported ({reasons}); the Databricks metric views would not have them. Pass "
            "--allow-metric-loss to export anyway"
        )
    for name, reason in writer.lost.items():
        warnings.append(f"metrics.{name}: {reason}; it is not exported to Databricks")
    views = writer.views(catalog, float(yaml_version))

    if project.user_context:
        warnings.append(
            f"user_context: {', '.join(project.user_context)} not exported to Databricks (only "
            "row filters use it)"
        )
    if project.timezone:
        warnings.append(
            "timezone: not exported to Databricks; relative dates such as today follow the "
            f"warehouse session, not {project.timezone}"
        )
    if metadata:
        owned = [
            *(m.name for m in project.semantic_models if m.owner),
            *(m.name for m in project.metrics if m.owner),
        ]
        if owned:
            warnings.append(
                "owners: not exported to Databricks; a metric view has no owner field "
                f"({len(owned)} members have them)"
            )
    else:
        described = [
            *(m.name for m in project.semantic_models if m.description or m.owner),
            *(m.name for m in project.metrics if m.description or m.label or m.owner),
        ]
        if described:
            warnings.append(
                "descriptions, labels and owners: not exported to Databricks in this slice "
                f"({len(described)} members have them)"
            )
    for key in _LATER:
        items = getattr(project, key)
        if key == "glossary" and metadata:
            if items:
                warnings.append(_glossary_warning(items, writer.synonym_concepts))
        elif items:
            warnings.append(f"{key}: not exported to Databricks yet ({len(items)} in the project)")
    if project.custom_extensions:
        warnings.append(
            f"custom_extensions: {', '.join(project.custom_extensions)} not exported to "
            "Databricks yet"
        )
    return views, list(dict.fromkeys(warnings))


class _Writer:
    """Builds each measure's aggregate expression and decides which view it goes on."""

    def __init__(self, graph, warnings: list[str], metadata: bool = False) -> None:
        self.graph = graph
        self.warnings = warnings
        self.metadata = metadata  # comments, display names and synonyms (version 1.1)
        self.synonym_concepts: set[str] = set()  # glossary concepts written as synonyms
        self.lost: dict[str, str] = {}
        self.current = ""  # the metric being built, for the warnings of its filters
        # model -> measures written on its view, as (name, aggregate expression)
        self.measures: dict[str, list[tuple[str, exp.Expression]]] = {m: [] for m in graph.models}
        for node in graph.models.values():
            for measure in node.spec.measures:
                tree, _ = self._expr(measure.name, None, set())
                self.measures[node.name].append((measure.name, tree))
        for metric in graph.project.metrics:
            self.current = metric.name
            try:
                tree, models = self._expr(metric.name, None, set())
            except _NotExported as exc:
                self.lost[metric.name] = str(exc)
                continue
            if len(models) > 1:
                self.lost[metric.name] = (
                    f"it spans models ({', '.join(sorted(models))}), and a metric view "
                    "aggregates one source table; the engine aggregates each model at its own "
                    "grain"
                )
                continue
            self.measures[models.pop()].append((metric.name, tree))

    # -- views ------------------------------------------------------------------------------

    def views(self, catalog: str | None, version: float) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        partial: list[str] = []
        for node in self.graph.models.values():
            measures = self.measures[node.name]
            if not measures:
                continue
            table = _table(node.spec.table, catalog)
            view: dict[str, Any] = {"version": version}
            if self.metadata and node.spec.description:
                view["comment"] = node.spec.description
            view["source"] = table
            joins, dims = self._joins(node, catalog)
            for name in [table, *(j["source"] for j in joins)]:
                if name.count(".") != 2 and name not in partial:
                    partial.append(name)
            if joins:
                view["joins"] = joins
            taken = {name for name, _ in measures}
            own = [
                ({"name": d.name, "expr": _sql(_own(d.expr or d.name))}, (node.name, d))
                for d in node.spec.dimensions
            ]
            own_names = {d["name"] for d, _ in own}
            view["dimensions"] = []
            for index, (dim, (model, spec)) in enumerate([*own, *dims]):
                if dim["name"] in taken:
                    clash = (
                        "one of the model's own dimensions"
                        if index >= len(own) and dim["name"] in own_names
                        else "a measure"
                    )
                    self.warnings.append(
                        f"semantic_models.{node.name}: the dimension `{dim['name']}` has the "
                        f"name of {clash} in its metric view; dimension skipped"
                    )
                    continue
                taken.add(dim["name"])
                if self.metadata:
                    dim |= self._metadata(
                        f"semantic_models.{node.name}.dimensions.{dim['name']}",
                        dim["name"],
                        spec.description,
                        None,
                        [f"dimension:{model}.{spec.name}", f"dimension:{spec.name}"],
                    )
                view["dimensions"].append(dim)
            if not view["dimensions"]:
                del view["dimensions"]
            view["measures"] = []
            for name, tree in measures:
                measure = {"name": name, "expr": _sql(tree)}
                if self.metadata:
                    member = self.graph.metrics.get(name) or self.graph.measure(name)[1]
                    measure |= self._metadata(
                        f"semantic_models.{node.name}.measures.{name}",
                        name,
                        member.description,
                        getattr(member, "label", None),
                        [f"metric:{name}", f"measure:{name}"],
                    )
                view["measures"].append(measure)
            out[node.name] = view
        if partial:
            self.warnings.append(
                f"source: the tables {', '.join(partial)} are not catalog.schema.table names; "
                "Databricks resolves them against the catalog and schema where the view is "
                "created (pass --catalog)"
            )
        return out

    def _metadata(
        self, where: str, name: str, description: str | None, label: str | None, targets: list
    ) -> dict[str, Any]:
        """``comment``, ``display_name`` and ``synonyms`` of a dimension or measure, those set:
        the synonyms are the labels, in every language, of the glossary concepts that map to
        one of ``targets``, without repeats, the name and the display name."""
        out: dict[str, Any] = {}
        if description:
            out["comment"] = description
        if label:
            out["display_name"] = label
        seen = {name.lower(), (label or "").lower()}
        synonyms: list[str] = []
        for concept in self.graph.project.glossary:
            if concept.maps_to not in targets:
                continue
            self.synonym_concepts.add(concept.concept)
            labels = [
                *concept.pref_label.values(),
                *(text for texts in concept.alt_labels.values() for text in texts),
            ]
            for text in labels:
                if text.strip() and text.lower() not in seen:
                    seen.add(text.lower())
                    synonyms.append(text)
        if len(synonyms) > MAX_SYNONYMS:
            self.warnings.append(
                f"{where}: {len(synonyms)} glossary labels, and a metric view takes at most "
                f"{MAX_SYNONYMS} synonyms; not exported: {', '.join(synonyms[MAX_SYNONYMS:])}"
            )
            synonyms = synonyms[:MAX_SYNONYMS]
        if synonyms:
            out["synonyms"] = synonyms
        return out

    def _joins(
        self, node, catalog: str | None
    ) -> tuple[list[dict[str, Any]], list[tuple[dict[str, str], tuple[str, Any]]]]:
        """The one-step many-to-one joins whose target has dimensions, and those dimensions."""
        edges = self.graph.edges.get(node.name, [])
        targets = [e.target for e in edges]
        joins: list[dict[str, Any]] = []
        dims: list[tuple[dict[str, str], tuple[str, Any]]] = []
        for edge in edges:
            where = f"semantic_models.{node.name}.entities.{edge.entity}"
            target = self.graph.models[edge.target].spec
            if not target.dimensions:
                continue
            if targets.count(edge.target) > 1:
                self.warnings.append(
                    f"{where}: `{node.name}` joins `{edge.target}` more than once; that join "
                    "is not exported"
                )
                continue
            if edge.target == SOURCE:
                self.warnings.append(
                    f"{where}: a joined model named `{SOURCE}` clashes with the metric view's "
                    "name for its own source; join skipped"
                )
                continue
            local = _sql(_own(edge.source_expr))
            remote = _sql(qualify(edge.target_expr, edge.target, DIALECT))
            source = _table(target.table, catalog)
            joins.append({"name": edge.target, "source": source, "on": f"{local} = {remote}"})
            for dim in target.dimensions:
                dims.append(
                    (
                        {
                            "name": f"{edge.target}_{dim.name}",
                            "expr": _sql(qualify(dim.expr or dim.name, edge.target, DIALECT)),
                        },
                        (edge.target, dim),
                    )
                )
        further = sorted(self.graph.reachable(node.name) - {node.name, *targets})
        if further:
            self.warnings.append(
                f"semantic_models.{node.name}: the dimensions of {', '.join(further)} are "
                "reached through more than one join and are not exported (no nested joins in "
                "this slice)"
            )
        return joins, dims

    # -- measures and metrics ---------------------------------------------------------------

    def _expr(
        self, name: str, condition: str | None, stack: set[str]
    ) -> tuple[exp.Expression, set[str]]:
        """The aggregate expression of a measure or metric, with ``condition`` (a metric filter
        from above) applied inside each aggregation, and the models whose measures it uses."""
        g = self.graph
        if name in g.measure_owner:
            node, measure = g.measure(name)
            return self._aggregate(measure, node.name, condition), {node.name}
        if name in self.lost:
            raise _NotExported(f"it uses `{name}`, which is not exported")
        metric = g.metrics[name]
        stack = stack | {name}
        if isinstance(metric, SimpleMetric):
            return self._expr(metric.measure, _and(metric.filter, condition), stack)
        if isinstance(metric, RatioMetric):
            flt = _and(metric.filter, condition)
            num, a = self._expr(metric.numerator, flt, stack)
            den, b = self._expr(metric.denominator, flt, stack)
            return _divide(num, den), a | b
        if isinstance(metric, DerivedMetric):
            if metric.inputs:
                raise _NotExported(
                    "it reads an input at an earlier period (`offset`), which a metric view "
                    "measure cannot express"
                )
            template = parse_template(metric.expr, DIALECT)
            bare = [c.sql() for c in template.tree.find_all(exp.Column) if ref_index(c) is None]
            if bare:
                raise _NotExported(
                    f"its expression uses bare columns ({', '.join(bare)}), not only measures "
                    "and metrics"
                )
            template.tree = template.tree.transform(
                lambda n: _divide(n.this, n.expression) if isinstance(n, exp.Div) else n
            )
            models: set[str] = set()

            def resolve(ref: str) -> exp.Expression:
                tree, used = self._expr(ref, condition, stack)
                models.update(used)
                return tree

            return exp.Paren(this=substitute(template, resolve)), models
        if isinstance(metric, CumulativeMetric):
            if stack != {name}:
                raise _NotExported(f"it uses the cumulative metric `{name}`")
            raise _NotExported(
                "it is a running total or a rolling window, which this slice does not export "
                "to metric views"
            )
        raise _NotExported(f"metrics of type `{metric.type}` are not exported")

    def _aggregate(self, measure, model: str, condition: str | None) -> exp.Expression:
        cond = self._condition(condition, model) if condition else None
        if measure.agg == "count" and measure.expr is None:
            if cond is None:
                return exp.Count(this=exp.Star())
            return exp.Count(this=exp.Case(ifs=[exp.If(this=cond, true=exp.Literal.number(1))]))
        value = _own(measure.expr or measure.name)
        if cond is not None:
            value = exp.Case(ifs=[exp.If(this=cond, true=value)])
        if measure.agg == "count":
            return exp.Count(this=value)
        if measure.agg == "count_distinct":
            return exp.Count(this=exp.Distinct(expressions=[value]))
        if measure.agg == "avg":
            value = _double(value)
        return _AGGS[measure.agg](this=value)

    def _condition(self, text: str, model: str) -> exp.Expression:
        """A metric filter over the measure's own model, with its dimensions' expressions."""
        template = parse_template(text, DIALECT)
        if template.user_fields:
            raise _NotExported("its filter uses $user, which only Cosmos resolves")
        node = self.graph.models[model]

        def resolve(ref: str) -> exp.Expression:
            try:
                dim = self.graph.resolve_dimension(ref, context=model)
            except QueryError as exc:
                raise _NotExported(
                    f"its filter reference `{ref}` does not resolve ({exc})"
                ) from None
            if dim.model in self.graph.rule_models.get(dim.name, ()):
                # A rule is a dimension of its models too; the planner reads the version in
                # effect on rules_as_of, with the clock pinned to as_of.
                raise _NotExported(f"its filter uses the business rule `{dim.name}` (`{ref}`)")
            if dim.model != model:
                raise _NotExported(f"its filter uses `{ref}` from another model ({dim.model})")
            if dim.grain:
                raise _NotExported(f"its filter uses a time grain (`{ref}`)")
            spec = node.dimensions[dim.name]
            return _own(spec.expr or spec.name)

        tree = substitute(template, resolve)
        if _reads_clock(tree):
            self.warnings.append(
                f"metrics.{self.current}: its filter reads the clock (such as CURRENT_DATE); in "
                "the metric view it follows the warehouse's clock, not the query's as_of"
            )
        return tree


def _glossary_warning(concepts: list, written: set[str]) -> str:
    rest = [c.concept for c in concepts if c.concept not in written]
    text = (
        f"glossary: the labels of {_plural(len(written), 'concept')} are exported as synonyms "
        "of the dimensions and measures they map to; their definitions, broader and related "
        "concepts are not exported to Databricks"
    )
    if rest:
        text += (
            f", nor {_plural(len(rest), 'concept')} that map to no exported dimension or "
            f"measure ({', '.join(rest)})"
        )
    return text


def _table(name: str, catalog: str | None) -> str:
    """The table as written, with ``catalog`` before a ``schema.table`` name."""
    return f"{catalog}.{name}" if catalog and name.count(".") == 1 else name


def _and(a: str | None, b: str | None) -> str | None:
    if a and b:
        return f"({a}) AND ({b})"
    return a or b


# -- import (DEC-75) --------------------------------------------------------------------------

# The metric view YAML versions the import reads.
IMPORT_VERSIONS = ("0.1", "1.1")
_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
_TABLE = re.compile(r"^`?[A-Za-z0-9_]+`?(\.`?[A-Za-z0-9_]+`?){0,2}$")
_VIEW_KEYS = ("version", "source", "joins", "dimensions", "measures", "comment", "filter")
_JOIN_KEYS = ("name", "source", "on", "using", "joins")
_MEMBER_KEYS = ("name", "expr", "comment", "display_name", "synonyms")
_PLAIN = {exp.Sum: "sum", exp.Avg: "avg", exp.Min: "min", exp.Max: "max"}
_PLAIN_TEXT = "a plain SUM, COUNT, COUNT(DISTINCT ...), AVG, MIN or MAX of one source column"


class _Skip(Exception):
    """A member the Databricks import cannot carry; the message is the reason."""


def import_databricks(path: str | Path, *, schema: str | None = None) -> ImportResult:
    """Reads Unity Catalog metric view YAML (a file, or a folder of ``.yml`` and ``.yaml``
    files, each with one or more documents). ``schema`` prefixes one-part table names. What a
    Cosmos model cannot carry here is skipped with a warning that names it."""
    root = Path(path)
    files = (
        [root]
        if root.is_file()
        else sorted(p for p in root.rglob("*") if p.suffix in (".yml", ".yaml"))
    )
    reader = _Reader(schema)
    for file in files:
        try:
            docs = list(yaml.safe_load_all(file.read_text(encoding="utf-8")))
        except yaml.YAMLError as exc:
            reader.warnings.append(f"{file.name}: invalid YAML ({exc}); skipped")
            continue
        for index, doc in enumerate(docs, 1):
            if doc is not None:
                reader.add(f"{file.name}#{index}", doc)
    reader.build()
    if not reader.models:
        reader.warnings.append("no metric view found")
    project = Project.model_validate(
        {
            "version": 1,
            "semantic_models": list(reader.models.values()),
            "metrics": reader.metrics,
        }
    )
    return ImportResult(project, list(dict.fromkeys(reader.warnings)))


def _parse(text: Any) -> exp.Expression:
    if not isinstance(text, str) or not text.strip():
        raise _Skip("no `expr`")
    try:
        return sqlglot.parse_one(text, read=DIALECT)
    except sqlglot.errors.SqlglotError:
        raise _Skip(f"`{text}` is not a SQL expression the import can read") from None


def _standard(tree: exp.Expression) -> str:
    """The expression without table qualifiers, written in the authoring format's SQL."""
    stripped = tree.copy().transform(
        lambda n: exp.column(n.this.copy()) if isinstance(n, exp.Column) and n.table else n
    )
    return stripped.sql(dialect=STANDARD_SQL)


class _Reader:
    """Collects the metric views, then builds the models: tables first, so a join can point at
    the model of another view's source, then each view's joins, dimensions and measures."""

    def __init__(self, schema: str | None) -> None:
        self.schema = schema
        self.warnings: list[str] = []
        self.models: dict[str, dict[str, Any]] = {}
        self.tables: dict[str, str] = {}  # table (lower case) -> model name
        self.views: list[tuple[str, str, dict[str, Any]]] = []  # (model, label, document)
        self.metrics: list[dict[str, Any]] = []
        self.taken: set[str] = set()  # measure and metric names, unique in a project
        self.dimensions = 0

    # -- views and tables -------------------------------------------------------------------

    def add(self, label: str, doc: Any) -> None:
        if not isinstance(doc, dict):
            self.warnings.append(f"{label}: not a metric view (a YAML mapping); skipped")
            return
        version = str(doc.get("version"))
        if version not in IMPORT_VERSIONS:
            self.warnings.append(
                f"{label}: metric view version `{doc.get('version')}` is not read (only "
                f"{' and '.join(IMPORT_VERSIONS)}); view skipped"
            )
            return
        table = self._table(doc.get("source"))
        if table is None:
            self.warnings.append(
                f"{label}: `source` is not a table name (a SQL query is not imported); view skipped"
            )
            return
        model = self._model(table, table.rsplit(".", 1)[-1], label)
        if doc.get("comment") and not self.models[model].get("description"):
            self.models[model]["description"] = str(doc["comment"])
        self.views.append((model, label, doc))

    def _table(self, source: Any) -> str | None:
        if not isinstance(source, str) or not _TABLE.match(source.strip()):
            return None
        table = source.strip().replace("`", "")
        if self.schema and "." not in table:
            table = f"{self.schema}.{table}"
        return table

    def _model(self, table: str, wanted: str, where: str) -> str:
        """The model of ``table``, created (named after ``wanted``) when there is none."""
        if table.lower() in self.tables:
            return self.tables[table.lower()]
        base = re.sub(r"[^a-z0-9_]", "_", wanted.lower())[:60] or "model"
        if not _NAME.match(base):
            base = f"_{base}"
        name, n = base, 1
        while name in self.models:
            n += 1
            name = f"{base}_{n}"
        if name != base:
            self.warnings.append(
                f"{where}: the model `{base}` is already the one of another table; the table "
                f"{table} is imported as the model `{name}`"
            )
        self.models[name] = {"name": name, "table": table}
        self.tables[table.lower()] = name
        return name

    # -- members ----------------------------------------------------------------------------

    def build(self) -> None:
        for model, label, doc in self.views:
            where = f"views.{model}"
            for key in doc:
                if key not in _VIEW_KEYS:
                    self.warnings.append(f"{where}: `{key}` is not imported ({label})")
            aliases: dict[str, str | None] = {}
            for join in doc.get("joins") or []:
                self._join(model, join, aliases, where)
            for dim in doc.get("dimensions") or []:
                self._member(
                    where, "dimensions", dim, functools.partial(self._dimension, model, aliases)
                )
            measures = doc.get("measures") or []
            if doc.get("filter"):
                names = [str(m.get("name")) for m in measures if isinstance(m, dict)]
                self.warnings.append(
                    f"{where}: the view's `filter` ({doc['filter']}) has no model equivalent; "
                    f"its measures ({', '.join(names)}) are skipped, since without it they "
                    "would aggregate other rows"
                )
                continue
            names = {m.get("name") for m in measures if isinstance(m, dict)}
            dims = {
                d["name"]: d.get("expr")
                for d in doc.get("dimensions") or []
                if isinstance(d, dict) and isinstance(d.get("name"), str)
            }
            for measure in measures:
                self._member(
                    where,
                    "measures",
                    measure,
                    functools.partial(self._measure, model, names, dims),
                )
        if self.dimensions:
            self.warnings.append(
                f"dimensions: metric views do not declare types, so the {self.dimensions} "
                "dimensions are imported as categorical (boolean for a comparison); set `type: time` "
                "(or number, boolean) "
                "where it applies, so time dimensions can be queried by grain (`__month`)"
            )

    def _member(self, where: str, kind: str, item: Any, read) -> None:
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str):
            self.warnings.append(f"{where}.{kind}: an entry without a `name`; skipped")
            return
        at = f"{where}.{kind}.{name}"
        if not _NAME.match(name) or len(name) > 64:
            self.warnings.append(
                f"{at}: not a Cosmos name (lower case letters, digits and `_`); skipped"
            )
            return
        try:
            read(item)
        except _Skip as exc:
            self.warnings.append(f"{at}: {exc}; skipped")
            return
        for key in item:
            if key not in _MEMBER_KEYS:
                self.warnings.append(f"{at}: `{key}` is not imported")
        if kind == "dimensions" and item.get("display_name"):
            self.warnings.append(
                f"{at}: `display_name` ({item['display_name']}) is not imported; Cosmos "
                "dimensions have no label"
            )
        if item.get("synonyms"):
            synonyms = item["synonyms"]
            listed = ", ".join(map(str, synonyms)) if isinstance(synonyms, list) else synonyms
            self.warnings.append(
                f"{at}: `synonyms` ({listed}) are not imported; in Cosmos they are the "
                "`alt_labels` of a glossary concept that maps to the member"
            )

    def _join(self, model: str, join: Any, aliases: dict[str, str | None], where: str) -> None:
        name = join.get("name") if isinstance(join, dict) else None
        if not isinstance(name, str):
            self.warnings.append(f"{where}.joins: a join without a `name`; skipped")
            return
        at = f"{where}.joins.{name}"
        aliases[name] = None  # until the join is imported
        if join.get("joins"):
            nested = ", ".join(str(j.get("name")) for j in join["joins"] if isinstance(j, dict))
            self.warnings.append(
                f"{at}: nested joins ({nested}) are not imported, nor the dimensions that use them"
            )
        for key in join:
            if key not in _JOIN_KEYS:
                self.warnings.append(f"{at}: `{key}` is not imported")
        table = self._table(join.get("source"))
        if table is None:
            self.warnings.append(f"{at}: `source` is not a table name; join skipped")
            return
        if table.lower() == self.models[model]["table"].lower():
            self.warnings.append(f"{at}: a join of the view's own table; join skipped")
            return
        keys = _join_keys(join, name)
        if keys is None:
            self.warnings.append(
                f"{at}: only `on: source.<column> = {name}.<column>` or `using` with one column "
                "is imported; join skipped"
            )
            return
        local, remote = keys
        target = self._model(table, name, at)
        entity = _target_entity(self.models[target], target, remote)
        source = self.models[model]
        for e in source.get("entities", []):
            if e["name"] == entity:
                if e["type"] == "foreign" and e.get("expr", e["name"]) == local:
                    break
                self.warnings.append(
                    f"{at}: the entity `{entity}` of `{model}` already means something else; "
                    "join skipped"
                )
                return
        else:
            item = {"name": entity, "type": "foreign"}
            if local != entity:
                item["expr"] = local
            source.setdefault("entities", []).append(item)
        aliases[name] = target

    def _dimension(self, model: str, aliases: dict[str, str | None], dim: dict) -> None:
        tree = _parse(dim.get("expr"))
        if any(isinstance(n, exp.AggFunc | exp.Window) for n in tree.walk()):
            raise _Skip("its expression aggregates; a dimension is a column expression")
        tables = set()
        for column in tree.find_all(exp.Column):
            if column.args.get("db"):
                raise _Skip(f"`{column.sql()}` goes through a nested join")
            tables.add(column.table)
        joined = tables - {"", SOURCE}
        name = dim["name"]
        target = model
        if joined:
            if len(joined) > 1 or tables & {"", SOURCE}:
                raise _Skip("it uses columns of more than one table")
            alias = joined.pop()
            if alias not in aliases:
                raise _Skip(f"`{alias}` is not one of the view's joins")
            if aliases[alias] is None:
                raise _Skip(f"the join `{alias}` was not imported")
            target = aliases[alias]
            if name.startswith(f"{alias}_") and _NAME.match(name[len(alias) + 1 :]):
                name = name[len(alias) + 1 :]
        text = _standard(tree)
        # A comparison or a logical expression is a boolean: typed so, the planner writes it
        # in a form every dialect can select (SQL Server has no boolean values).
        kind = (
            "boolean"
            if isinstance(tree, exp.Predicate | exp.Connector | exp.Not)
            else "categorical"
        )
        item: dict[str, Any] = {"name": name, "type": kind}
        if text != name:
            item["expr"] = text
        if dim.get("comment"):
            item["description"] = str(dim["comment"])
        dims = self.models[target].setdefault("dimensions", [])
        for existing in dims:
            if existing["name"] == name:
                if existing.get("expr", name) != item.get("expr", name):
                    raise _Skip(
                        f"`{target}` already has a dimension `{name}` with another expression"
                    )
                if "description" in item:
                    existing.setdefault("description", item["description"])
                return
        dims.append(item)
        self.dimensions += 1

    def _measure(self, model: str, names: set, dims: dict[str, Any], measure: dict) -> None:
        name = measure["name"]
        if "window" in measure:
            raise _Skip("a window measure (`window`) has no Cosmos measure")
        tree = _parse(measure.get("expr"))
        plain = _plain(tree)
        if plain is None:
            raise _Skip(_why_not_plain(tree, names - {name}))
        column = plain[1]
        if column is not None and column in dims and _dimension_column(dims[column]) != column:
            # In a metric view a name in a measure may refer to the view's dimension, which
            # here is not the column of the same name.
            raise _Skip(
                f"it aggregates `{column}`, which is also the name of a dimension of the view "
                "with another expression, so it may mean that dimension rather than the column"
            )
        label = measure.get("display_name")
        base = f"{name}__base" if label else name
        if name in self.taken or base in self.taken:
            raise _Skip("another measure or metric already has this name")
        self.taken.update({name, base})
        agg, column = plain
        item: dict[str, Any] = {"name": base, "agg": agg}
        if column is not None:
            item["expr"] = column
        comment = str(measure["comment"]) if measure.get("comment") else None
        if comment and not label:
            item["description"] = comment
        self.models[model].setdefault("measures", []).append(item)
        if label:
            # A label belongs to a metric: the measure becomes `<name>__base`, as in the Cube
            # import, and the metric keeps the name queries use.
            metric: dict[str, Any] = {
                "name": name,
                "type": "simple",
                "measure": base,
                "label": str(label),
            }
            if comment:
                metric["description"] = comment
            self.metrics.append(metric)


def _own_column(node: exp.Expression) -> str | None:
    """The column's name when ``node`` is a column of the view's source."""
    if (
        isinstance(node, exp.Column)
        and not isinstance(node.this, exp.Star)
        and node.table in ("", SOURCE)
        and not node.args.get("db")
    ):
        return _standard(node)
    return None


def _dimension_column(text: Any) -> str | None:
    """The source column a dimension's expression is, when it is one."""
    if not isinstance(text, str):
        return None
    try:
        return _own_column(sqlglot.parse_one(text, read=DIALECT))
    except sqlglot.errors.SqlglotError:
        return None


def _plain(tree: exp.Expression) -> tuple[str, str | None] | None:
    """(agg, column) when ``tree`` is a plain aggregate of one source column (``column`` is
    None for ``COUNT(*)`` and ``COUNT(1)``); None otherwise."""
    if isinstance(tree, exp.Count):
        arg = tree.this
        if isinstance(arg, exp.Star) or (
            isinstance(arg, exp.Literal) and not arg.is_string and arg.this == "1"
        ):
            return "count", None
        if isinstance(arg, exp.Distinct):
            if len(arg.expressions) == 1 and (col := _own_column(arg.expressions[0])):
                return "count_distinct", col
            return None
        col = _own_column(arg)
        return ("count", col) if col else None
    agg = _PLAIN.get(type(tree))
    if agg is None:
        return None
    arg = tree.this
    if agg == "avg" and isinstance(arg, exp.Cast):
        # `CAST(x AS DOUBLE)` (or `x::double`) is what the export writes for an `avg` measure,
        # which the planner averages as a double. Any other cast (FLOAT is 32-bit in
        # Databricks) changes the numbers, so it is skipped.
        if arg.to.this != exp.DataType.Type.DOUBLE:
            return None
        arg = arg.this
    col = _own_column(arg)
    return (agg, col) if col else None


def _why_not_plain(tree: exp.Expression, measures: set) -> str:
    nodes = list(tree.walk())
    if any(
        (isinstance(n, exp.Anonymous) and str(n.this).upper() == "MEASURE")
        or (isinstance(n, exp.Column) and not n.table and n.name in measures)
        for n in nodes
    ):
        return "it refers to other measures, which this slice does not import"
    if (
        isinstance(tree, exp.Avg)
        and isinstance(tree.this, exp.Cast)
        and tree.this.to.this != exp.DataType.Type.DOUBLE
    ):
        return (
            f"AVG over a cast to {tree.this.to.sql(dialect=DIALECT)}, not DOUBLE, would not "
            "average as the planner does"
        )
    if any(isinstance(n, exp.Filter) for n in nodes):
        return "a `FILTER` clause has no Cosmos measure (write it as a metric filter)"
    if any(isinstance(n, exp.Window) for n in nodes):
        return "a window function has no Cosmos measure"
    if any(isinstance(n, exp.Column) and n.table not in ("", SOURCE) for n in nodes):
        return "it aggregates a joined table's column; a measure aggregates its own model"
    return f"its expression is not {_PLAIN_TEXT}"


def _join_keys(join: dict[str, Any], name: str) -> tuple[str, str] | None:
    """(source column, joined column) of a one-column equality join."""
    using = join.get("using")
    if using is not None:
        if isinstance(using, str):
            using = [using]
        if isinstance(using, list) and len(using) == 1 and isinstance(using[0], str):
            return using[0], using[0]
        return None
    try:
        tree = sqlglot.parse_one(str(join.get("on") or ""), read=DIALECT)
    except sqlglot.errors.SqlglotError:
        return None
    if not isinstance(tree, exp.EQ):
        return None
    sides: dict[str, str] = {}
    for side in (tree.this, tree.expression):
        if not isinstance(side, exp.Column) or side.args.get("db"):
            return None
        sides[side.table] = side.name
    if set(sides) != {SOURCE, name}:
        return None
    return sides[SOURCE], sides[name]


def _target_entity(target: dict[str, Any], name: str, column: str) -> str:
    """The entity of the joined model on ``column``: its primary key when it is that column,
    a new primary key when it has none, a unique key otherwise."""
    entities = target.setdefault("entities", [])
    primary = next((e for e in entities if e["type"] == "primary"), None)
    if primary is not None and primary.get("expr", primary["name"]) == column:
        return primary["name"]
    if primary is None and not any(e["name"] == name for e in entities):
        item = {"name": name, "type": "primary"}
        if column != name:
            item["expr"] = column
        entities.append(item)
        return name
    entity = f"{name}_{column}"
    if not any(e["name"] == entity for e in entities):
        entities.append({"name": entity, "type": "unique", "expr": column})
    return entity
