"""DEC-115: `cosmos verify answer.csv --evidence evidence.json` recomputes the signed
`result.hash` from the CSV the console downloads (DEC-94): UTF-8 with a BOM, RFC 4180, member
labels in the header, null as an empty cell and the formula guard on risky text. The CSV
carries no types, so each column is read back in the ways its cells allow; a change fails
(exit 1), a cut CSV is not verified (exit 3), and so is a mismatch the CSV cannot settle
(exit 3), such as an empty cell that may have been a NaN."""

from __future__ import annotations

import datetime as dt
import decimal
import json
import math
import shutil
import subprocess
from pathlib import Path

import pyarrow as pa
import pytest
from typer.testing import CliRunner

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from cosmos_semantic.cli import app  # noqa: E402
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig  # noqa: E402
from cosmos_semantic.engine import Engine  # noqa: E402
from cosmos_semantic.evidence import (  # noqa: E402
    EvidenceSigner,
    formula_guarded,
    result_hash,
    unguard_formula,
)
from cosmos_semantic.planner import Principal, QueryRequest  # noqa: E402
from cosmos_semantic.service import SemanticService, jsonable  # noqa: E402

runner = CliRunner()
USER = {"region": "Midwest"}  # the example row filter on customers needs it
DOWNLOAD_TS = Path(__file__).resolve().parents[1] / "console" / "lib" / "download.ts"
REQUEST = QueryRequest(
    metrics=["revenue", "order_count"],
    dimensions=["orders.ordered_at__month", "orders.status"],
)
# Every type the example model returns: timestamps by grain, text, booleans, numbers as a
# dimension, integer counts, decimal sums, averages and ratios, nulls of a missing period.
REQUESTS = [
    REQUEST,
    QueryRequest(
        metrics=["average_order_value", "discount_rate", "buyers"],
        dimensions=["orders.has_discount", "customers.region"],
    ),
    QueryRequest(
        metrics=["paid_value", "payment_count"],
        dimensions=["payments.installments", "payments.method", "payments.paid_at__day"],
    ),
    QueryRequest(
        metrics=["avg_quantity", "items_sold", "smallest_order", "max_order_value"],
        dimensions=["orders.ordered_at__week"],
    ),
    QueryRequest(
        metrics=["revenue_mom_growth", "net_revenue"], dimensions=["orders.ordered_at__month"]
    ),
    QueryRequest(
        metrics=["customer_count"], dimensions=["customers.segment", "customers.created_at__year"]
    ),
]


@pytest.fixture
def keys(tmp_path):
    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = tmp_path / "key.pub"
    public.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return private_pem, public, key


@pytest.fixture
def service(graph, duckdb_connector, tmp_path, monkeypatch, keys):
    monkeypatch.setenv("COSMOS_EVIDENCE_SIGNING_KEY", keys[0])
    monkeypatch.delenv("COSMOS_EVIDENCE_KEY_ID", raising=False)
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    return SemanticService(engine, audit_path=tmp_path / "audit.jsonl")


# -- the console's CSV, as console/lib/download.ts writes it -------------------------------


def _js_number(value: float | int) -> str:
    """`String(number)` for the values that matter here: a whole float has no `.0`."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    return repr(value)


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return _js_number(value)
    text = json.dumps(value) if isinstance(value, dict | list) else str(value)
    return _field(f"'{text}" if formula_guarded(text) else text)


def _field(text: str) -> str:
    return '"' + text.replace('"', '""') + '"' if any(c in text for c in '",\r\n') else text


def console_csv(answer: dict) -> str:
    """`toCsv(result.columns.map(c => ({name: c.name, label: c.member})), result.rows)`."""
    columns = answer["columns"]
    lines = [",".join(_cell(c["member"]) for c in columns)]
    lines += [",".join(_cell(row[c["name"]]) for c in columns) for row in answer["rows"]]
    return "﻿" + "\r\n".join(lines) + "\r\n"


def _answer(service, request=REQUEST) -> dict:
    return json.loads(json.dumps(service.query(request, Principal(channel="console", user=USER))))


def _verify(tmp_path, csv_text: str, evidence: dict, public: Path):
    path, ev = tmp_path / "answer.csv", tmp_path / "answer-evidence.json"
    path.write_bytes(csv_text.encode("utf-8"))
    ev.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    args = ["verify", str(path), "--evidence", str(ev), "--public-key", str(public)]
    return runner.invoke(app, args)


# -- answers of the example model ------------------------------------------------------------


@pytest.mark.parametrize("request_", REQUESTS, ids=lambda r: "+".join(r.metrics))
def test_console_csv_of_every_example_type_verifies(service, keys, tmp_path, request_):
    answer = _answer(service, request_)
    assert answer["row_count"] > 0
    out = _verify(tmp_path, console_csv(answer), answer["evidence"], keys[1])
    assert out.exit_code == 0, out.output
    assert f"result_hash matches the {answer['row_count']} rows of the CSV" in out.output


def test_the_csv_written_by_the_console_code_verifies(service, keys, tmp_path):
    """The real `toCsv` of console/lib/download.ts, run with Node."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    answer = _answer(service)
    script = (
        'import { readFileSync } from "node:fs"; import { pathToFileURL } from "node:url";'
        "const h = await import(pathToFileURL(process.argv[1]).href);"
        'const a = JSON.parse(readFileSync(0, "utf8"));'
        "process.stdout.write(h.toCsv(a.columns.map((c) => ({ name: c.name, label: c.member }))"
        ", a.rows));"
    )
    done = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e"]
        + [script, str(DOWNLOAD_TS)],
        input=json.dumps(answer).encode("utf-8"),
        capture_output=True,
    )
    if done.returncode != 0:
        pytest.skip("this node cannot run a TypeScript file (needs Node 22.6 or later)")
    text = done.stdout.decode("utf-8")
    assert text == console_csv(answer)
    out = _verify(tmp_path, text, answer["evidence"], keys[1])
    assert out.exit_code == 0, out.output


