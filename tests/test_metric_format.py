"""Units and display formats on metrics (DEC-162): the spec parses and validates `format`,
and results, evidence, the catalog, REST and MCP state it. Formatting is metadata only: the
generated SQL and the numbers stay the same."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.console import Console
from cosmos_semantic.engine import Engine
from cosmos_semantic.errors import ModelError
from cosmos_semantic.evidence import EvidenceBuilder
from cosmos_semantic.loader import load_file
from cosmos_semantic.mcp_server import build_mcp
from cosmos_semantic.planner import Planner, Principal, QueryRequest
from cosmos_semantic.service import SemanticService
from cosmos_semantic.spec import CURRENCY_CODES, MetricFormat, Project, SimpleMetric, json_schema

FORMATS = {
    "average_order_value": {"type": "currency", "currency": "BRL", "decimals": 2},
    "discount_rate": {"type": "percent", "decimals": 1},
    "completed_revenue": {"type": "currency", "currency": "USD"},
}


def with_formats(graph, formats: dict[str, dict]):
    data = graph.project.model_dump(mode="json")
    for metric in data["metrics"]:
        if metric["name"] in formats:
            metric["format"] = formats[metric["name"]]
    return compile_project(Project.model_validate(data))


@pytest.fixture(scope="module")
def formatted(graph):
    return with_formats(graph, FORMATS)


def _service(graph, connector, tmp_path, **kwargs) -> SemanticService:
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = connector
    return SemanticService(engine, audit_path=tmp_path / "audit.jsonl", **kwargs)


def metric(**fmt) -> SimpleMetric:
    return SimpleMetric(name="m", type="simple", measure="revenue", format=fmt)


# -- spec ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fmt",
    [
        {"type": "number"},
        {"type": "number", "decimals": 3},
        {"type": "integer"},
        {"type": "integer", "decimals": 0},
        {"type": "percent"},
        {"type": "percent", "decimals": 1},
        {"type": "currency", "currency": "BRL"},
        {"type": "currency", "currency": "USD", "decimals": 2},
        {"type": "currency", "currency": "JPY", "decimals": 0},
    ],
)
def test_valid_formats_parse(fmt):
    parsed = metric(**fmt).format
    assert isinstance(parsed, MetricFormat)
    assert parsed.metadata() == fmt


@pytest.mark.parametrize(
    ("fmt", "message"),
    [
        ({"type": "money"}, "unknown format type 'money'; use one of: number, integer, percent"),
        ({"type": "currency"}, "a `currency` format needs `currency`"),
        ({"type": "currency", "currency": "brl"}, "'brl' is not an ISO 4217 currency code"),
        ({"type": "currency", "currency": "BRR"}, "'BRR' is not an ISO 4217 currency code"),
        ({"type": "currency", "currency": "REAL"}, "is not an ISO 4217 currency code"),
        ({"type": "percent", "currency": "USD"}, "applies only to `type: currency`"),
        ({"type": "integer", "decimals": 2}, "an `integer` format has no decimals"),
        ({"type": "number", "decimals": -1}, "greater than or equal to 0"),
        ({"type": "number", "decimals": 11}, "less than or equal to 10"),
        ({"type": "number", "decimals": "2"}, "valid integer"),
        ({"type": "number", "decimals": True}, "valid integer"),
        ({"type": "number", "unit": "kg"}, "Extra inputs are not permitted"),
        ({"decimals": 2}, "Field required"),
    ],
)
def test_invalid_formats_are_refused(fmt, message):
    with pytest.raises(ValueError, match="format") as info:
        metric(**fmt)
    assert message in str(info.value)


def test_a_bad_format_in_a_model_file_names_the_file_and_the_problem(tmp_path):
    path = tmp_path / "model.yml"
    path.write_text(
        "version: 1\n"
        "metrics:\n"
        "  - name: aov\n"
        "    type: simple\n"
        "    measure: revenue\n"
        "    format: { type: currency, currency: XYZ }\n",
        encoding="utf-8",
    )
    with pytest.raises(ModelError) as info:
        load_file(path)
    assert str(path) in str(info.value)
    assert "'XYZ' is not an ISO 4217 currency code" in str(info.value)


def test_the_currency_list_holds_common_codes_only_as_upper_case():
    assert {"BRL", "USD", "EUR", "JPY", "GBP", "CHF", "MXN", "ARS"} <= CURRENCY_CODES
    assert all(len(c) == 3 and c.isupper() for c in CURRENCY_CODES)


def test_a_metric_without_format_serializes_as_before(graph):
    dumped = graph.project.model_dump(mode="json")
    assert all("format" not in m for m in dumped["metrics"])


def test_a_declared_format_dumps_only_its_fields(formatted):
    dumped = {m["name"]: m for m in formatted.project.model_dump(mode="json")["metrics"]}
    assert dumped["completed_revenue"]["format"] == {"type": "currency", "currency": "USD"}
    assert dumped["discount_rate"]["format"] == {"type": "percent", "decimals": 1}
    # The dump reads back to the same model.
    again = Project.model_validate(formatted.project.model_dump(mode="json"))
    assert again == formatted.project


def test_the_json_schema_documents_format():
    schema = json.dumps(json_schema())
    assert "MetricFormat" in schema and "ISO 4217" in schema


# -- metadata only: same SQL, same numbers ------------------------------------------------


REQUESTS = [
    QueryRequest(metrics=["average_order_value", "discount_rate"], dimensions=["orders.status"]),
    QueryRequest(metrics=["completed_revenue"], dimensions=["orders.ordered_at__month"]),
]


DIALECTS = [
    "duckdb",
    "postgres",
    "tsql",
    "databricks",
    "snowflake",
    "mysql",
    "oracle",
    "bigquery",
    "trino",
]


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("request_", REQUESTS, ids=["ratios", "simple"])
def test_format_does_not_change_the_sql(request_, dialect, graph, formatted):
    before = Planner(graph, dialect).plan(request_, Principal())
    after = Planner(formatted, dialect).plan(request_, Principal())
    assert before.sql == after.sql


@pytest.mark.parametrize("request_", REQUESTS, ids=["ratios", "simple"])
def test_format_does_not_change_the_numbers(request_, graph, formatted, duckdb_connector):
    before = Planner(graph, "duckdb").plan(request_, Principal())
    after = Planner(formatted, "duckdb").plan(request_, Principal())
    rows = [sorted(duckdb_connector.execute(c.sql).to_pylist(), key=repr) for c in (before, after)]
    assert rows[0] and rows[0] == rows[1]


def test_declaring_a_format_changes_the_model_hash(graph, formatted):
    assert EvidenceBuilder(graph).model_hash != EvidenceBuilder(formatted).model_hash


# -- results and evidence ------------------------------------------------------------------


def test_query_results_and_evidence_state_the_format(formatted, duckdb_connector, tmp_path):
    service = _service(formatted, duckdb_connector, tmp_path)
    request = QueryRequest(
        metrics=["average_order_value", "discount_rate", "net_revenue"],
        dimensions=["orders.status"],
    )
    answer = service.query(request, Principal())
    columns = {c["member"]: c for c in answer["columns"]}
    assert columns["average_order_value"]["format"] == FORMATS["average_order_value"]
    assert columns["discount_rate"]["format"] == FORMATS["discount_rate"]
    assert "format" not in columns["net_revenue"]
    assert "format" not in columns["orders.status"]

    metrics = {m["name"]: m for m in answer["evidence"]["metrics"]}
    assert metrics["average_order_value"]["format"] == FORMATS["average_order_value"]
    assert metrics["discount_rate"]["format"] == FORMATS["discount_rate"]
    assert "format" not in metrics["net_revenue"]


def test_without_a_format_results_and_evidence_keep_their_shape(graph, duckdb_connector, tmp_path):
    service = _service(graph, duckdb_connector, tmp_path)
    answer = service.query(
        QueryRequest(metrics=["average_order_value"], dimensions=["orders.status"]), Principal()
    )
    assert all(set(c) == {"name", "kind", "member"} for c in answer["columns"])
    assert all("format" not in m for m in answer["evidence"]["metrics"])


# -- catalog, REST, MCP and console --------------------------------------------------------


def test_catalog_members_and_explain_state_the_format(formatted):
    service = SemanticService(Engine(formatted, ConnectionsFile(data_sources={})))
    members = {m["name"]: m for m in service.catalog.members()["metrics"]}
    assert members["average_order_value"]["format"] == FORMATS["average_order_value"]
    assert "format" not in members["net_revenue"]
    assert "format" not in members["revenue"]  # a measure
    explained = service.catalog.explain("metric:discount_rate")
    assert explained["format"] == FORMATS["discount_rate"]
    assert "format" not in service.catalog.explain("metric:net_revenue")


def test_rest_api_states_the_format(formatted, duckdb_connector, tmp_path):
    service = _service(formatted, duckdb_connector, tmp_path)
    settings = AuthSettings(dev_keys={"analyst": DevKey(subject="analyst@example.com", user={})})
    client = TestClient(
        create_app(service, Authenticator(settings, formatted.project.user_context))
    )
    headers = {"X-API-Key": "analyst"}

    members = client.get("/v1/members", headers=headers).json()
    by_name = {m["name"]: m for m in members["metrics"]}
    assert by_name["average_order_value"]["format"] == FORMATS["average_order_value"]

    explained = client.get("/v1/explain/metric:average_order_value", headers=headers).json()
    assert explained["format"] == FORMATS["average_order_value"]

    body = {"metrics": ["average_order_value"], "dimensions": ["orders.status"]}
    answer = client.post("/v1/query", json=body, headers=headers).json()
    column = next(c for c in answer["columns"] if c["kind"] == "metric")
    assert column["format"] == FORMATS["average_order_value"]
    assert answer["evidence"]["metrics"][0]["format"] == FORMATS["average_order_value"]


def test_mcp_states_the_format(formatted, duckdb_connector, tmp_path, monkeypatch):
    service = _service(formatted, duckdb_connector, tmp_path)
    settings = AuthSettings(dev_keys={"agent": DevKey(subject="agent", user={})})
    server = build_mcp(service, Authenticator(settings, formatted.project.user_context))
    monkeypatch.setenv("COSMOS_API_KEY", "agent")

    def call(tool: str, **arguments):
        async def run():
            async with Client(server) as client:
                return await client.call_tool(tool, arguments)

        result = asyncio.run(run())
        if result.structured_content is not None:
            return result.structured_content
        return json.loads(result.content[0].text)

    members = {m["name"]: m for m in call("list_members")["metrics"]}
    assert members["discount_rate"]["format"] == FORMATS["discount_rate"]
    assert call("explain", name="metric:discount_rate")["format"] == FORMATS["discount_rate"]


def test_console_catalog_states_the_format(formatted, tmp_path):
    engine = Engine(formatted, ConnectionsFile(data_sources={}))
    console = Console(SemanticService(engine), runs_path=tmp_path / "none.jsonl", admins=set())
    items = {i["id"]: i for i in console.catalog()["items"]}
    assert items["metric:average_order_value"]["format"] == FORMATS["average_order_value"]
    assert "format" not in items["metric:net_revenue"]
