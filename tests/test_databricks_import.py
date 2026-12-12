"""Import of Databricks metric views (DEC-75, DEC-86, DEC-117): the e-commerce export read
back, answering the reference queries it can carry with the hand-written SQL's numbers, its
ratio and derived metrics (``MEASURE()`` arithmetic in 1.1) among them; aggregates
over expressions and measures over measures checked against hand-written SQL; and each shape
the import skips named in a warning."""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pytest
import yaml
from typer.testing import CliRunner

from cosmos_semantic import demo_data
from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.interchange import dump_project, import_model
from cosmos_semantic.interchange.databricks import export_databricks
from cosmos_semantic.loader import load_project
from cosmos_semantic.planner import Planner, QueryRequest
from cosmos_semantic.reference import load_cases, run_case
from cosmos_semantic.spec import Project

from .conftest import CASES, EXAMPLE
from .test_interchange import SOURCES, _uses_rule

LOSS_FLAGS = {"allow_policy_loss": True, "allow_metric_loss": True}
REFERENCE = load_cases(CASES) + load_cases(CASES.with_name("queries_advanced.yml"))
# Measures the 0.1 export writes inline, as arithmetic of aggregates: ratio and derived
# metrics. The 1.1 export writes them with `MEASURE()` (DEC-117), and they come back.
NOT_PLAIN = (
    "average_order_value",
    "net_revenue",
    "discount_rate",
    "orders_per_buyer",
)
TIME_DIMENSIONS = ("ordered_at", "created_at", "last_order_at", "paid_at")
# The reference queries the re-imported model answers as it comes in, and those it also answers
# once its time dimensions are typed, as the import's warning asks.
# `item_revenue` (R02, A14, A16) and `completed_revenue` (R14, A21) come back with DEC-86.
UNTYPED_CASES = (
    "R02",
    "R05",
    "R08",
    "A01",
    "A02",
    "A13",
    "A14",
    "A16",
    "A17",
    "A19",
    "A25",
    "A26",
    "A28",
)
TYPED_CASES = (*UNTYPED_CASES, "R03", "R06", "R07", "R14", "A06", "A07", "A21", "A86")
# The cases that also need a ratio or derived metric, answered after a 1.1 round trip.
COMPOSED_UNTYPED = ("R11",)
COMPOSED_TYPED = (*COMPOSED_UNTYPED, "R12", "A05", "A85", "A87")
# The ratio and derived metrics of the example, as a 1.1 round trip brings them back:
# `orders_per_buyer`, derived as `{order_count} / {buyers}`, is a division of two measures,
# so it comes back as the ratio of the same numbers.
COMPOSED = [
    {
        "name": "average_order_value",
        "description": "Average order value",
        "type": "ratio",
        "numerator": "revenue",
        "denominator": "order_count",
    },
    {
        "name": "net_revenue",
        "description": "Gross revenue minus discounts",
        "type": "derived",
        "expr": "{revenue} - {discounts}",
    },
    {
        "name": "discount_rate",
        "description": "Discounts over gross revenue",
        "type": "ratio",
        "numerator": "discounts",
        "denominator": "revenue",
    },
    {
        "name": "orders_per_buyer",
        "description": "Orders per buyer (division between integer counts)",
        "type": "ratio",
        "numerator": "order_count",
        "denominator": "buyers",
    },
]


@pytest.fixture(scope="module")
def project():
    return load_project(EXAMPLE)


def _round_trip(project: Project, tmp_path: Path, version: str = "1.1"):
    exported = export_databricks(project, yaml_version=version, **LOSS_FLAGS)
    path = tmp_path / "metric_views.yml"
    path.write_text(exported.text, encoding="utf-8")
    return import_model("databricks", path)


def _write(tmp_path: Path, *views: dict) -> Path:
    path = tmp_path / "views.yml"
    path.write_text(yaml.safe_dump_all(views, sort_keys=False), encoding="utf-8")
    return path


def _typed(project: Project) -> Project:
    data = project.model_dump(mode="json")
    for model in data["semantic_models"]:
        for dim in model["dimensions"]:
            if dim["name"] in TIME_DIMENSIONS:
                dim["type"] = "time"
    return Project.model_validate(data)


def _cases(back: Project, original: Project) -> list:
    """Reference queries without a glossary question, a user, an expected error or a business
    rule (metric views have none) whose metrics the re-imported model has."""
    names = {m.name for m in back.metrics} | {
        x.name for m in back.semantic_models for x in m.measures
    }
    rules = {r.name for r in original.business_rules}
    return [
        c
        for c in REFERENCE
        if c.question is None
        and not c.user
        and not c.expect_error
        and not _uses_rule(c, rules)
        and set(c.request.metrics) <= names
    ]


