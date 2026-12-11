"""DEC-109, first slice: the console's "View as", for admins.

An admin picks a user from the audit log, or enters claims for the declared `user_context`
fields, and a channel. ``POST /v1/console/view-as/policies`` says which row filters and
personal-data rules apply to that user; ``POST /v1/console/view-as/query`` answers as that
user would, with the admin's own row filters applied too, so View as never shows more than
the admin may see. Its evidence and audit record say it was produced under View as."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.errors import ModelError
from cosmos_semantic.loader import load_project
from cosmos_semantic.service import VIEW_AS_CAVEAT, SemanticService
from cosmos_semantic.spec import RowFilter, UserContextField
from cosmos_semantic.view_as import viewer_graph

from .conftest import EXAMPLE

ADMIN = {"X-API-Key": "lead"}  # admin, region Midwest
GLOBAL = {"X-API-Key": "global"}  # admin, region ALL (every region in the test model)
BARE = {"X-API-Key": "bare"}  # admin without a region claim
ANALYST = {"X-API-Key": "analyst"}  # not an admin, region South
BY_REGION = {"metrics": ["customer_count"], "dimensions": ["customers.region"]}


def _graph(everyone_value: bool):
    """The example model; with ``everyone_value``, `region: ALL` passes the customers filter."""
    project = load_project(EXAMPLE)
    if everyone_value:
        models = []
        for model in project.semantic_models:
            if model.name == "customers":
                rf = RowFilter(
                    name="by_region", filter="({region} = $user.region OR $user.region = 'ALL')"
                )
                model = model.model_copy(update={"row_filters": [rf]})
            models.append(model)
        project = project.model_copy(update={"semantic_models": models})
    return compile_project(project)


def _client(duckdb_connector, tmp_path, *, everyone_value: bool = False) -> TestClient:
    connections = ConnectionsFile(
        data_sources={"local": DataSourceConfig(type="duckdb")}, default="local"
    )
    graph = _graph(everyone_value)
    engine = Engine(graph, connections)
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(
        engine,
        audit_path=tmp_path / "audit.jsonl",
        runs_path=tmp_path / "runs.jsonl",
        admins={"lead@example.com", "global@example.com", "bare@example.com"},
    )
    settings = AuthSettings(
        dev_keys={
            "lead": DevKey(subject="lead@example.com", user={"region": "Midwest"}),
            "global": DevKey(subject="global@example.com", user={"region": "ALL"}),
            "bare": DevKey(subject="bare@example.com"),
            "analyst": DevKey(subject="analyst@example.com", user={"region": "South"}),
        }
    )
    return TestClient(create_app(service, Authenticator(settings, graph.project.user_context)))


@pytest.fixture
def client(duckdb_connector, tmp_path):
    return _client(duckdb_connector, tmp_path)


@pytest.fixture
def broad(duckdb_connector, tmp_path):
    """A model where the claim `region: ALL` sees every region."""
    return _client(duckdb_connector, tmp_path, everyone_value=True)


def _view(client, headers, target, request=BY_REGION):
    return client.post(
        "/v1/console/view-as/query", json={"as": target, "request": request}, headers=headers
    )


def _regions(response) -> dict[str, int]:
    assert response.status_code == 200, response.text
    return {r["customers__region"]: r["customer_count"] for r in response.json()["rows"]}


def test_only_admins_view_as(client):
    target = {"user": {"region": "South"}}
    assert client.get("/v1/console/view-as", headers=ANALYST).status_code == 403
    assert (
        client.post("/v1/console/view-as/policies", json=target, headers=ANALYST).status_code == 403
    )
    response = _view(client, ANALYST, target)
    assert response.status_code == 403
    assert "COSMOS_CONSOLE_ADMINS" in response.json()["detail"]
    assert client.get("/v1/console/view-as").status_code == 401
    assert _view(client, {}, target).status_code == 401


def test_the_target_row_filter_applies(broad):
    everything = _regions(broad.post("/v1/query", json=BY_REGION, headers=GLOBAL))
    assert len(everything) > 1
    south = _regions(_view(broad, GLOBAL, {"user": {"region": "South"}}))
    assert south == {"South": everything["South"]}
    assert _regions(_view(broad, GLOBAL, {"user": {"region": "ALL"}})) == everything


def test_a_target_without_the_claim_is_denied(broad):
    response = _view(broad, GLOBAL, {"user": {}})
    assert response.status_code == 403
    assert "`region`" in response.json()["detail"]


def test_view_as_never_widens_the_viewer_access(broad, client):
    # A Midwest admin viewing as ALL sees Midwest only, not every region.
    mine = _regions(broad.post("/v1/query", json=BY_REGION, headers=ADMIN))
    assert set(mine) == {"Midwest"}
    assert _regions(_view(broad, ADMIN, {"user": {"region": "ALL"}})) == mine
    # As South, nothing: the South rows, which the South analyst sees, are beyond the admin's
    # own Midwest access.
    assert _regions(client.post("/v1/query", json=BY_REGION, headers=ANALYST))
    assert _regions(_view(client, ADMIN, {"user": {"region": "South"}})) == {}
    # An admin with no region claim cannot see region-filtered data, and View as does not
    # change that.
    response = _view(client, BARE, {"user": {"region": "South"}})
    assert response.status_code == 403
    assert "your own `region`" in response.json()["detail"]
    assert "viewer__" not in response.json()["detail"]


def test_the_agent_channel_applies_personal_data_rules(client):
    request = {"metrics": ["customer_count"], "dimensions": ["customers.email"], "limit": 5}
    as_person = _view(client, ADMIN, {"user": {"region": "Midwest"}}, request)
    assert as_person.status_code == 200, as_person.text
    as_agent = _view(client, ADMIN, {"user": {"region": "Midwest"}, "channel": "mcp"}, request)
    assert as_agent.status_code == 403
    assert "never reaches AI agents" in as_agent.json()["detail"]


def test_evidence_and_audit_mark_view_as(client, tmp_path):
    response = _view(client, ADMIN, {"user": {"region": "Midwest"}, "channel": "mcp"})
    assert response.status_code == 200, response.text
    evidence = response.json()["evidence"]
    shadow_hash = evidence["view_as"].pop("shadow_model_hash")
    assert evidence["view_as"] == {
        "viewer": "lead@example.com",
        "as": {"subject": None, "user_context": {"region": "Midwest"}, "channel": "mcp"},
        "viewer_row_filters_applied": True,
    }
    # The derived copy is named apart from the served model.
    assert len(shadow_hash) == 64 and shadow_hash != evidence["model_hash"]
    assert VIEW_AS_CAVEAT in evidence["caveats"]
    assert evidence["principal"]["subject"] == "lead@example.com"
    assert evidence["principal"]["channel"] == "mcp"
    names = {f["name"] for f in evidence["policies"]["row_filters"]}
    assert names == {"by_region", "by_region__viewer"}
    # The served model's hash, not the shadow copy's.
    assert (
        evidence["model_hash"]
        == client.get("/v1/console/overview", headers=ADMIN).json()["model_hash"]
    )

    records = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    query = next(r for r in records if r["query_id"] == evidence["query_id"])
    assert query["view_as"] == {**evidence["view_as"], "shadow_model_hash": shadow_hash}
    assert query["principal"]["subject"] == "lead@example.com"
    # Not replayable as a plain query, and not shown to the user it was viewed as.
    replay = client.post(f"/v1/replay/{evidence['query_id']}", headers=ADMIN)
    assert replay.status_code == 403
    assert "View as" in replay.json()["detail"]
    answers = client.get("/v1/console/answers", headers=ANALYST).json()["answers"]
    assert all(a["query_id"] != evidence["query_id"] for a in answers)
    # The admin's Answers view marks it, in the list and in the detail.
    mine = client.get("/v1/console/answers", headers=ADMIN).json()["answers"]
    row = next(a for a in mine if a["query_id"] == evidence["query_id"])
    assert row["view_as"]["viewer"] == "lead@example.com"
    detail = client.get(f"/v1/console/answers/{evidence['query_id']}", headers=ADMIN).json()
    assert detail["view_as"]["as"]["channel"] == "mcp"
    # Usage counts it apart from the admin's own use.
    usage = client.get("/v1/console/usage", headers=ADMIN).json()
    channels = {(p["subject"], p["channel"]) for p in usage["by_principal"]}
    assert ("lead@example.com", "view_as") in channels
    assert ("lead@example.com", "mcp") not in channels


def test_users_come_from_the_audit_log(client):
    assert client.post("/v1/query", json=BY_REGION, headers=ANALYST).status_code == 200
    assert _view(client, ADMIN, {"user": {"region": "Midwest"}}).status_code == 200
    options = client.get("/v1/console/view-as", headers=ADMIN).json()
    users = {u["subject"]: u for u in options["users"]}
    # The View as answer is the admin's, but its claims are not: it lists no admin entry.
    assert set(users) == {"analyst@example.com"}
    assert users["analyst@example.com"]["user_context"] == {"region": "South"}
    assert options["fields"][0]["name"] == "region"
    assert options["fields"][0]["values_seen"] == ["South"]
    assert options["viewer"] == {
        "subject": "lead@example.com",
        "user_context": {"region": "Midwest"},
    }

    # Viewing as that subject uses the claims recorded for them.
    response = _view(client, ADMIN, {"subject": "analyst@example.com"})
    assert _regions(response) == {}  # South, narrowed by the admin's Midwest
    assert response.json()["evidence"]["view_as"]["as"] == {
        "subject": "analyst@example.com",
        "user_context": {"region": "South"},
        "channel": "api",
    }


def test_invalid_targets_are_refused(client):
    undeclared = _view(client, ADMIN, {"user": {"role": "admin"}})
    assert undeclared.status_code == 400
    assert "`role`" in undeclared.json()["detail"]
    both = _view(client, ADMIN, {"subject": "analyst@example.com", "user": {"region": "South"}})
    assert both.status_code == 400
    neither = _view(client, ADMIN, {})
    assert neither.status_code == 400
    unknown = _view(client, ADMIN, {"subject": "nobody@example.com"})
    assert unknown.status_code == 404
    assert _view(client, ADMIN, {"user": {"region": ["South", "North"]}}).status_code == 422
    assert _view(client, ADMIN, {"user": {"region": "South"}, "channel": "cli"}).status_code == 422
    long_value = _view(client, ADMIN, {"user": {"region": "x" * 300}})
    assert long_value.status_code == 400


def test_policies_say_what_applies(client, tmp_path):
    response = client.post(
        "/v1/console/view-as/policies",
        json={"user": {"region": "South"}, "channel": "mcp"},
        headers=ADMIN,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    by_region = next(f for f in body["row_filters"] if f["name"] == "by_region")
    assert by_region["state"] == "applies"
    assert by_region["user_fields"] == {"region": "South"}
    assert by_region["your_fields"] == {"region": "Midwest"}
    assert by_region["same_as_yours"] is False
    email = next(d for d in body["personal_data"] if d["dimension"] == "customers.email")
    assert email == {"dimension": "customers.email", "sensitivity": "personal", "denied": True}

    denied = client.post("/v1/console/view-as/policies", json={"user": {}}, headers=ADMIN).json()
    assert next(f for f in denied["row_filters"] if f["name"] == "by_region")["state"] == "denied"
    bare = client.post(
        "/v1/console/view-as/policies", json={"user": {"region": "South"}}, headers=BARE
    ).json()
    assert (
        next(f for f in bare["row_filters"] if f["name"] == "by_region")["state"]
        == "beyond_your_access"
    )
    # Looking at someone's policies is recorded too.
    records = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert [r["event"] for r in records] == ["view_as", "view_as", "view_as"]
    assert records[0]["view_as"]["viewer"] == "lead@example.com"


def test_local_anonymous_admin_only_narrows(duckdb_connector, tmp_path):
    """`--allow-anonymous` makes the person at the keyboard an admin, with no claims: View as
    works on unfiltered models and refuses filtered ones, as their own queries are refused."""
    graph = _graph(False)
    connections = ConnectionsFile(
        data_sources={"local": DataSourceConfig(type="duckdb")}, default="local"
    )
    engine = Engine(graph, connections)
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl", admins=set())
    client = TestClient(create_app(service, None, allow_anonymous=True))
    unfiltered = {"metrics": ["completed_revenue"]}
    assert client.post("/v1/query", json=unfiltered).status_code == 200
    as_south = _view(client, {}, {"user": {"region": "South"}}, unfiltered)
    assert as_south.status_code == 200, as_south.text
    assert as_south.json()["evidence"]["view_as"]["viewer"] == "anonymous"
    assert as_south.json()["evidence"]["principal"]["user_context"] == {"region": "South"}
    assert client.post("/v1/query", json=BY_REGION).status_code == 403
    refused = _view(client, {}, {"user": {"region": "South"}})
    assert refused.status_code == 403
    assert "your own `region`" in refused.json()["detail"]


def test_a_model_that_clashes_with_the_shadow_names_is_refused(duckdb_connector, tmp_path):
    project = load_project(EXAMPLE)
    context = {**project.user_context, "viewer__region": UserContextField(claim="r")}
    with pytest.raises(ModelError, match="viewer__region"):
        viewer_graph(compile_project(project.model_copy(update={"user_context": context})))

    models = []
    for model in project.semantic_models:
        if model.name == "customers":
            taken = RowFilter(name="by_region__viewer", filter="{region} = 'South'")
            model = model.model_copy(update={"row_filters": [*model.row_filters, taken]})
        models.append(model)
    clash = compile_project(project.model_copy(update={"semantic_models": models}))
    with pytest.raises(ModelError, match="by_region__viewer"):
        viewer_graph(clash)

    # Through the API, View as fails closed: no answer.
    connections = ConnectionsFile(
        data_sources={"local": DataSourceConfig(type="duckdb")}, default="local"
    )
    engine = Engine(clash, connections)
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(
        engine, audit_path=tmp_path / "audit.jsonl", admins={"lead@example.com"}
    )
    settings = AuthSettings(
        dev_keys={"lead": DevKey(subject="lead@example.com", user={"region": "Midwest"})}
    )
    client = TestClient(
        create_app(service, Authenticator(settings, clash.project.user_context)),
        raise_server_exceptions=False,
    )
    response = _view(client, ADMIN, {"user": {"region": "Midwest"}})
    assert response.status_code == 500
    assert "View as is unavailable" in response.json()["detail"]
