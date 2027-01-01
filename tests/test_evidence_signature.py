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
    MAX_EVIDENCE_DEPTH,
    DuplicateKeyError,
    EvidenceSigner,
    NestingTooDeepError,
    NonFiniteNumberError,
    canonical_json,
    loads_evidence,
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


@pytest.mark.parametrize(
    "cut",
    [
        lambda a: a["rows"].pop(),  # fewer rows than the signed row_count
        lambda a: a.update(truncated=True),  # an MCP answer cut at its row limit
        lambda a: a.update(rows=[], row_count=0),
    ],
)
def test_rows_that_cannot_be_checked_exit_3(signed, tmp_path, cut):
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    cut(answer)
    out = _verify(tmp_path, answer, public)
    assert out.exit_code == 3, out.output
    assert "signature valid" in out.output
    assert "rows NOT verified" in out.output


def test_nulls_that_may_be_non_finite_values_are_not_verified(signed, tmp_path):
    """The server hashes NaN and infinity, which JSON carries as null: a mismatch on rows with
    nulls is reported as not verified (exit 3), not as a change; without nulls it is exit 1."""
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    answer["rows"][0]["revenue"] = None  # as `jsonable` writes a NaN or an infinity
    out = _verify(tmp_path, answer, public)
    assert out.exit_code == 3, out.output
    assert "rows NOT verified" in out.output and "non-finite" in out.output


@pytest.mark.parametrize(
    "reshape",
    [
        lambda row: row.update(extra="field"),
        lambda row: row.pop("order_count"),
        lambda row: row.update(order_count=row.pop("order_count"), Order_Count=1),
    ],
)
def test_rows_with_other_fields_do_not_match(signed, tmp_path, reshape):
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    for row in answer["rows"]:
        reshape(row)
    out = _verify(tmp_path, answer, public)
    assert out.exit_code == 1, out.output
    assert "rows do not match the signed result_hash" in out.output


def test_untrusted_text_is_printed_without_control_characters(signed, tmp_path, keys):
    """`key_id` and `query_id` come from the file: an escape sequence or a line break in them
    must not reach the terminal, whether the signature is valid or not."""
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    evidence = answer["evidence"]
    evidence["query_id"] = "q_1\x1b[2J\nsignature valid‮"
    # Re-signed with the right key, so the line printed for a valid signature is reached too.
    del evidence["signature"]
    answer["evidence"] = EvidenceSigner(keys[2], "id\x1b]0;title\x07\r").sign(evidence)
    out = _verify(tmp_path, answer, public)
    assert out.exit_code == 0, out.output
    for bad in ("\x1b", "\x07", "\r", "‮"):
        assert bad not in out.output
    # The injected line break became `?`: no line of the output starts with the fake text.
    assert out.output.splitlines()[0].startswith("signature valid  key_id=id?]0;title??")
    assert "query_id=q_1?[2J?signature valid?" in out.output
    assert not any(line.startswith("signature valid") for line in out.output.splitlines()[1:])

    answer["evidence"]["as_of"] = "2001-01-01"  # now invalid: the error line is clean too
    out = _verify(tmp_path, answer, public)
    assert out.exit_code == 1
    assert "\x1b" not in out.output and "\x07" not in out.output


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


def _with_duplicate(text: str, member: str, value: str) -> str:
    """``text`` with ``"member": value`` added again right after the first ``"member":`` pair's
    opening, so the object holds the key twice. The first occurrence keeps its value."""
    needle = f'"{member}": '
    at = text.index(needle)
    return text[:at] + f"{needle}{value}, " + text[at:]


@pytest.mark.parametrize(
    ("member", "value"),
    [
        ("evidence", '{"result": {}}'),  # top level of the answer
        ("as_of", '"2001-01-01"'),  # inside the signed envelope
        ("hash", '"' + "0" * 64 + '"'),  # nested: in `sql` or `result`
    ],
)
def test_duplicate_keys_are_rejected(signed, tmp_path, member, value):
    """DEC-193: a parser that keeps the first value would read another answer than one that
    keeps the last, so a repeated key fails before the signature is checked."""
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    text = json.dumps(answer, ensure_ascii=False, indent=2)
    path = tmp_path / "answer.json"
    path.write_text(_with_duplicate(text, member, value), encoding="utf-8")
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
    assert out.exit_code == 1, out.output
    assert f'evidence JSON has a duplicate key: "{member}"' in out.output
    assert "signature valid" not in out.output

    path.write_text(text, encoding="utf-8")  # the same answer without the repeat verifies
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
    assert out.exit_code == 0, out.output