VERSIONS = pytest.mark.parametrize("version", ["1.1", "0.1"])
# The glossary labels the 1.1 export writes as synonyms of members the import reads.
SYNONYMS = [
    "views.customers.dimensions.region: `synonyms` (Customer region, Região do cliente, região) "
    "are not imported; in Cosmos they are the `alt_labels` of a glossary concept that maps to "
    "the member",
    "views.orders.dimensions.customers_region: `synonyms` (Customer region, Região do cliente, "
    "região, region) are not imported; in Cosmos they are the `alt_labels` of a glossary "
    "concept that maps to the member",
    "views.orders.measures.revenue: `synonyms` (Gross revenue, Receita bruta, faturamento "
    "bruto, vendas, sales) are not imported; in Cosmos they are the `alt_labels` of a glossary "
    "concept that maps to the member",
    "views.orders.measures.average_order_value: `synonyms` (Average order value, Ticket médio, "
    "valor médio do pedido, aov) are not imported; in Cosmos they are the `alt_labels` of a "
    "glossary concept that maps to the member",
    "views.orders.measures.net_revenue: `synonyms` (Net revenue, Receita líquida, faturamento "
    "líquido, net sales) are not imported; in Cosmos they are the `alt_labels` of a glossary "
    "concept that maps to the member",
]


@VERSIONS
def test_round_trip_structure(project, tmp_path, version):
    back = _round_trip(project, tmp_path, version)
    models = {m.name: m for m in back.project.semantic_models}
    original = {m.name: m for m in project.semantic_models}
    # Every model with measures comes back from its view, and `sellers` from the joins.
    assert set(models) == set(original)
    assert all(models[n].table == original[n].table for n in models)
    # The joins come back as entities: a foreign key on the view's model, a primary key on
    # the joined one.
    orders = models["orders"]
    assert [e.model_dump(exclude_none=True) for e in orders.entities] == [
        {"name": "customers", "type": "foreign", "expr": "customer_id"},
        {"name": "orders", "type": "primary", "expr": "order_id"},
    ]
    assert {e.name for e in models["order_items"].entities} == {"orders", "products", "sellers"}
    # Dimensions keep their names and expressions; a joined model's `customers_segment` is
    # `customers.segment` again.
    for name, model in original.items():
        assert [(d.name, d.expr) for d in models[name].dimensions] == [
            (d.name, d.expr) for d in model.dimensions
        ]
    # Metric views declare no types: a comparison comes back boolean, the rest categorical.
    for name, model in original.items():
        assert [d.type for d in models[name].dimensions] == [
            "boolean" if d.type == "boolean" else "categorical" for d in model.dimensions
        ]
    # Every measure comes back with its aggregation and expression (AVG without the CAST the
    # export adds), `item_revenue` (`quantity * unit_price`) too (DEC-86); the filtered metric
    # `completed_revenue` comes back as a measure over the CASE the export writes.
    back_measures = {x.name: x for m in models.values() for x in m.measures}
    measures = {x.name: x for m in original.values() for x in m.measures}
    assert set(back_measures) == {*measures, "completed_revenue"}
    for name, measure in measures.items():
        assert (back_measures[name].agg, back_measures[name].expr) == (measure.agg, measure.expr)
    assert (back_measures["completed_revenue"].agg, back_measures["completed_revenue"].expr) == (
        "sum",
        "CASE WHEN status = 'completed' THEN amount END",
    )
    # Version 1.1 writes ratio and derived metrics with `MEASURE()`, and they come back
    # (DEC-117); version 0.1 writes them inline, which the import skips.
    assert [
        m.model_dump(exclude_none=True, exclude_defaults=True) for m in back.project.metrics
    ] == (COMPOSED if version == "1.1" else [])
    assert back.warnings == [
        *(SYNONYMS if version == "1.1" else []),
        *(
            f"views.orders.measures.{name}: its expression is not one SUM, COUNT, "
            "COUNT(DISTINCT ...), AVG, MIN or MAX of the source's columns, nor arithmetic of "
            "MEASURE() references; skipped"
            for name in (NOT_PLAIN if version == "0.1" else ())
        ),
        "dimensions: metric views do not declare types, so the 17 dimensions are imported as "
        "categorical (boolean for a comparison); set `type: time` (or number, boolean) where it "
        "applies, so time "
        "dimensions can be queried by grain (`__month`)",
    ]
    # The written model is valid on its own.
    compile_project(Project.model_validate(yaml.safe_load(dump_project(back.project))))


