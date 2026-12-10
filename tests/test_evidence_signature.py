"""DEC-101: signed evidence, verified offline with `cosmos verify`.

With an Ed25519 private key in COSMOS_EVIDENCE_SIGNING_KEY, each answer's evidence carries
`signature` over its canonical JSON (result hash included); `cosmos verify` checks it with the
public key and recomputes the result hash from the rows, with no data source. Without the key,
answers are unchanged, and the key never appears in an answer, an error or a log."""

from __future__ import annotations

import json
import logging

import pytest
from typer.testing import CliRunner

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cosmos_semantic.api import create_app  # noqa: E402
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey  # noqa: E402
from cosmos_semantic.cli import app  # noqa: E402
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig  # noqa: E402
from cosmos_semantic.engine import Engine  # noqa: E402
from cosmos_semantic.errors import ModelError  # noqa: E402
from cosmos_semantic.evidence import (  # noqa: E402
    EvidenceSigner,
    canonical_json,
    public_key_id,
)
from cosmos_semantic.planner import Principal, QueryRequest  # noqa: E402
from cosmos_semantic.service import SemanticService  # noqa: E402

runner = CliRunner()
REQUEST = QueryRequest(
    metrics=["revenue", "order_count"],
    dimensions=["orders.ordered_at__month", "orders.status"],
)


def _keys() -> tuple[str, bytes, Ed25519PrivateKey]:
    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private_pem, public_pem, key


def _key_body(pem: str) -> str:
    """The base64 body of a PEM, the part that must never leak."""
    return "".join(line for line in pem.splitlines() if not line.startswith("-----"))


@pytest.fixture
def keys():
    return _keys()


def _service(graph, duckdb_connector, tmp_path) -> SemanticService:
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    return SemanticService(engine, audit_path=tmp_path / "audit.jsonl")


@pytest.fixture
def signed(graph, duckdb_connector, tmp_path, monkeypatch, keys):
    private_pem, public_pem, _ = keys
    monkeypatch.setenv("COSMOS_EVIDENCE_SIGNING_KEY", private_pem)
    monkeypatch.delenv("COSMOS_EVIDENCE_KEY_ID", raising=False)
    service = _service(graph, duckdb_connector, tmp_path)
    public = tmp_path / "key.pub"
    public.write_bytes(public_pem)
    return service, public


def _verify(tmp_path, data, public, name="answer.json"):
    path = tmp_path / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return runner.invoke(app, ["verify", str(path), "--public-key", str(public)])


def test_signed_answer_verifies_and_its_rows_match(signed, tmp_path, keys):
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    signature = answer["evidence"]["signature"]
    assert signature["alg"] == "Ed25519"
    assert signature["key_id"] == public_key_id(keys[2].public_key())
    assert signature["key_id"].startswith("ed25519:") and len(signature["key_id"]) == 24
    assert answer["row_count"] > 1 and answer["evidence"]["result"]["hash"]

    out = _verify(tmp_path, answer, public)
    assert out.exit_code == 0, out.output
    assert "signature valid" in out.output
    assert f"result_hash matches the {answer['row_count']} rows" in out.output


@pytest.mark.parametrize(
    "tamper",
    [
        lambda e: e["result"].update(hash="0" * 64),
        lambda e: e["metrics"][0].update(name="net_revenue"),
        lambda e: e["sql"].update(text=e["sql"]["text"] + " "),
        lambda e: e["policies"].update(sensitive_data_blocked_for_agents=True),
        lambda e: e.update(as_of="2001-01-01"),
        lambda e: e["signature"].update(value=e["signature"]["value"][::-1]),
    ],
)
def test_a_changed_envelope_fails(signed, tmp_path, tamper):
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    tamper(answer["evidence"])
    out = _verify(tmp_path, answer, public)
    assert out.exit_code == 1
    assert "invalid" in out.output


def test_a_changed_row_fails_the_result_hash(signed, tmp_path):
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    answer["rows"][0]["revenue"] = answer["rows"][0]["revenue"] + 1
    out = _verify(tmp_path, answer, public)
    assert out.exit_code == 1
    assert "signature valid" in out.output
    assert "rows do not match the signed result_hash" in out.output

    swapped = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    swapped["rows"].pop()
    swapped["row_count"] -= 1
    out = _verify(tmp_path, swapped, public)
    assert out.exit_code == 0  # signature valid, the rows are reported as incomplete
    assert "not recomputed" in out.output


def test_the_rows_order_does_not_matter(signed, tmp_path):
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    answer["rows"].reverse()
    assert _verify(tmp_path, answer, public).exit_code == 0


def test_wrong_key_and_unsigned_evidence_fail(signed, tmp_path):
    service, _ = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    other = tmp_path / "other.pub"
    other.write_bytes(_keys()[1])
    out = _verify(tmp_path, answer, other)
    assert out.exit_code == 1 and "another key" in out.output

    del answer["evidence"]["signature"]
    out = _verify(tmp_path, answer, tmp_path / "key.pub")
    assert out.exit_code == 1 and "not signed" in out.output


def test_unreadable_inputs_exit_2(signed, tmp_path):
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    bad = tmp_path / "bad.pub"
    bad.write_text("not a key")
    assert _verify(tmp_path, answer, bad).exit_code == 2
    (tmp_path / "junk.json").write_text("{")
    out = runner.invoke(app, ["verify", str(tmp_path / "junk.json"), "--public-key", str(public)])
    assert out.exit_code == 2
    assert _verify(tmp_path, [1, 2], public).exit_code == 2