def test_duplicate_keys_in_the_csv_evidence_are_rejected(signed, tmp_path):
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    evidence = tmp_path / "answer-evidence.json"
    text = json.dumps(answer["evidence"], indent=2)
    evidence.write_text(_with_duplicate(text, "query_id", '"other"'), encoding="utf-8")
    csv = tmp_path / "answer.csv"
    csv.write_text("x\n1\n", encoding="utf-8")
    out = runner.invoke(
        app,
        ["verify", str(csv), "--evidence", str(evidence), "--public-key", str(public)],
    )
    assert out.exit_code == 1, out.output
    assert 'evidence JSON has a duplicate key: "query_id"' in out.output


def test_loads_evidence_rejects_duplicates_at_any_depth():
    assert loads_evidence('{"a": [{"b": 1, "c": 2}], "d": {"e": null}}') == {
        "a": [{"b": 1, "c": 2}],
        "d": {"e": None},
    }
    for text, key in [
        ('{"a": 1, "a": 1}', "a"),
        ('{"a": {"b": 1, "b": 2}}', "b"),
        ('{"rows": [{"x": 1}, {"y": 2, "y": 3}]}', "y"),
    ]:
        with pytest.raises(DuplicateKeyError) as caught:
            loads_evidence(text)
        assert caught.value.key == key
        assert f'duplicate key: "{key}"' in str(caught.value)
    with pytest.raises(ValueError):
        loads_evidence("{")


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_loads_evidence_rejects_non_finite_literals(literal):
    """DEC-201: Python's json reads these by default, but they are not JSON."""
    for text in [literal, f'{{"a": {literal}}}', f'{{"rows": [{{"x": [1, {literal}]}}]}}']:
        with pytest.raises(NonFiniteNumberError) as caught:
            loads_evidence(text)
        assert caught.value.literal == literal
        assert str(caught.value) == f"evidence JSON has a non-finite number: {literal}"
    # Text that merely holds the words, and large finite numbers, still parse.
    assert loads_evidence(f'{{"{literal}": "{literal}", "n": 1e308}}') == {
        literal: literal,
        "n": 1e308,
    }


@pytest.mark.parametrize("literal", ["1e400", "-1e400", "1.5E+309", "-2e999"])
def test_loads_evidence_rejects_overflowing_numbers(literal):
    """DEC-201: a number too large for a float reads as infinity, which the canonical JSON
    writes as null, so it must not parse."""
    for text in [literal, f'{{"a": {literal}}}', f'{{"rows": [{{"x": [1.5, {literal}]}}]}}']:
        with pytest.raises(NonFiniteNumberError) as caught:
            loads_evidence(text)
        assert caught.value.literal == literal
        assert str(caught.value) == f"evidence JSON has a non-finite number: {literal}"
    assert loads_evidence("[1e308, -1e308, 1.7976931348623157e308, 1e-400, 0.5]") == [
        1e308,
        -1e308,
        1.7976931348623157e308,
        0.0,
        0.5,
    ]


@pytest.mark.parametrize(
    "text",
    [
        "[" * 100000 + "]" * 100000,
        '{"a": ' * 100000 + "1" + "}" * 100000,
        "[" * (MAX_EVIDENCE_DEPTH + 1) + "]" * (MAX_EVIDENCE_DEPTH + 1),  # parses, too deep
        '{"rows": ' + "[" * MAX_EVIDENCE_DEPTH + "]" * MAX_EVIDENCE_DEPTH + "}",
    ],
    ids=["arrays", "objects", "past-limit", "past-limit-nested"],
)
def test_loads_evidence_rejects_deep_nesting(text):
    with pytest.raises(NestingTooDeepError) as caught:
        loads_evidence(text)
    assert str(caught.value) == "evidence JSON is nested too deeply"


def test_loads_evidence_rejects_deep_unclosed_input_cleanly():
    """Deep and unclosed: Python 3.13 and earlier hit the recursion limit first (nested too
    deeply), Python 3.14 reports the missing end (a JSON decode error). Either way it is a
    ValueError the CLI turns into one line, never a RecursionError."""
    with pytest.raises(ValueError) as caught:
        loads_evidence("[" * 100000)
    assert isinstance(caught.value, (NestingTooDeepError, json.JSONDecodeError))