def test_round_trip_metadata(project, tmp_path):
    """Version 1.1 carries descriptions and labels: read back, the model, its dimensions
    (a joined model's too) and its measures have them again, and a metric's label comes back
    on a simple metric of the same name over a `<name>__base` measure (the numbers are
    checked by `test_round_trip_same_numbers`); version 0.1 has none of them."""
    data = project.model_dump(mode="json", exclude_none=True)
    orders = next(m for m in data["semantic_models"] if m["name"] == "orders")
    labelled = next(x for x in orders["measures"] if x["name"] == "buyers")
    data["metrics"].append(
        {
            "name": "buyer_count",
            "type": "simple",
            "measure": "buyers",
            "label": "Buyers",
            "description": "Distinct customers who bought",
        }
    )
    source = Project.model_validate(data)
    back = _round_trip(source, tmp_path).project
    models = {m.name: m for m in back.semantic_models}
    for model in source.semantic_models:
        if model.name in models:
            assert models[model.name].description == (
                model.description if model.name != "sellers" else None
            )
        for dim in model.dimensions:
            got = next(d for d in models[model.name].dimensions if d.name == dim.name)
            assert got.description == dim.description, (model.name, dim.name)
    measures = {x.name: x for m in back.semantic_models for x in m.measures}
    assert measures["order_count"].description == "Number of orders"
    assert measures["buyers"].description == labelled["description"]
    [metric] = [m for m in back.metrics if m.name == "buyer_count"]
    assert metric.model_dump(exclude_none=True, exclude_defaults=True) == {
        "name": "buyer_count",
        "type": "simple",
        "measure": "buyer_count__base",
        "label": "Buyers",
        "description": "Distinct customers who bought",
    }
    assert measures["buyer_count__base"].model_dump(exclude_none=True) == {
        "name": "buyer_count__base",
        "agg": "count_distinct",
        "expr": "customer_id",
    }
    compile_project(back)
    old = _round_trip(source, tmp_path, "0.1").project
    assert all(m.description is None for m in old.semantic_models)
    assert all(d.description is None for m in old.semantic_models for d in m.dimensions)
    assert all(x.description is None for m in old.semantic_models for x in m.measures)
    assert old.metrics == []


@VERSIONS
@pytest.mark.parametrize("source", SOURCES)
def test_round_trip_same_numbers(project, tmp_path, source, request, version):
    """Exported to metric views and imported back, the model answers the reference queries
    it can carry with the hand-written SQL's numbers; with its time dimensions typed, also
    those by month, quarter, week and hour."""
    connector = request.getfixturevalue(source)
    back = _round_trip(project, tmp_path, version).project
    composed = version == "1.1"  # ratio and derived metrics come back (DEC-117)
    untyped_cases = (*UNTYPED_CASES, *(COMPOSED_UNTYPED if composed else ()))
    typed_cases = (*TYPED_CASES, *(COMPOSED_TYPED if composed else ()))
    graph = compile_project(back)
    cases = _cases(back, project)
    answered = [c for c in cases if run_case(c, graph, connector).status == "pass"]
    assert tuple(c.id for c in answered) == tuple(c.id for c in REFERENCE if c.id in untyped_cases)
    typed = compile_project(_typed(back))
    by_id = {c.id: c for c in cases}
    assert set(typed_cases) <= set(by_id)
    for case_id in typed_cases:
        result = run_case(by_id[case_id], typed, connector)
        assert result.status == "pass", f"{case_id}: {result.detail}"
    # The other cases need a metric the import skipped.
    assert len(cases) == len(set(typed_cases))


# Ratio and derived metrics over measures and over each other, for the 1.1 round trip
# (DEC-117), with what each comes back as. The numbers run on every database, so no name here
# is a reserved word; quoting one in `MEASURE()` is checked in test_databricks_export.py.
COMPOSED_METRICS = [
    ({"name": "gross", "type": "simple", "measure": "revenue"}, None),
    (
        {"name": "margin", "type": "derived", "expr": "{gross} - {discounts}"},
        {"type": "derived", "expr": "{gross} - {discounts}"},
    ),
    (
        {"name": "margin_share", "type": "derived", "expr": "{margin} / ({gross} + 1)"},
        {"type": "derived", "expr": "{margin} / ({gross} + 1)"},
    ),
    (
        {"name": "growth", "type": "derived", "expr": "({revenue} - {discounts}) / {revenue}"},
        {"type": "derived", "expr": "({revenue} - {discounts}) / {revenue}"},
    ),
    (
        {"name": "pct", "type": "derived", "expr": "100.0 * {discounts} / {revenue}"},
        {"type": "derived", "expr": "100.0 * {discounts} / {revenue}"},
    ),
    (
        {"name": "half_aov", "type": "derived", "expr": "{aov} / 2"},
        {"type": "derived", "expr": "{aov} / 2"},
    ),
    (
        {"name": "aov", "type": "ratio", "numerator": "revenue", "denominator": "order_count"},
        {"type": "ratio", "numerator": "revenue", "denominator": "order_count"},
    ),
    (
        {"name": "discount_share", "type": "ratio", "numerator": "discounts",
         "denominator": "margin"},
        {"type": "ratio", "numerator": "discounts", "denominator": "margin"},
    ),
    # A ratio with a filter is written inline (the filter goes inside both aggregations),
    # which the import skips.
    (
        {"name": "discounted_aov", "type": "ratio", "numerator": "revenue",
         "denominator": "order_count", "filter": "{has_discount}"},
        None,
    ),
]  # fmt: skip


