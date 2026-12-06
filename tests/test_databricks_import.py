"""Import of Databricks metric views (DEC-75, first slice): the e-commerce export read back,
answering the reference queries it can carry with the hand-written SQL's numbers, and each
shape the import skips named in a warning."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.interchange import dump_project, import_model
from cosmos_semantic.interchange.databricks import export_databricks
from cosmos_semantic.loader import load_project
from cosmos_semantic.reference import load_cases, run_case
from cosmos_semantic.spec import Project

from .conftest import CASES, EXAMPLE
from .test_interchange import SOURCES, _uses_rule

LOSS_FLAGS = {"allow_policy_loss": True, "allow_metric_loss": True}
REFERENCE = load_cases(CASES) + load_cases(CASES.with_name("queries_advanced.yml"))
# Measures the export writes with an expression that is not a plain aggregate of a column:
# filtered, ratio and derived metrics, and a measure over an expression.
NOT_PLAIN = (
    "completed_revenue",
    "average_order_value",
    "net_revenue",
    "discount_rate",
    "orders_per_buyer",
)
TIME_DIMENSIONS = ("ordered_at", "created_at", "last_order_at", "paid_at")
# The reference queries the re-imported model answers as it comes in, and those it also answers
# once its time dimensions are typed, as the import's warning asks.
UNTYPED_CASES = ("R05", "R08", "A01", "A02", "A13", "A17", "A19", "A25", "A26", "A28")
TYPED_CASES = (*UNTYPED_CASES, "R03", "R06", "R07", "A06", "A07", "A86")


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
    # Every plain measure comes back with its aggregation and column (AVG without the CAST the
    # export adds); `item_revenue` (`quantity * unit_price`) is not a column.
    back_measures = {x.name: x for m in models.values() for x in m.measures}
    plain = {x.name: x for m in original.values() for x in m.measures if x.name != "item_revenue"}
    assert set(back_measures) == set(plain)
    for name, measure in plain.items():
        assert (back_measures[name].agg, back_measures[name].expr) == (measure.agg, measure.expr)
    assert back.project.metrics == []
    assert back.warnings == [
        *(SYNONYMS if version == "1.1" else []),
        *(
            f"views.orders.measures.{name}: its expression is not a plain SUM, COUNT, "
            "COUNT(DISTINCT ...), AVG, MIN or MAX of one source column; skipped"
            for name in NOT_PLAIN
        ),
        "views.order_items.measures.item_revenue: its expression is not a plain SUM, COUNT, "
        "COUNT(DISTINCT ...), AVG, MIN or MAX of one source column; skipped",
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
    [metric] = back.metrics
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
    graph = compile_project(back)
    cases = _cases(back, project)
    answered = [c for c in cases if run_case(c, graph, connector).status == "pass"]
    assert tuple(c.id for c in answered) == tuple(c.id for c in REFERENCE if c.id in UNTYPED_CASES)
    typed = compile_project(_typed(back))
    by_id = {c.id: c for c in cases}
    assert set(TYPED_CASES) <= set(by_id)
    for case_id in TYPED_CASES:
        result = run_case(by_id[case_id], typed, connector)
        assert result.status == "pass", f"{case_id}: {result.detail}"
    # The other cases need a metric the import skipped.
    assert len(cases) == len(TYPED_CASES)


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
                {"name": "share", "expr": "MEASURE(revenue) / 2"},
                {"name": "doubled", "expr": "revenue * 2"},
                {"name": "ranked", "expr": "SUM(amount) OVER (PARTITION BY status)"},
                {"name": "customer_total", "expr": "SUM(customers.credit)"},
                {"name": "net", "expr": "SUM(amount - discount)"},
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
    plain = (
        "its expression is not a plain SUM, COUNT, COUNT(DISTINCT ...), AVG, MIN or MAX of one "
        "source column; skipped"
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
        "views.orders.measures.share: it refers to other measures, which this slice does not "
        "import; skipped",
        "views.orders.measures.doubled: it refers to other measures, which this slice does not "
        "import; skipped",
        "views.orders.measures.ranked: a window function has no Cosmos measure; skipped",
        "views.orders.measures.customer_total: it aggregates a joined table's column; a measure "
        "aggregates its own model; skipped",
        f"views.orders.measures.net: {plain}",
        f"views.orders.measures.pairs: {plain}",
        f"views.orders.measures.star_count: {plain}",
        f"views.orders.measures.star_max: {plain}",
        f"views.orders.measures.star_sum: {plain}",
        "views.orders.measures.avg_float: AVG over a cast to FLOAT, not DOUBLE, would not "
        "average as the planner does; skipped",
        "views.orders.measures.discounts: it aggregates `discount`, which is also the name of a "
        "dimension of the view with another expression, so it may mean that dimension rather "
        "than the column; skipped",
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
    assert "warning: views.order_items.measures.item_revenue: its expression" in result.output
    assert "imported into" in result.output and "6 models, 0 metrics" in result.output
    back = Project.model_validate(yaml.safe_load(out.read_text(encoding="utf-8")))
    assert {m.name for m in back.semantic_models} == {m.name for m in project.semantic_models}
