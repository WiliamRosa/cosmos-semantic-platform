"""DEC-94: the explorer downloads an answer as CSV and its evidence as JSON.

The files are built in the browser by the pure helpers in ``console/lib/download.ts``. The
repository has no JavaScript test runner, so these tests run that file as it is with Node
(``--experimental-strip-types``), and are skipped when Node is missing or too old to strip
types. The CSV must be read back by a standard CSV parser to the same values, and no text
cell may start a spreadsheet formula."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

DOWNLOAD_TS = Path(__file__).resolve().parents[1] / "console" / "lib" / "download.ts"

# Reads a list of [function, args] calls on stdin and prints their results as JSON.
DRIVER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const helpers = await import(pathToFileURL(process.argv[1]).href);
const calls = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => helpers[fn](...args))));
"""


def _run(node: str, calls: list) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            node,
            "--experimental-strip-types",
            "--no-warnings",
            "--input-type=module",
            "-e",
            DRIVER,
            str(DOWNLOAD_TS),
        ],
        input=json.dumps(calls),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


@pytest.fixture(scope="module")
def node() -> str:
    found = shutil.which("node")
    if found is None:
        pytest.skip("node is not installed")
    if _run(found, []).returncode != 0:
        pytest.skip("this node cannot run a TypeScript file (needs Node 22.6 or later)")
    return found


@pytest.fixture
def call(node):
    def _call(*calls: tuple[str, list]) -> list:
        done = _run(node, [list(c) for c in calls])
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    return _call


COLUMNS = [
    {"name": "orders__status", "label": "orders.status"},
    {"name": "revenue", "label": "revenue"},
]


@pytest.fixture
def to_csv(call):
    def _csv(rows: list[dict], columns: list[dict] = COLUMNS) -> str:
        return call(("toCsv", [columns, rows]))[0]

    return _csv


def test_csv_has_bom_header_and_crlf_rows(to_csv):
    text = to_csv([{"orders__status": "completed", "revenue": 1234.5}])
    assert text.startswith("\ufeff")
    assert text == "\ufefforders.status,revenue\r\ncompleted,1234.5\r\n"


def test_csv_quotes_commas_quotes_and_line_breaks_and_reads_back(to_csv):
    values = ["São Paulo, SP", 'say "hi"', "two\nlines", "cr\ronly", "plain"]
    rows = [{"orders__status": v, "revenue": i} for i, v in enumerate(values)]
    text = to_csv(rows)
    assert '"São Paulo, SP"' in text
    assert '"say ""hi"""' in text
    parsed = list(csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline="")))
    assert parsed[0] == ["orders.status", "revenue"]
    assert [r[0] for r in parsed[1:]] == values
    assert [r[1] for r in parsed[1:]] == [str(i) for i in range(len(values))]


def test_csv_neutralizes_formulas_but_keeps_negative_numbers(to_csv):
    dangerous = [
        '=HYPERLINK("http://x")',
        "+1+1",
        "-1+cmd|' /C calc'!A0",
        "@SUM(A1)",
        "\tx",
        "\rx",
        "\nx",
        "-",
    ]
    rows = [{"orders__status": v, "revenue": -42.5} for v in dangerous]
    rows.append({"orders__status": "-12.5", "revenue": -3})
    rows.append({"orders__status": "1e-7", "revenue": 0})
    parsed = list(csv.reader(io.StringIO(to_csv(rows).removeprefix("\ufeff"), newline="")))[1:]
    for (cell, number), value in zip(parsed, dangerous, strict=False):
        assert cell == "'" + value
        assert number == "-42.5"
    # A number, or text that is a plain number, is not a formula: written as it is.
    assert parsed[-2] == ["-12.5", "-3"]
    assert parsed[-1] == ["1e-7", "0"]


def test_csv_cells_for_other_types(to_csv):
    rows = [
        {"orders__status": None, "revenue": None},
        {"orders__status": True, "revenue": False},
        {"orders__status": {"a": 1}, "revenue": [1, 2]},
        {"revenue": 0.1},
    ]
    parsed = list(csv.reader(io.StringIO(to_csv(rows).removeprefix("\ufeff"), newline="")))[1:]
    assert parsed == [["", ""], ["true", "false"], ['{"a":1}', "[1,2]"], ["", "0.1"]]


def test_csv_header_is_neutralized_too(to_csv):
    text = to_csv([], [{"name": "x", "label": "=cmd"}])
    assert text == "\ufeff'=cmd\r\n"


def test_file_names_are_sanitized(call):
    names = call(
        ("downloadName", [["revenue"], "q_123", "csv"]),
        ("downloadName", [["revenue", "order_count"], "q_123", "json", "evidence"]),
        ("downloadName", [["../../etc/passwd"], "a/b\\c:d*e?f", "csv"]),
        ("downloadName", [["receita líquida"], None, "csv"]),
        ("downloadName", [[], "", "json", "evidence"]),
        ("downloadName", [["x" * 200], "q", "csv"]),
    )
    assert names[0] == "cosmos-revenue-q_123.csv"
    assert names[1] == "cosmos-revenue-order_count-q_123-evidence.json"
    assert names[2] == "cosmos-etc-passwd-a-b-c-d-e-f.csv"
    assert names[3] == "cosmos-receita-liquida.csv"
    assert names[4] == "cosmos-evidence.json"
    assert names[5] == f"cosmos-{'x' * 60}-q.csv"
    for name in names:
        assert "/" not in name and "\\" not in name and ".." not in name


def test_evidence_json_is_the_envelope_pretty_printed(call):
    envelope = {
        "query_id": "q_1",
        "sql": {"text": "SELECT 1", "hash": "abc"},
        "policies": {
            "row_filters": [{"model": "orders", "name": "region", "filter": "region = 'South'"}]
        },
        "caveats": ["Data as of São Paulo time."],
        "as_of": "2026-12-01",
    }
    text = call(("evidenceJson", [envelope]))[0]
    assert json.loads(text) == envelope
    assert text.startswith('{\n  "query_id": "q_1"')