def _composed_project(project: Project) -> Project:
    data = project.model_dump(mode="json", exclude_none=True)
    data["metrics"] = [metric for metric, _ in COMPOSED_METRICS]
    for model in data["semantic_models"]:
        model["row_filters"] = []
    data["glossary"] = data["processes"] = data["business_rules"] = []
    return Project.model_validate(data)


@pytest.mark.parametrize("source", SOURCES)
def test_round_trip_ratio_and_derived(project, tmp_path, source, request):
    """Exported in 1.1 with `MEASURE()` and imported back, ratio and derived metrics have the
    same definitions (DEC-117), in total and by status the same numbers as the original model,
    and a ratio with a filter, written inline, is skipped with a warning."""
    connector = request.getfixturevalue(source)
    original = _composed_project(project)
    result = _round_trip(original, tmp_path)
    back = {m.name: m for m in result.project.metrics}
    for metric, expected in COMPOSED_METRICS:
        if expected is None:
            assert metric["name"] not in back
            continue
        got = back[metric["name"]].model_dump(exclude_none=True, exclude_defaults=True)
        assert got == {"name": metric["name"], **expected}
    # A simple metric without a label comes back as a measure.
    measures = {x.name: x for m in result.project.semantic_models for x in m.measures}
    assert (measures["gross"].agg, measures["gross"].expr) == ("sum", "amount")
    assert any(
        w.startswith("views.orders.measures.discounted_aov: its expression is not")
        for w in result.warnings
    )
    graphs = compile_project(original), compile_project(result.project)
    for metric, expected in COMPOSED_METRICS:
        if expected is None:
            continue
        for dims in ([], ["orders.status"]):
            request_ = QueryRequest(metrics=[metric["name"]], dimensions=dims)
            rows = []
            for graph in graphs:
                sql = (
                    Planner(graph, connector.dialect, connector.config.schema_map)
                    .plan(request_)
                    .sql
                )
                rows.append(sorted(tuple(r.values()) for r in connector.execute(sql).to_pylist()))
            assert len(rows[0]) == len(rows[1])
            for a, b in zip(*rows, strict=True):
                assert a[:-1] == b[:-1], (metric["name"], dims)
                assert a[-1] == pytest.approx(b[-1], rel=1e-9), (metric["name"], dims, a, b)


def test_reads_version_1_1_metadata(tmp_path):
    view = {
        "version": 1.1,
        "comment": "Sales orders",
        "source": "main.sales.orders",
        "joins": [
            {"name": "customer", "source": "main.sales.customers", "using": ["customer_id"]},
        ],
        "dimensions": [
            {"name": "status", "expr": "status", "comment": "Order status"},
            {"name": "order_month", "expr": "DATE_TRUNC('MONTH', source.ordered_at)"},
            {"name": "customer_segment", "expr": "customer.segment", "display_name": "Segment"},
        ],
        "measures": [
            {
                "name": "revenue",
                "expr": "SUM(amount)",
                "comment": "Gross order value",
                "display_name": "Revenue",
            },
            {"name": "orders", "expr": "COUNT(1)", "comment": "Number of orders"},
            {"name": "aov", "expr": "AVG(amount)"},
            {"name": "aov_double", "expr": "AVG(amount::double)"},
            # A dimension of the same name that is the same column is no ambiguity.
            {"name": "statuses", "expr": "COUNT(DISTINCT status)"},
        ],
    }
    result = import_model("databricks", _write(tmp_path, view))
    models = {m.name: m for m in result.project.semantic_models}
    # The joined table has no view of its own: its model is named after the join.
    orders, customers = models["orders"], models["customer"]
    assert orders.description == "Sales orders"
    assert orders.table == "main.sales.orders"
    assert [e.model_dump(exclude_none=True) for e in orders.entities] == [
        {"name": "customer", "type": "foreign", "expr": "customer_id"}
    ]
    assert [e.model_dump(exclude_none=True) for e in customers.entities] == [
        {"name": "customer", "type": "primary", "expr": "customer_id"}
    ]
    dims = {d.name: d for d in orders.dimensions}
    assert dims["status"].description == "Order status"
    assert dims["order_month"].expr == "DATE_TRUNC('MONTH', ordered_at)"
    assert [d.name for d in customers.dimensions] == ["segment"]
    measures = {m.name: m for m in orders.measures}
    # A display name is a label, which belongs to a metric over a `<name>__base` measure.
    assert measures["revenue__base"].model_dump(exclude_none=True) == {
        "name": "revenue__base",
        "agg": "sum",
        "expr": "amount",
    }
    assert measures["orders"].model_dump(exclude_none=True) == {
        "name": "orders",
        "agg": "count",
        "description": "Number of orders",
    }
    assert measures["aov"].agg == "avg"
    assert (measures["aov_double"].agg, measures["aov_double"].expr) == ("avg", "amount")
    assert (measures["statuses"].agg, measures["statuses"].expr) == ("count_distinct", "status")
    [metric] = result.project.metrics
    assert metric.model_dump(exclude_none=True, exclude_defaults=True) == {
        "name": "revenue",
        "type": "simple",
        "measure": "revenue__base",
        "label": "Revenue",
        "description": "Gross order value",
    }
    assert result.warnings == [
        "views.orders.dimensions.customer_segment: `display_name` (Segment) is not imported; "
        "Cosmos dimensions have no label",
        "dimensions: metric views do not declare types, so the 3 dimensions are imported as "
        "categorical (boolean for a comparison); set `type: time` (or number, boolean) where it "
        "applies, so time "
        "dimensions can be queried by grain (`__month`)",
    ]
    compile_project(result.project)


