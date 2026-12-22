"""DEC-113: the server's CSV helpers apply the console download's rules (DEC-94).

The rules are pinned here, and, when Node can run ``console/lib/download.ts`` as it is, the
same inputs go through both sides and must give the same text."""

from __future__ import annotations

import json

import pytest

import cosmos_semantic.csv_export as _csv_export
from cosmos_semantic.csv_export import (
    answer_csv,
    csv_cell,
    evidence_headers,
    js_number,
    neutralize_formula,
    to_csv,
    wants_csv,
)
from tests.test_console_download import _run, node  # noqa: F401 (the `node` fixture)

COLUMNS = [("orders__status", "orders.status"), ("revenue", "revenue")]


def test_bom_header_and_crlf_rows():
    text = to_csv(COLUMNS, [{"orders__status": "completed", "revenue": 1234.5}])
    assert text == "﻿orders.status,revenue\r\ncompleted,1234.5\r\n"


@pytest.mark.parametrize("lead", ["=", "+", "-", "@", "\t", "\r", "\n"])
def test_formula_guard_rules(lead):
    assert neutralize_formula(f"{lead}x") == f"'{lead}x"


@pytest.mark.parametrize("text", ["-12.5", "-3", "1e-7", "-.5", "plain", "a=b", " =x", ""])
def test_formula_guard_leaves_numbers_and_plain_text(text):
    assert neutralize_formula(text) == text


def test_cells_of_each_type():
    assert csv_cell(None) == ""
    assert csv_cell(True) == "true" and csv_cell(False) == "false"
    assert csv_cell(-3) == "-3" and csv_cell(2**60) == str(2**60)
    assert csv_cell({"a": 1}) == '"{""a"":1}"'
    assert csv_cell([1, 2]) == '"[1,2]"'
    assert csv_cell(float("nan")) == "NaN" and csv_cell(float("-inf")) == "'-Infinity"
    assert csv_cell("=1") == "'=1" and csv_cell("a,b") == '"a,b"'


@pytest.mark.parametrize(
    "value, text",
    [
        (1234.0, "1234"),
        (0.1, "0.1"),
        (-42.5, "-42.5"),
        (1e-7, "1e-7"),
        (0.000001, "0.000001"),
        (1e21, "1e+21"),
        (123456789012345680000.0, "123456789012345680000"),
        (1.5e-10, "1.5e-10"),
        (-0.0, "0"),
    ],
)
def test_numbers_are_written_as_javascript_writes_them(value, text):
    assert js_number(value) == text


def test_header_is_neutralized_too():
    assert to_csv([("x", "=cmd")], []) == "﻿'=cmd\r\n"


def test_answer_csv_and_evidence_headers():
    answer = {
        "columns": [{"name": "revenue", "kind": "metric", "member": "revenue"}],
        "rows": [{"revenue": 1.0}],
        "truncated": True,
        "evidence": {"query_id": "q_1", "sql": {"hash": "s"}, "result": {"hash": "r"}},
    }
    assert answer_csv(answer) == "﻿revenue\r\n1\r\n"
    assert evidence_headers(answer) == {
        "X-Cosmos-Query-Id": "q_1",
        "X-Cosmos-Sql-Hash": "s",
        "X-Cosmos-Result-Hash": "r",
        "X-Cosmos-Truncated": "true",
    }
    assert "X-Cosmos-Truncated" not in evidence_headers({**answer, "truncated": False})


def test_wants_csv():
    assert wants_csv("text/csv") and wants_csv("TEXT/CSV;q=0.9, application/json;q=0.5")
    assert not wants_csv(None) and not wants_csv("*/*") and not wants_csv("text/csv;q=x")


PARITY_TEXTS = [
    "completed",
    "São Paulo, SP",
    'say "hi"',
    "two\nlines",
    "cr\ronly",
    '=HYPERLINK("http://x")',
    "+1+1",
    "-1+cmd|' /C calc'!A0",
    "@SUM(A1)",
    "\tx",
    "\rx",
    "\nx",
    "-",
    "-12.5",
    "1e-7",
    "",
]
PARITY_VALUES = [None, True, False, 0, -3, 1234.5, -42.5, 0.1, 1e-7, 1e21, 2.5e-12, {"a": 1}]


def test_server_and_console_write_the_same_csv(node):  # noqa: F811
    """Parity with ``console/lib/download.ts``: the same rows give the same text."""
    rows = [{"orders__status": t, "revenue": v} for t in PARITY_TEXTS for v in PARITY_VALUES[:3]]
    rows += [{"orders__status": "x", "revenue": v} for v in PARITY_VALUES]
    columns = [{"name": k, "label": label} for k, label in [*COLUMNS, ("weird", "=label, x")]]
    done = _run(node, [["toCsv", [columns, rows]]])
    assert done.returncode == 0, done.stderr
    console_text = json.loads(done.stdout)[0]
    assert to_csv([(c["name"], c["label"]) for c in columns], rows) == console_text


def test_plain_number_exemption_is_ascii_only():
    # JavaScript's \d is ASCII only; a non-ASCII digit after a minus is guarded, as in the console.
    assert _csv_export._PLAIN_NUMBER.fullmatch("-12.5")
    assert not _csv_export._PLAIN_NUMBER.fullmatch("-٣")
