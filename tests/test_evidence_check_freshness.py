"""The latest check's freshness in every answer (DEC-178): the evidence of an answer that reads
a model declaring `freshness` carries `check_freshness`, the judgment of `data_freshness`
(DEC-129) restricted to the models the answer reads, with the same withholding under row
filters that need a user attribute. It reads the check runs log only and changes neither the
SQL nor the numbers."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile
from cosmos_semantic.engine import Engine
from cosmos_semantic.evidence import EvidenceBuilder
from cosmos_semantic.loader import load_project
from cosmos_semantic.planner import Principal, QueryRequest
from cosmos_semantic.service import SemanticService
from cosmos_semantic.spec import Freshness
from cosmos_semantic.trust import local_today
from tests.conftest import EXAMPLE

NORTHEAST = Principal(user={"region": "Northeast"}, channel="api", subject="ana@example.com")
REVENUE = QueryRequest(metrics=["revenue"], dimensions=["orders.status"])
BY_REGION = QueryRequest(metrics=["revenue"], dimensions=["customers.region"])
AT = "2026-12-24T09:00:00+00:00"

# The runs log carries the fixed timestamp AT; "today" is frozen to agree with it (DEC-189).
pytestmark = pytest.mark.usefixtures("frozen_today")


def _graph(*, declare=True):
    project = load_project(EXAMPLE)
    if declare:
        ages = {"orders.ordered_at": "1 day", "customers.created_at": "2 weeks"}
        for model in project.semantic_models:
            for dim in model.dimensions:
                max_age = ages.get(f"{model.name}.{dim.name}")
                if max_age:
                    dim.freshness = Freshness(max_age=max_age)
    return compile_project(project)


@pytest.fixture(scope="module")
def declared():
    return _graph()


def _service(graph, connector, runs_path=None) -> SemanticService:
    engine = Engine(graph, ConnectionsFile(data_sources={"src": connector.config}))
    engine._connectors["src"] = connector
    return SemanticService(engine, runs_path=runs_path)


def _write_runs(path, graph, *entries):
    run = {
        "event": "check",
        "at": AT,
        "run_id": "run_1",
        "model_hash": EvidenceBuilder(graph).model_hash,
        "freshness_mode": "fail",
        "rule_tests": {"total": 0, "passed": 0, "failed": 0, "failures": []},
        "reconciliations": [],
        "freshness": list(entries),
    }
    path.write_text(json.dumps(run) + "\n", encoding="utf-8")
    return path


def _entry(model, member, max_age, days, status, *, as_of, through=None, **extra):
    entry = {
        "model": model,
        "time_dimension": member,
        "max_age": max_age,
        "max_age_days": days,
        "status": status,
        "as_of": as_of.isoformat(),
        **extra,
    }
    if through is not None:
        entry["data_through"] = through.isoformat()
        entry["age_days"] = (as_of - through).days
    return entry


def _orders(status, through, today):
    return _entry("orders", "orders.ordered_at", "1 day", 1, status, as_of=today, through=through)


def test_fresh_at_the_latest_check(declared, duckdb_connector, tmp_path):
    today = local_today(declared)
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("ok", today, today))
    evidence = _service(declared, duckdb_connector, runs).query(REVENUE, NORTHEAST)["evidence"]
    block = evidence["check_freshness"]
    assert block["status"] == "yes" and "reason" not in block
    assert block["checked_at"] == AT
    assert block["today"] == today.isoformat()
    # Only the models the answer reads; `customers` declares freshness but is not read.
    assert block["models"] == [
        {
            "model": "orders",
            "time_dimension": "orders.ordered_at",
            "max_age": "1 day",
            "status": "yes",
            "reason": "fresh_through",
            "checked_at": AT,
            "checked_on": today.isoformat(),
            "data_through": today.isoformat(),
            "age_days": 0,
        }
    ]
    assert "customers" not in block["undeclared"]


def test_stale_at_the_latest_check(declared, duckdb_connector, tmp_path):
    today = local_today(declared)
    through = today - dt.timedelta(days=5)
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("stale", through, today))
    block = _service(declared, duckdb_connector, runs).query(REVENUE, NORTHEAST)["evidence"][
        "check_freshness"
    ]
    assert block["status"] == "no"
    (orders,) = block["models"]
    assert (orders["status"], orders["reason"]) == ("no", "stale_at_check")
    assert (orders["data_through"], orders["age_days"]) == (through.isoformat(), 5)


def test_without_a_check_the_state_is_reported(declared, duckdb_connector, tmp_path):
    for runs in (None, tmp_path / "missing.jsonl"):
        block = _service(declared, duckdb_connector, runs).query(REVENUE, NORTHEAST)["evidence"][
            "check_freshness"
        ]
        assert block["status"] == "unknown"
        assert block["reason"] == "freshness_not_checked"
        assert block["checked_at"] is None
        (orders,) = block["models"]
        assert (orders["status"], orders["reason"]) == ("unknown", "freshness_not_checked")
        assert orders["data_through"] is None


def test_an_unreadable_runs_log_does_not_fail_the_answer(declared, duckdb_connector, tmp_path):
    runs = tmp_path / "runs.jsonl"
    runs.write_text("not json\n", encoding="utf-8")
    result = _service(declared, duckdb_connector, runs).query(REVENUE, NORTHEAST)
    assert result["rows"]
    block = result["evidence"]["check_freshness"]
    assert (block["status"], block["reason"]) == ("unknown", "runs_log_unreadable")
    assert "not json" not in json.dumps(result["evidence"])


def test_withheld_under_row_filters_that_need_a_user(declared, duckdb_connector, tmp_path):
    """`customers` filters by `$user.region`: a day measured with no user context cannot stand
    for every user, as in `data_freshness`."""
    today = local_today(declared)
    through = today - dt.timedelta(days=2)
    customers = _entry(
        "customers",
        "customers.created_at",
        "2 weeks",
        14,
        "ok",
        as_of=today,
        through=through,
    )
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("ok", today, today), customers)
    service = _service(declared, duckdb_connector, runs)
    evidence = service.query(BY_REGION, NORTHEAST)["evidence"]
    models = {m["model"]: m for m in evidence["check_freshness"]["models"]}
    assert set(models) == {"customers", "orders"}
    assert models["customers"]["status"] == "yes"
    assert models["customers"]["withheld"] == "row_filters"
    assert models["customers"]["data_through"] is None
    assert models["customers"]["age_days"] is None
    # Quoted, so the check's `checked_at` timestamp on the same day does not match.
    assert f'"{through.isoformat()}"' not in json.dumps(evidence["check_freshness"])
    # `orders` has no row filter of its own: its day is shown.
    assert models["orders"]["data_through"] == today.isoformat()
    assert "withheld" not in models["orders"]
    # The same judgment as `data_freshness`, restricted to the models read.
    tool = {m["model"]: m for m in service.data_freshness(NORTHEAST)["models"]}
    assert models == {k: tool[k] for k in models}


def test_without_a_declared_model_the_envelope_keeps_its_shape(
    graph, declared, duckdb_connector, tmp_path
):
    today = local_today(declared)
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("ok", today, today))
    evidence = _service(graph, duckdb_connector, runs).query(REVENUE, NORTHEAST)["evidence"]
    assert "check_freshness" not in evidence


def test_changes_neither_the_sql_nor_the_numbers(declared, duckdb_connector, tmp_path):
    today = local_today(declared)
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("ok", today, today))
    with_check = _service(declared, duckdb_connector, runs).query(REVENUE, NORTHEAST)
    without = _service(declared, duckdb_connector).query(REVENUE, NORTHEAST)

    # The query has no ORDER BY, so the rows are compared in a fixed order.
    def rows(result):
        return sorted(result["rows"], key=lambda r: r["orders__status"])

    assert rows(with_check) == rows(without)
    for key in ("sql", "model_hash"):
        assert with_check["evidence"][key] == without["evidence"][key]


def test_an_unexpected_error_leaves_the_block_out(
    declared, duckdb_connector, tmp_path, monkeypatch
):
    """Metadata never fails an executed query: the answer and its audit record still come."""
    from cosmos_semantic.console import Console

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(Console, "data_freshness", boom)
    today = local_today(declared)
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("ok", today, today))
    result = _service(declared, duckdb_connector, runs).query(REVENUE, NORTHEAST)
    assert result["rows"]
    assert "check_freshness" not in result["evidence"]


# -- signed evidence (DEC-185) -----------------------------------------------------------------
#
# `check_freshness` is part of the envelope the signature covers (DEC-101): changing any of its
# fields, removing it or adding one to an answer signed without it makes `cosmos verify` fail,
# so the freshness claim of a signed answer cannot be altered unnoticed.


@pytest.fixture
def signing(tmp_path, monkeypatch):
    """A fresh Ed25519 key in COSMOS_EVIDENCE_SIGNING_KEY and its public key on disk."""
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from cosmos_semantic.evidence import load_public_key

    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    monkeypatch.setenv("COSMOS_EVIDENCE_SIGNING_KEY", private_pem)
    monkeypatch.delenv("COSMOS_EVIDENCE_KEY_ID", raising=False)
    public = tmp_path / "key.pub"
    public.write_bytes(public_pem)
    return public, load_public_key(public_pem)


def _signed_answer(graph, connector, runs):
    service = _service(graph, connector, runs)
    assert service.signer is not None
    # As an exported answer: plain JSON, then read back.
    return json.loads(json.dumps(service.query(REVENUE, NORTHEAST)))


def _cosmos_verify(tmp_path, answer, public):
    from typer.testing import CliRunner

    from cosmos_semantic.cli import app

    path = tmp_path / "answer.json"
    path.write_text(json.dumps(answer, ensure_ascii=False, indent=2), encoding="utf-8")
    return CliRunner().invoke(app, ["verify", str(path), "--public-key", str(public)])


def _assert_valid(tmp_path, answer, signing):
    from cosmos_semantic.evidence import signature_valid

    public, key = signing
    assert signature_valid(answer["evidence"], key)
    out = _cosmos_verify(tmp_path, answer, public)
    assert out.exit_code == 0, out.output
    assert "signature valid" in out.output


def _assert_invalid(tmp_path, answer, signing):
    from cosmos_semantic.evidence import signature_valid

    public, key = signing
    assert not signature_valid(answer["evidence"], key)
    out = _cosmos_verify(tmp_path, answer, public)
    assert out.exit_code == 1, out.output
    assert "invalid" in out.output
    assert "signature valid" not in out.output


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(lambda b: b.update(status="no"), id="status"),
        pytest.param(lambda b: b.update(reason="freshness_not_checked"), id="add-reason"),
        pytest.param(lambda b: b.update(checked_at="2030-01-01T00:00:00+00:00"), id="checked_at"),
        pytest.param(lambda b: b["models"][0].update(status="unknown"), id="model-status"),
        pytest.param(lambda b: b["models"][0].update(reason="stale_at_check"), id="model-reason"),
        pytest.param(lambda b: b["models"][0].update(data_through="2001-01-01"), id="through"),
        pytest.param(lambda b: b["models"][0].update(age_days=0.5), id="age_days"),
        pytest.param(lambda b: b["models"][0].pop("data_through"), id="drop-through"),
        pytest.param(lambda b: b["models"].clear(), id="drop-models"),
    ],
)
def test_a_changed_check_freshness_fails_the_signature(
    declared, duckdb_connector, tmp_path, signing, tamper
):
    today = local_today(declared)
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("ok", today, today))
    answer = _signed_answer(declared, duckdb_connector, runs)
    assert answer["evidence"]["check_freshness"]["status"] == "yes"
    _assert_valid(tmp_path, answer, signing)

    tamper(answer["evidence"]["check_freshness"])
    _assert_invalid(tmp_path, answer, signing)


def test_a_stale_answer_cannot_be_passed_off_as_fresh(
    declared, duckdb_connector, tmp_path, signing
):
    """The tampering that matters: a `no` rewritten as `yes`, with the reason to match."""
    today = local_today(declared)
    through = today - dt.timedelta(days=5)
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("stale", through, today))
    answer = _signed_answer(declared, duckdb_connector, runs)
    _assert_valid(tmp_path, answer, signing)

    block = answer["evidence"]["check_freshness"]
    (orders,) = block["models"]
    assert (block["status"], orders["reason"]) == ("no", "stale_at_check")
    block["status"] = "yes"
    orders.update(status="yes", reason="fresh_through", data_through=today.isoformat(), age_days=0)
    _assert_invalid(tmp_path, answer, signing)


def test_removing_check_freshness_fails_the_signature(
    declared, duckdb_connector, tmp_path, signing
):
    today = local_today(declared)
    through = today - dt.timedelta(days=5)
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("stale", through, today))
    answer = _signed_answer(declared, duckdb_connector, runs)
    _assert_valid(tmp_path, answer, signing)

    del answer["evidence"]["check_freshness"]
    _assert_invalid(tmp_path, answer, signing)


def test_adding_check_freshness_fails_the_signature(
    graph, declared, duckdb_connector, tmp_path, signing
):
    """An answer signed without the block (no model it reads declares `freshness`) cannot be
    given one afterwards."""
    today = local_today(declared)
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("ok", today, today))
    answer = _signed_answer(graph, duckdb_connector, runs)
    assert "check_freshness" not in answer["evidence"]
    _assert_valid(tmp_path, answer, signing)

    fresh = _signed_answer(declared, duckdb_connector, runs)
    answer["evidence"]["check_freshness"] = fresh["evidence"]["check_freshness"]
    _assert_invalid(tmp_path, answer, signing)