def test_skips_what_it_cannot_carry(tmp_path):
    views = (
        {
            "version": 0.1,
            "source": "sales.orders",
            "materialization": {"schedule": "every 1 hour"},
            "joins": [
                {
                    "name": "customers",
                    "source": "sales.customers",
                    "on": "source.customer_id = customers.customer_id",
                    "joins": [
                        {
                            "name": "nation",
                            "source": "sales.nations",
                            "on": "customers.nation_id = nation.nation_id",
                        }
                    ],
                },
                {
                    "name": "sellers",
                    "source": "sales.sellers",
                    "on": "source.seller_id = sellers.seller_id AND sellers.active",
                },
            ],
            "dimensions": [
                {"name": "status", "expr": "status", "synonyms": ["state"]},
                {"name": "customers_nation", "expr": "customers.nation.name"},
                {"name": "seller_region", "expr": "sellers.region"},
                {"name": "mixed", "expr": "source.region || customers.region"},
                {"name": "Bad Name", "expr": "region"},
                {"name": "discount", "expr": "discount > 0"},
            ],
            "measures": [
                {"name": "revenue", "expr": "SUM(source.amount)"},
                {"name": "completed", "expr": "SUM(amount) FILTER (WHERE status = 'done')"},
                {"name": "running", "expr": "SUM(amount)", "window": [{"order": "day"}]},
                # `completed` is skipped, so a measure over it is too (DEC-86).
                {"name": "share", "expr": "MEASURE(revenue) / MEASURE(completed)"},
                {"name": "doubled", "expr": "revenue * 2"},
                {"name": "rounded", "expr": "ROUND(MEASURE(revenue), 2)"},
                {"name": "on_column", "expr": "MEASURE(revenue) / SUM(amount)"},
                {"name": "self_ref", "expr": "MEASURE(self_ref) + 1"},
                {"name": "ranked", "expr": "SUM(amount) OVER (PARTITION BY status)"},
                {"name": "customer_total", "expr": "SUM(customers.credit)"},
                {"name": "net", "expr": "SUM(amount - discount)"},
                # Division, casts, other functions and a bare predicate are not translated.
                {"name": "per_unit", "expr": "SUM(amount / quantity)"},
                {"name": "as_int", "expr": "SUM(CAST(amount AS INT))"},
                {"name": "upper_count", "expr": "COUNT(DISTINCT UPPER(region))"},
                {"name": "flagged", "expr": "SUM(amount > 0)"},
                {"name": "constant", "expr": "SUM(2)"},
                {"name": "pairs", "expr": "COUNT(DISTINCT customer_id, seller_id)"},
                {"name": "star_count", "expr": "COUNT(source.*)"},
                {"name": "star_max", "expr": "MAX(source.*)"},
                {"name": "star_sum", "expr": "SUM(source.*)"},
                {"name": "avg_float", "expr": "AVG(CAST(amount AS FLOAT))"},
                # `discount` may mean the view's dimension (`discount > 0`), not the column.
                {"name": "discounts", "expr": "SUM(discount)"},
            ],
        },
        {
            "version": 1.1,
            "source": "sales.payments",
            "filter": "status = 'paid'",
            "dimensions": [{"name": "method", "expr": "method"}],
            "measures": [{"name": "paid", "expr": "SUM(value)"}],
        },
        {"version": 1.1, "source": "SELECT * FROM sales.refunds", "measures": []},
        {"version": 2.0, "source": "sales.returns"},
    )
    result = import_model("databricks", _write(tmp_path, *views))
    models = {m.name: m for m in result.project.semantic_models}
    assert set(models) == {"orders", "customers", "payments"}
    assert [m.name for m in models["orders"].measures] == ["revenue"]
    assert [d.name for d in models["orders"].dimensions] == ["status", "discount"]
    assert models["payments"].measures == []
    assert [d.name for d in models["payments"].dimensions] == ["method"]
    assert result.project.metrics == []
    unsafe = (
        "is not imported in an aggregate (only the source's columns, numbers, strings, + - *, "
        "CASE, IF, COALESCE, ABS, and comparisons as conditions); skipped"
    )
    combined = (
        "in a measure over other measures is not imported (only `MEASURE(<name>)`, numbers, "
        "parentheses and + - * /); skipped"
    )
    assert result.warnings == [
        "views.yml#3: `source` is not a table name (a SQL query is not imported); view skipped",
        "views.yml#4: metric view version `2.0` is not read (only 0.1 and 1.1); view skipped",
        "views.orders: `materialization` is not imported (views.yml#1)",
        "views.orders.joins.customers: nested joins (nation) are not imported, nor the "
        "dimensions that use them",
        "views.orders.joins.sellers: only `on: source.<column> = sellers.<column>` or `using` "
        "with one column is imported; join skipped",
        "views.orders.dimensions.status: `synonyms` (state) are not imported; in Cosmos they "
        "are the `alt_labels` of a glossary concept that maps to the member",
        "views.orders.dimensions.customers_nation: `customers.nation.name` goes through a "
        "nested join; skipped",
        "views.orders.dimensions.seller_region: the join `sellers` was not imported; skipped",
        "views.orders.dimensions.mixed: it uses columns of more than one table; skipped",
        "views.orders.dimensions.Bad Name: not a Cosmos name (lower case letters, digits and "
        "`_`); skipped",
        "views.orders.measures.completed: a `FILTER` clause has no Cosmos measure (write it as "
        "a metric filter); skipped",
        "views.orders.measures.running: a window measure (`window`) has no Cosmos measure; skipped",
        "views.orders.measures.doubled: it refers to other measures by name; only "
        "`MEASURE(<name>)` is imported; skipped",
        "views.orders.measures.ranked: a window function has no Cosmos measure; skipped",
        "views.orders.measures.customer_total: it aggregates a joined table's column; a measure "
        "aggregates its own model; skipped",
        "views.orders.measures.net: it uses `discount`, which is also the name of a dimension "
        "of the view with another expression, so it may mean that dimension rather than the "
        "column; skipped",
        f"views.orders.measures.per_unit: `amount / quantity` {unsafe}",
        f"views.orders.measures.as_int: `CAST(amount AS INT)` {unsafe}",
        f"views.orders.measures.upper_count: `UPPER(region)` {unsafe}",
        f"views.orders.measures.flagged: `amount > 0` {unsafe}",
        "views.orders.measures.constant: it aggregates no column of the source; skipped",
        "views.orders.measures.pairs: `COUNT(DISTINCT ...)` of more than one expression has no "
        "Cosmos measure; skipped",
        f"views.orders.measures.star_count: `source.*` {unsafe}",
        f"views.orders.measures.star_max: `source.*` {unsafe}",
        f"views.orders.measures.star_sum: `source.*` {unsafe}",
        "views.orders.measures.avg_float: AVG over a cast to FLOAT, not DOUBLE, would not "
        "average as the planner does; skipped",
        "views.orders.measures.discounts: it aggregates `discount`, which is also the name of a "
        "dimension of the view with another expression, so it may mean that dimension rather "
        "than the column; skipped",
        # The measures over other measures come after the aggregates they refer to.
        "views.orders.measures.share: it refers to the measure `completed`, which was not "
        "imported; skipped",
        f"views.orders.measures.rounded: `ROUND(MEASURE(revenue), 2)` {combined}",
        f"views.orders.measures.on_column: `SUM(amount)` {combined}",
        "views.orders.measures.self_ref: it refers to the measure `self_ref`, which was not "
        "imported; skipped",
        "views.payments: the view's `filter` (status = 'paid') has no model equivalent; its "
        "measures (paid) are skipped, since without it they would aggregate other rows",
        "dimensions: metric views do not declare types, so the 3 dimensions are imported as "
        "categorical (boolean for a comparison); set `type: time` (or number, boolean) where it "
        "applies, so time "
        "dimensions can be queried by grain (`__month`)",
    ]
    compile_project(result.project)