def test_evidence_download_verifies_without_rows(signed, tmp_path):
    """The console's "Download evidence" file (DEC-94) is the envelope alone, written by
    JavaScript (`JSON.stringify`), which writes 1.0 as 1."""
    service, public = signed
    evidence = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))["evidence"]

    def as_javascript(value):
        if isinstance(value, dict):
            return {k: as_javascript(v) for k, v in value.items()}
        if isinstance(value, list):
            return [as_javascript(v) for v in value]
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    out = _verify(tmp_path, as_javascript(evidence), public, "evidence.json")
    assert out.exit_code == 0, out.output
    assert "signature valid" in out.output
    assert "not recomputed: the file has no rows" in out.output


def test_api_answer_verifies(signed, graph, tmp_path):
    """The answer as the REST API sends it (FastAPI's JSON encoding), not only as Python."""
    service, public = signed
    settings = AuthSettings(dev_keys={"k": DevKey(subject="analyst@example.com", user={})})
    client = TestClient(create_app(service, Authenticator(settings, graph.project.user_context)))
    response = client.post(
        "/v1/query",
        json=REQUEST.model_dump(mode="json", exclude_defaults=True),
        headers={"Authorization": "Bearer k"},
    )
    assert response.status_code == 200, response.text
    path = tmp_path / "api.json"
    path.write_bytes(response.content)
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
    assert out.exit_code == 0, out.output
    assert "result_hash matches" in out.output


def test_explicit_key_id(graph, duckdb_connector, tmp_path, monkeypatch, keys):
    monkeypatch.setenv("COSMOS_EVIDENCE_SIGNING_KEY", keys[0])
    monkeypatch.setenv("COSMOS_EVIDENCE_KEY_ID", "cosmos-2026-12")
    service = _service(graph, duckdb_connector, tmp_path)
    answer = service.query(REQUEST, Principal(channel="cli"))
    assert answer["evidence"]["signature"]["key_id"] == "cosmos-2026-12"


def test_key_on_one_line_with_escaped_newlines(keys):
    signer = EvidenceSigner.from_env({"COSMOS_EVIDENCE_SIGNING_KEY": keys[0].replace("\n", "\\n")})
    assert signer is not None and signer.key_id == public_key_id(keys[2].public_key())


def test_without_a_key_the_answer_is_unchanged(graph, duckdb_connector, tmp_path, monkeypatch):
    monkeypatch.delenv("COSMOS_EVIDENCE_SIGNING_KEY", raising=False)
    service = _service(graph, duckdb_connector, tmp_path)
    assert service.signer is None
    built = []
    original = service.evidence.build

    def build(**kwargs):
        built.append(original(**kwargs))
        return built[-1]

    monkeypatch.setattr(service.evidence, "build", build)
    answer = service.query(REQUEST, Principal(channel="cli"))
    assert answer["evidence"] is built[0]  # the envelope as built, not re-encoded
    assert "signature" not in answer["evidence"]


def test_signing_keeps_the_envelope_content(signed):
    """The signed envelope is the unsigned one plus `signature`, as JSON."""
    service, _ = signed
    signer, service.signer = service.signer, None
    plain = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli")), default=str))
    service.signer = signer
    signed_answer = service.query(REQUEST, Principal(channel="cli"))
    evidence = dict(signed_answer["evidence"])
    del evidence["signature"]
    for volatile in ("query_id", "generated_at"):
        evidence.pop(volatile)
        plain["evidence"].pop(volatile)
    assert evidence == plain["evidence"]
    assert signed_answer["rows"] == plain["rows"]


def test_canonical_json_is_sorted_compact_utf8():
    envelope = {"b": 1.0, "a": {"ç": "São Paulo", "x": [2.5, True, None]}, "signature": {"v": 1}}
    assert canonical_json(envelope) == '{"a":{"x":[2.5,true,null],"ç":"São Paulo"},"b":1}'.encode()


@pytest.mark.parametrize(
    "value",
    [
        "not a key",
        "-----BEGIN PRIVATE KEY-----\nAAAAsecretmaterial\n-----END PRIVATE KEY-----",
        None,  # an RSA key: valid PEM, wrong algorithm
    ],
)
def test_an_unusable_key_fails_without_showing_it(
    graph, duckdb_connector, tmp_path, monkeypatch, value
):
    if value is None:
        from cryptography.hazmat.primitives.asymmetric import rsa

        value = (
            rsa.generate_private_key(public_exponent=65537, key_size=1024)
            .private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            .decode()
        )
    monkeypatch.setenv("COSMOS_EVIDENCE_SIGNING_KEY", value)
    with pytest.raises(ModelError) as info:
        _service(graph, duckdb_connector, tmp_path)
    message = str(info.value)
    assert "COSMOS_EVIDENCE_SIGNING_KEY" in message
    assert _key_body(value)[:12] not in message
    # Raised outside the parse error, so no chained exception can quote the key either.
    assert info.value.__cause__ is None and info.value.__context__ is None


def test_the_key_never_reaches_answers_logs_or_audit(signed, tmp_path, keys, caplog):
    service, _ = signed
    body = _key_body(keys[0])
    caplog.set_level(logging.DEBUG)
    answer = service.query(REQUEST, Principal(channel="cli"))
    text = json.dumps(answer)
    audit = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    for haystack in (text, audit, caplog.text, repr(service.signer), repr(vars(service))):
        assert body not in haystack
        assert "PRIVATE KEY" not in haystack