def test_loads_evidence_accepts_nesting_up_to_the_limit():
    depth = MAX_EVIDENCE_DEPTH
    assert loads_evidence("[" * depth + "]" * depth) is not None
    assert loads_evidence('{"a": ' * depth + "1" + "}" * depth) is not None


def _with_member(text: str, member: str, value: str) -> str:
    """``text`` (an answer or an envelope) with ``"member": value`` added as the first member of
    its top-level object."""
    at = text.index("{") + 1
    return text[:at] + f'"{member}": {value}, ' + text[at:]


def _assert_one_invalid_line(out, message: str) -> None:
    assert out.exit_code == 1, out.output
    assert out.exception is None or isinstance(out.exception, SystemExit), out.exception
    assert "Traceback" not in out.output
    assert out.output.strip().splitlines() == [out.output.strip()]
    assert out.output.startswith("invalid: ") and out.output.rstrip().endswith(message)


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_verify_rejects_non_finite_literals(signed, tmp_path, literal):
    """DEC-201: a literal that is not JSON fails as invalid evidence, before the signature."""
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    text = json.dumps(answer, ensure_ascii=False, indent=2)
    path = tmp_path / "answer.json"
    for changed in [
        _with_member(text, "extra", literal),  # top level of the answer
        text.replace('"as_of": ', f'"as_of": {literal}, "was_as_of": ', 1),  # in the envelope
    ]:
        path.write_text(changed, encoding="utf-8")
        out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
        _assert_one_invalid_line(out, f"evidence JSON has a non-finite number: {literal}")

    evidence = tmp_path / "answer-evidence.json"
    evidence.write_text(
        _with_member(json.dumps(answer["evidence"], indent=2), "extra", literal), encoding="utf-8"
    )
    csv = tmp_path / "answer.csv"
    csv.write_text("x\n1\n", encoding="utf-8")
    out = runner.invoke(
        app, ["verify", str(csv), "--evidence", str(evidence), "--public-key", str(public)]
    )
    _assert_one_invalid_line(out, f"evidence JSON has a non-finite number: {literal}")


@pytest.mark.parametrize("literal", ["1e400", "-1e400"])
def test_verify_rejects_overflowing_numbers(signed, tmp_path, literal):
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    path = tmp_path / "answer.json"
    path.write_text(_with_member(json.dumps(answer, indent=2), "extra", literal), encoding="utf-8")
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
    _assert_one_invalid_line(out, f"evidence JSON has a non-finite number: {literal}")


@pytest.mark.parametrize("literal", ["1e400", "-1e400"])
def test_overflowing_number_does_not_pass_for_a_signed_null(signed, tmp_path, keys, literal):
    """Regression (security review of DEC-201): an envelope signed with `"as_of": null` kept a
    valid signature when the null was replaced by 1e400, because the number read as infinity
    and the canonical JSON writes infinity as null."""
    service, public = signed
    answer = json.loads(json.dumps(service.query(REQUEST, Principal(channel="cli"))))
    evidence = answer["evidence"]
    del evidence["signature"]
    evidence["as_of"] = None
    answer["evidence"] = EvidenceSigner(keys[2]).sign(evidence)
    text = json.dumps(answer, indent=2)
    assert text.count('"as_of": null') == 1
    path = tmp_path / "answer.json"
    path.write_text(text, encoding="utf-8")
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
    assert out.exit_code == 0, out.output  # the signed null verifies

    path.write_text(text.replace('"as_of": null', f'"as_of": {literal}'), encoding="utf-8")
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
    _assert_one_invalid_line(out, f"evidence JSON has a non-finite number: {literal}")
    assert "signature valid" not in out.output