def test_the_evidence_may_be_the_whole_json_answer(service, keys, tmp_path):
    answer = _answer(service)
    out = _verify(tmp_path, console_csv(answer), answer, keys[1])
    assert out.exit_code == 0, out.output


def test_rows_in_another_order_and_without_bom_verify(service, keys, tmp_path):
    answer = _answer(service)
    answer["rows"].reverse()
    out = _verify(tmp_path, console_csv(answer).lstrip("﻿"), answer["evidence"], keys[1])
    assert out.exit_code == 0, out.output


def test_an_edited_cell_fails(service, keys, tmp_path):
    answer = _answer(service)
    answer["rows"][0]["revenue"] += 1
    out = _verify(tmp_path, console_csv(answer), answer["evidence"], keys[1])
    assert out.exit_code == 1, out.output
    assert "signature valid" in out.output
    assert "invalid: the CSV does not match the signed result_hash" in out.output
    assert "a value was changed" in out.output


def test_an_edited_text_cell_fails(service, keys, tmp_path):
    answer = _answer(service)
    answer["rows"][0]["orders__status"] = "refunded"
    out = _verify(tmp_path, console_csv(answer), answer["evidence"], keys[1])
    assert out.exit_code == 1, out.output


def test_a_dropped_row_is_not_verified(service, keys, tmp_path):
    """A CSV cut at the explorer's row limit, or with rows removed: exit 3, as for JSON."""
    answer = _answer(service)
    answer["rows"].pop()
    out = _verify(tmp_path, console_csv(answer), answer["evidence"], keys[1])
    assert out.exit_code == 3, out.output
    assert "rows NOT verified" in out.output
    assert f"{answer['row_count'] - 1} of the {answer['row_count']} signed rows" in out.output


@pytest.mark.parametrize(
    "reshape",
    [
        lambda a: a["rows"].append(dict(a["rows"][0])),  # a duplicated row
        lambda a: a["columns"].pop(),  # a removed column
        lambda a: a["columns"][0].update(member="orders.ordered_at__year"),  # a renamed header
    ],
)
def test_extra_rows_or_other_columns_fail(service, keys, tmp_path, reshape):
    answer = _answer(service)
    reshape(answer)
    out = _verify(tmp_path, console_csv(answer), answer["evidence"], keys[1])
    assert out.exit_code == 1, out.output
    assert "invalid" in out.output