def test_cli_import_databricks(project, tmp_path):
    exported = export_databricks(project, **LOSS_FLAGS)
    source = tmp_path / "views" / "metric_views.yml"
    source.parent.mkdir()
    source.write_text(exported.text, encoding="utf-8")
    out = tmp_path / "semantic" / "databricks.yml"
    result = CliRunner().invoke(app, ["import", "databricks", str(source.parent), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert "warning: views.orders.measures.net_revenue: its expression" not in result.output
    assert "imported into" in result.output and "6 models, 4 metrics" in result.output
    back = Project.model_validate(yaml.safe_load(out.read_text(encoding="utf-8")))
    assert {m.name for m in back.semantic_models} == {m.name for m in project.semantic_models}


# -- DEC-86: aggregates over expressions, and measures over measures -------------------------

EXPR_TABLE = "public.dbx_expr_items"
# (category, status, quantity, unit_price, discount), with NULLs in every numeric column and a
# category (`c`) whose item revenue is 0, so a ratio over it divides by zero.
EXPR_ROWS = [
    ("a", "completed", 2, 10.0, 1.0),
    ("a", "pending", None, 5.0, 2.0),
    ("a", "completed", 3, None, None),
    ("a", "shipped", 1, 4.0, None),
    ("b", "completed", 1, 2.5, None),
    ("b", "pending", 4, 1.5, 0.5),
    ("c", "pending", 0, 7.0, None),
    ("c", "completed", None, None, None),
]
EXPR_VIEW = {
    "version": 1.1,
    "source": EXPR_TABLE,
    "dimensions": [{"name": "category", "expr": "category"}],
    "measures": [
        # A measure over measures may come before the ones it refers to, and refer to another
        # measure over measures.
        {"name": "share_pct", "expr": "MEASURE(completed_share) * 100"},
        {
            "name": "completed_share",
            "expr": "MEASURE(completed_revenue) / MEASURE(item_revenue)",
            "display_name": "Completed share",
            "comment": "Completed revenue over item revenue",
        },
        {"name": "item_revenue", "expr": "SUM(source.quantity * source.unit_price)"},
        {"name": "net_revenue", "expr": "SUM(quantity * unit_price - COALESCE(discount, 0))"},
        {
            "name": "completed_revenue",
            "expr": "SUM(CASE WHEN status = 'completed' THEN quantity * unit_price END)",
        },
        {"name": "pending_quantity", "expr": "SUM(IF(status = 'pending', quantity, 0))"},
        {"name": "big_lines", "expr": "COUNT(CASE WHEN quantity >= 3 THEN 1 END)"},
        {"name": "avg_line", "expr": "AVG(CAST(quantity * unit_price AS DOUBLE))"},
        {"name": "max_gap", "expr": "MAX(ABS(quantity - 3))"},
        {
            "name": "done_categories",
            "expr": "COUNT(DISTINCT CASE WHEN status IN ('completed', 'shipped') "
            "AND NOT (unit_price IS NULL) THEN category END)",
        },
        {"name": "lines", "expr": "COUNT(*)"},
        {
            "name": "discount_per_line",
            "expr": "(MEASURE(item_revenue) - MEASURE(net_revenue)) * 100 / MEASURE(lines)",
        },
    ],
}
# The hand-written SQL of each measure, as the metric view computes it.
EXPR_SQL = {
    "item_revenue": "SUM(quantity * unit_price)",
    "net_revenue": "SUM(quantity * unit_price - COALESCE(discount, 0))",
    "completed_revenue": "SUM(CASE WHEN status = 'completed' THEN quantity * unit_price END)",
    "pending_quantity": "SUM(CASE WHEN status = 'pending' THEN quantity ELSE 0 END)",
    "big_lines": "COUNT(CASE WHEN quantity >= 3 THEN 1 END)",
    "avg_line": "AVG(quantity * unit_price)",
    "max_gap": "MAX(ABS(quantity - 3))",
    "done_categories": "COUNT(DISTINCT CASE WHEN status IN ('completed', 'shipped') "
    "AND unit_price IS NOT NULL THEN category END)",
    "lines": "COUNT(*)",
    "completed_share": "SUM(CASE WHEN status = 'completed' THEN quantity * unit_price END) "
    "/ NULLIF(SUM(quantity * unit_price), 0)",
    "share_pct": "SUM(CASE WHEN status = 'completed' THEN quantity * unit_price END) "
    "/ NULLIF(SUM(quantity * unit_price), 0) * 100",
    "discount_per_line": "(SUM(quantity * unit_price) - SUM(quantity * unit_price - "
    "COALESCE(discount, 0))) * 100 / NULLIF(COUNT(*), 0)",
}


def test_imports_expressions_and_measures_over_measures(tmp_path):
    result = import_model("databricks", _write(tmp_path, EXPR_VIEW))
    [model] = result.project.semantic_models
    assert [m.model_dump(exclude_none=True) for m in model.measures] == [
        {"name": "item_revenue", "agg": "sum", "expr": "quantity * unit_price"},
        {
            "name": "net_revenue",
            "agg": "sum",
            "expr": "quantity * unit_price - COALESCE(discount, 0)",
        },
        {
            "name": "completed_revenue",
            "agg": "sum",
            "expr": "CASE WHEN status = 'completed' THEN quantity * unit_price END",
        },
        {
            "name": "pending_quantity",
            "agg": "sum",
            "expr": "CASE WHEN status = 'pending' THEN quantity ELSE 0 END",
        },
        {"name": "big_lines", "agg": "count", "expr": "CASE WHEN quantity >= 3 THEN 1 END"},
        {"name": "avg_line", "agg": "avg", "expr": "quantity * unit_price"},
        {"name": "max_gap", "agg": "max", "expr": "ABS(quantity - 3)"},
        {
            "name": "done_categories",
            "agg": "count_distinct",
            "expr": "CASE WHEN status IN ('completed', 'shipped') AND NOT (unit_price IS NULL) "
            "THEN category END",
        },
        {"name": "lines", "agg": "count"},
    ]
    metrics = [
        m.model_dump(exclude_none=True, exclude_defaults=True) for m in result.project.metrics
    ]
    assert metrics == [
        {
            "name": "completed_share",
            "type": "ratio",
            "numerator": "completed_revenue",
            "denominator": "item_revenue",
            "label": "Completed share",
            "description": "Completed revenue over item revenue",
        },
        {
            "name": "discount_per_line",
            "type": "derived",
            "expr": "({item_revenue} - {net_revenue}) * 100 / {lines}",
        },
        {"name": "share_pct", "type": "derived", "expr": "{completed_share} * 100"},
    ]
    assert result.warnings == [
        "dimensions: metric views do not declare types, so the 1 dimensions are imported as "
        "categorical (boolean for a comparison); set `type: time` (or number, boolean) where it "
        "applies, so time dimensions can be queried by grain (`__month`)",
    ]
    compile_project(result.project)


def _number(value):
    return None if value is None else round(float(value), 6)


@pytest.mark.parametrize("source", SOURCES)
def test_imported_expressions_match_hand_written_sql(source, request, tmp_path):
    """The measures over expressions and the ratio and derived metrics the import makes
    return the numbers of hand-written SQL, in total and by category, on data with NULLs and
    a zero denominator."""
    connector = request.getfixturevalue(source)
    data = pa.table(
        list(zip(*EXPR_ROWS, strict=True)),
        schema=pa.schema(
            [
                ("category", pa.string()),
                ("status", pa.string()),
                ("quantity", pa.int64()),
                ("unit_price", pa.float64()),
                ("discount", pa.float64()),
            ]
        ),
    )
    demo_data.load(connector, {"dbx_expr_items": data})
    table = f"{connector.config.schema_map.get('public', 'public')}.dbx_expr_items"
    try:
        project = import_model("databricks", _write(tmp_path, EXPR_VIEW)).project
        graph = compile_project(project)
        planner = Planner(graph, connector.dialect, connector.config.schema_map)
        metrics = list(EXPR_SQL)

        def cosmos(dimensions: list[str]) -> dict:
            sql = planner.plan(QueryRequest(metrics=metrics, dimensions=dimensions)).sql
            out = {}
            for raw in connector.execute(sql).to_pylist():
                row = {k.lower(): v for k, v in raw.items()}
                key = row["dbx_expr_items__category"] if dimensions else None
                out[key] = {m: _number(row[m]) for m in metrics}
            return out

        def hand(grouped: bool) -> dict:
            # Prefixed aliases: `lines` is a reserved word on MySQL and MariaDB.
            columns = ", ".join(f"{sql} AS h_{name}" for name, sql in EXPR_SQL.items())
            sql = (
                f"SELECT category, {columns} FROM {table} GROUP BY category"
                if grouped
                else f"SELECT {columns} FROM {table}"
            )
            out = {}
            for raw in connector.execute(sql).to_pylist():
                row = {k.lower(): v for k, v in raw.items()}
                out[row["category"] if grouped else None] = {
                    m: _number(row[f"h_{m}"]) for m in metrics
                }
            return out

        expected = {**hand(False), **hand(True)}
        # A few values worked out by hand, so the hand-written SQL is checked too.
        assert {k: v["item_revenue"] for k, v in expected.items()} == {
            "a": 24.0,
            "b": 8.5,
            "c": 0.0,
            None: 32.5,
        }
        assert {k: v["completed_share"] for k, v in expected.items()} == {
            "a": round(20 / 24, 6),
            "b": round(2.5 / 8.5, 6),
            "c": None,
            None: round(22.5 / 32.5, 6),
        }
        assert {**cosmos([]), **cosmos(["dbx_expr_items.category"])} == expected
    finally:
        connector.run_script(f"DROP TABLE {table}")