@pytest.mark.parametrize(
    "text",
    [
        '{"a": ' * 100000 + "1" + "}" * 100000,
        '{"evidence": {"result": {}}, "rows": '
        + "[" * MAX_EVIDENCE_DEPTH
        + "]" * MAX_EVIDENCE_DEPTH
        + "}",
    ],
    ids=["objects", "past-limit"],
)
def test_verify_rejects_deep_nesting(signed, tmp_path, text):
    _, public = signed
    path = tmp_path / "deep.json"
    path.write_text(text, encoding="utf-8")
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
    _assert_one_invalid_line(out, "evidence JSON is nested too deeply")
    evidence = tmp_path / "deep-evidence.json"
    evidence.write_text(text, encoding="utf-8")
    csv = tmp_path / "answer.csv"
    csv.write_text("x\n1\n", encoding="utf-8")
    out = runner.invoke(
        app, ["verify", str(csv), "--evidence", str(evidence), "--public-key", str(public)]
    )
    _assert_one_invalid_line(out, "evidence JSON is nested too deeply")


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
    assert out.exit_code == 3, out.output
    assert "signature valid" in out.output
    assert "rows NOT verified: the file has no rows" in out.output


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
    # Without `order_by` the database may return the rows in any order.
    assert sorted(map(json.dumps, signed_answer["rows"])) == sorted(map(json.dumps, plain["rows"]))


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


def test_jsonable_converts_only_non_finite_numbers_inside_containers():
    """DEC-201: inside a list or struct only NaN and infinity change (to null); a nested
    decimal or timestamp is left as it is, since `result_hash` hashes it as its `str()` text."""
    import datetime as dt
    import decimal

    from cosmos_semantic.service import jsonable

    value = [float("-inf"), (float("nan"), 1.5), {"x": float("inf"), "y": [2.0]}]
    assert jsonable(value) == [None, [None, 1.5], {"x": None, "y": [2.0]}]
    nested = [
        decimal.Decimal("23.66"),
        dt.datetime(2024, 12, 8, 15, 18),
        b"ab",
        {"d": dt.date(2024, 1, 2), "b": b"\x00"},
    ]
    converted = jsonable(nested)
    assert converted == nested
    assert type(converted[0]) is decimal.Decimal and type(converted[2]) is bytes
    assert jsonable({float("nan"): 1}) == {"NaN": 1}
    # Top-level values convert as before.
    assert jsonable(float("nan")) is None and jsonable(1.5) == 1.5
    assert jsonable(decimal.Decimal("23.66")) == 23.66
    assert jsonable(dt.datetime(2024, 12, 8, 15, 18)) == "2024-12-08T15:18:00"


def _answer_with_dimension(tables, tmp_path, monkeypatch, keys, expr, metric, setup=()):
    """A signed answer by `metric` and a dimension ``extra`` with SQL ``expr`` added to a copy of
    the example model, on its own DuckDB after running the ``setup`` statements; and the path of
    the public key."""
    import shutil

    from cosmos_semantic import demo_data
    from cosmos_semantic.compiler import compile_project
    from cosmos_semantic.connectors import connect
    from cosmos_semantic.loader import load_project

    from .conftest import EXAMPLE

    model = tmp_path / "semantic"
    shutil.copytree(EXAMPLE, model)
    sales = model / "sales.yml"
    text = sales.read_text(encoding="utf-8")
    status = "      - name: status\n        type: categorical\n"
    assert status in text
    added = f"      - name: extra\n        type: categorical\n        expr: {json.dumps(expr)}\n"
    sales.write_text(text.replace(status, status + added, 1), encoding="utf-8")
    graph = compile_project(load_project(model))
    connector = connect(DataSourceConfig(type="duckdb"))
    private_pem, public_pem, _ = keys
    monkeypatch.setenv("COSMOS_EVIDENCE_SIGNING_KEY", private_pem)
    monkeypatch.delenv("COSMOS_EVIDENCE_KEY_ID", raising=False)
    try:
        demo_data.load(connector, tables)
        for statement in setup:
            connector._con.execute(statement)
        service = _service(graph, connector, tmp_path)
        request = QueryRequest(metrics=[metric], dimensions=["orders.extra"])
        answer = service.query(request, Principal(channel="cli"))
    finally:
        connector.close()
    public = tmp_path / "key.pub"
    public.write_bytes(public_pem)
    return answer, public


def _verify_json_output(tmp_path, answer, public):
    """`verify` on ``answer`` written as `cosmos query --json` writes it."""
    from cosmos_semantic.cli import _json_text

    text = _json_text(answer)
    assert "Infinity" not in text and "NaN" not in text
    loads_evidence(text)
    path = tmp_path / "answer.json"
    path.write_text(text, encoding="utf-8")
    return runner.invoke(app, ["verify", str(path), "--public-key", str(public)])