def test_a_wrong_key_fails(service, tmp_path):
    answer = _answer(service)
    other = tmp_path / "other.pub"
    other.write_bytes(
        Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    out = _verify(tmp_path, console_csv(answer), answer["evidence"], other)
    assert out.exit_code == 1 and "another key" in out.output


def test_unreadable_inputs_exit_2(service, keys, tmp_path):
    answer = _answer(service)
    path = tmp_path / "answer.csv"
    path.write_text(console_csv(answer), encoding="utf-8")
    out = runner.invoke(app, ["verify", str(path), "--public-key", str(keys[1])])
    assert out.exit_code == 2 and "--evidence" in out.output
    out = _verify(tmp_path, 'a,"b\n', answer["evidence"], keys[1])
    assert out.exit_code == 2 and "cannot read" in out.output
    path.write_bytes(b"\xff\xfe")
    ev = tmp_path / "answer-evidence.json"
    args = ["verify", str(path), "--evidence", str(ev), "--public-key", str(keys[1])]
    assert runner.invoke(app, args).exit_code == 2


# -- values the example data does not produce, in a signed envelope built here ------------


def _signed(keys, table: pa.Table, types: dict[str, str] | None = None) -> tuple[dict, dict]:
    """An answer of ``table`` with a signed envelope, as the service builds both: the rows
    through `jsonable` and JSON, `result` from the table, `dimensions` with ``types``."""
    types = types or {}
    envelope = {
        "query_id": "q_test",
        "dimensions": [
            {"member": f"m.{name}", "column": name, "type": kind} for name, kind in types.items()
        ],
        "result": {
            "row_count": table.num_rows,
            "columns": table.column_names,
            "hash": result_hash(table),
        },
    }
    answer = {
        "columns": [
            {"name": c, "member": f"m.{c}" if c in types else c} for c in table.column_names
        ],
        "rows": [{k: jsonable(v) for k, v in r.items()} for r in table.to_pylist()],
    }
    answer = json.loads(json.dumps(answer))
    return answer, EvidenceSigner(keys[2]).sign(envelope)


def test_formula_guard_is_undone_exactly():
    for text in ["=SUM(A1)", "+1 extra", "-x", "@me", "\tTab", "\rcr", "\nlf"]:
        assert formula_guarded(text)
        assert unguard_formula("'" + text) == text
    for text in ["-3.5", "1e-7", "-.5", "plain", "'quoted", "", "a=b"]:
        assert not formula_guarded(text)
        assert unguard_formula(text) == text


def test_guarded_text_and_other_types_round_trip(keys, tmp_path):
    utc = dt.UTC
    table = pa.table(
        {
            "label": [
                "=SUM(A1)",
                "-x",
                "@me",
                "\tTab",
                "-3.5",
                'say "hi", ok',
                "line\r\nbreak",
                "ação",
            ],
            "flag": [True, False, None, True, False, True, False, True],
            "day": [dt.date(2024, 1, d) for d in range(1, 9)],
            "at": [dt.datetime(2024, 2, d, 10, 30, tzinfo=utc) for d in range(1, 9)],
            "amount": pa.array(
                [
                    decimal.Decimal(v)
                    for v in ["12.50", "3", "-0.01", "1e3", "7", "8.125", "0", "1"]
                ],
                type=pa.decimal128(12, 3),
            ),
            "ratio": [0.1 + 0.2, 1e-7, 2.0, -1.5, 1e20, 123456.789, 0.0, 1 / 3],
            "big": [2**60, -(2**40), 0, 1, 2, 3, 4, 5],
            "note": ["", "a", "b", "c", "d", "e", "f", "g"],  # one empty text: tried both ways
            "missing": [None, "a", "b", "c", "d", "e", "f", "g"],  # one null
        }
    )
    types = {
        "label": "categorical",
        "flag": "boolean",
        "day": "time",
        "at": "time",
        "note": "categorical",
        "missing": "categorical",
    }
    answer, evidence = _signed(keys, table, types)
    out = _verify(tmp_path, console_csv(answer), evidence, keys[1])
    assert out.exit_code == 0, out.output


def test_an_edited_guarded_cell_fails(keys, tmp_path):
    answer, evidence = _signed(
        keys, pa.table({"label": ["=SUM(A1)", "plain", "-3.5"]}), {"label": "categorical"}
    )
    text = console_csv(answer)
    assert "'=SUM(A1)" in text and "'-3.5" not in text
    assert _verify(tmp_path, text, evidence, keys[1]).exit_code == 0
    answer["rows"][0]["label"] = "=SUM(A2)"
    out = _verify(tmp_path, console_csv(answer), evidence, keys[1])
    assert out.exit_code == 1, out.output


def test_whole_floats_and_integers_are_told_apart(keys, tmp_path):
    table = pa.table({"f": [1.0, 2.0, 3.0], "i": [1, 2, 3]})
    answer, evidence = _signed(keys, table)
    text = console_csv(answer)
    assert "\r\n1,1\r\n" in text  # the console writes 1.0 as 1
    assert _verify(tmp_path, text, evidence, keys[1]).exit_code == 0


@pytest.mark.parametrize("missing", [math.nan, math.inf, -math.inf])
def test_a_non_finite_number_is_not_verified(keys, tmp_path, missing):
    """The server hashes NaN and infinity; the console writes them as empty cells."""
    answer, evidence = _signed(keys, pa.table({"revenue": [1.5, missing, 2.5]}))
    out = _verify(tmp_path, console_csv(answer), evidence, keys[1])
    assert out.exit_code == 3, out.output
    assert "rows NOT verified" in out.output and "NaN or infinity" in out.output


def test_nulls_mixed_with_empty_text_are_not_verified(keys, tmp_path):
    """Null and empty text are both an empty cell: with both in a column, no single reading
    matches, and the CSV cannot tell which cell was which."""
    table = pa.table({"name": [None, "", "", "x"]})
    answer, evidence = _signed(keys, table, {"name": "categorical"})
    out = _verify(tmp_path, console_csv(answer), evidence, keys[1])
    assert out.exit_code == 3, out.output
    assert "null or empty text" in out.output


def test_quoted_text_that_looks_guarded_is_not_verified(keys, tmp_path):
    """`'=x` was written as it is (it starts with a quote), as `=x` is once guarded."""
    table = pa.table({"name": ["'=x", "=y", "-z"]})
    answer, evidence = _signed(keys, table, {"name": "categorical"})
    out = _verify(tmp_path, console_csv(answer), evidence, keys[1])
    assert out.exit_code == 3, out.output
    assert "formula guard" in out.output


def test_integers_rounded_by_javascript_are_not_verified(keys, tmp_path):
    table = pa.table({"big": [2**60 + 1, 5]})
    answer, evidence = _signed(keys, table)
    answer["rows"][0]["big"] = float(2**60 + 1)  # what JSON.parse in the browser keeps
    out = _verify(tmp_path, console_csv(answer), evidence, keys[1])
    assert out.exit_code == 3, out.output
    assert "2^53" in out.output