def test_list_dimension_with_non_finite_values_is_not_rejected(tables, tmp_path, monkeypatch, keys):
    """DEC-201: a list-valued dimension holding -inf or NaN is written with null for them, as a
    top-level value is, so the `--json` answer is strict JSON that `verify` reads: it reports
    the rows as not verified (exit 3, nulls may stand for non-finite values), never `invalid:`.
    The signed `result.hash` is computed from the database's values, not the written ones."""
    low = "(select min(order_id) from public.orders)"
    setup = [
        "alter table public.orders alter amount type double",
        f"update public.orders set amount = '-inf'::double where order_id = {low}",
        f"update public.orders set amount = 'nan'::double where order_id = {low} + 1",
    ]
    answer, public = _answer_with_dimension(
        tables, tmp_path, monkeypatch, keys, "[amount]", "order_count", setup
    )
    values = [row["orders__extra"] for row in answer["rows"]]
    assert values.count([None]) == 2  # -inf and NaN
    assert all(isinstance(v, list) and len(v) == 1 for v in values)
    out = _verify_json_output(tmp_path, answer, public)
    assert out.exit_code == 3, out.output
    assert "signature valid" in out.output and "contain nulls" in out.output
    assert "invalid:" not in out.output


@pytest.mark.parametrize(
    "expr",
    [
        "[CAST(amount AS DECIMAL(10,2))]",
        "[ordered_at]",
        "{'a': CAST(amount AS DECIMAL(10,2)), 'd': CAST(ordered_at AS DATE)}",
    ],
    ids=["decimal-list", "timestamp-list", "decimal-date-struct"],
)
def test_nested_decimals_and_dates_still_verify(tables, tmp_path, monkeypatch, keys, expr):
    """Regression (DEC-201 review): a list or struct value holding a decimal, a timestamp or a
    date is written as before, so an untouched `--json` answer still verifies (exit 0)."""
    answer, public = _answer_with_dimension(tables, tmp_path, monkeypatch, keys, expr, "revenue")
    out = _verify_json_output(tmp_path, answer, public)
    assert out.exit_code == 0, out.output
    assert "result_hash matches" in out.output


def test_json_output_writes_non_finite_numbers_as_null():
    import datetime as dt
    import decimal

    from cosmos_semantic.cli import _json_text

    text = _json_text({"a": float("inf"), "b": [float("nan"), 1.5], "c": {"d": float("-inf")}})
    assert json.loads(text) == {"a": None, "b": [None, 1.5], "c": {"d": None}}
    # Anything else is written as before (`default=str`).
    nested = {"x": [decimal.Decimal("23.66"), dt.datetime(2024, 12, 8, 15, 18)]}
    assert json.loads(_json_text(nested)) == {"x": ["23.66", "2024-12-08 15:18:00"]}
    # A non-finite dict key is written as its text, as before, rather than failing.
    assert json.loads(_json_text({"k": {float("nan"): 1, float("-inf"): 2}})) == {
        "k": {"NaN": 1, "-Infinity": 2}
    }


def test_a_long_overflowing_number_is_quoted_in_part(signed, tmp_path):
    """The rejected number comes from the file: the message quotes at most 40 characters."""
    _, public = signed
    literal = "1" + "0" * 100_000 + ".0"
    with pytest.raises(NonFiniteNumberError) as caught:
        loads_evidence(f'{{"a": {literal}}}')
    assert caught.value.literal == literal
    assert str(caught.value) == f"evidence JSON has a non-finite number: {literal[:40]}…"
    path = tmp_path / "long.json"
    path.write_text(f'{{"a": {literal}}}', encoding="utf-8")
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
    assert out.exit_code == 1, out.output
    assert len(out.output) < 300 + len(str(path))
    assert out.output.rstrip().endswith(f"{literal[:40]}…")


def test_verify_answers_deep_unclosed_input_in_one_line(signed, tmp_path):
    """Deep and unclosed input is refused with one line and no traceback on every Python: as
    nested too deeply (exit 1) where json hits the recursion limit first, or as unreadable JSON
    (exit 2) where json reports the missing end first (Python 3.14)."""
    _, public = signed
    path = tmp_path / "deep.json"
    path.write_text("[" * 100000, encoding="utf-8")
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(public)])
    assert out.exception is None or isinstance(out.exception, SystemExit), out.exception
    assert "Traceback" not in out.output
    assert out.output.strip().splitlines() == [out.output.strip()]
    if out.exit_code == 1:
        assert out.output.rstrip().endswith("evidence JSON is nested too deeply")
    else:
        assert out.exit_code == 2, out.output
        assert "as JSON" in out.output
