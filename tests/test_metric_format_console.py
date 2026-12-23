"""DEC-162: the console renders metric values with their declared format.

Runs ``console/lib/format.ts`` as it is with Node (as ``tests/test_console_why.py`` does), and
is skipped when Node is missing or too old. The helpers only change how a number reads; a
metric without a format reads as before (up to two decimals)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

FORMAT_TS = Path(__file__).resolve().parents[1] / "console" / "lib" / "format.ts"

DRIVER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const module = await import(pathToFileURL(process.argv[1]).href);
const calls = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => module[fn](...args))));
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
            str(FORMAT_TS),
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
    def _call(fn: str, *args):
        done = _run(node, [[fn, list(args)]])
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)[0]

    return _call


def _plain(text: str) -> str:
    # Intl separates a currency symbol with a no-break space; compare with plain spaces.
    return text.replace("\u00a0", " ").replace("\u202f", " ")


@pytest.mark.parametrize(
    ("value", "fmt", "locale", "expected"),
    [
        (1234.5, {"type": "currency", "currency": "BRL", "decimals": 2}, "pt-BR", "R$ 1.234,50"),
        (1234.5, {"type": "currency", "currency": "USD", "decimals": 2}, "en-US", "$1,234.50"),
        (1234.5, {"type": "currency", "currency": "USD"}, "en-US", "$1,234.50"),
        (1234.5, {"type": "currency", "currency": "JPY"}, "en-US", "¥1,235"),
        (0.1234, {"type": "percent", "decimals": 1}, "en-US", "12.3%"),
        (0.1234, {"type": "percent", "decimals": 1}, "pt-BR", "12,3%"),
        (0.25, {"type": "percent"}, "en-US", "25%"),
        (1234.567, {"type": "number", "decimals": 1}, "en-US", "1,234.6"),
        (1234.5, {"type": "number", "decimals": 3}, "en-US", "1,234.500"),
        (1234.567, {"type": "integer"}, "en-US", "1,235"),
        (1234.567, None, "en-US", "1,234.57"),
        (None, {"type": "currency", "currency": "BRL"}, "pt-BR", "—"),
    ],
)
def test_values_render_with_their_format(call, value, fmt, locale, expected):
    assert _plain(call("formatMetricValue", value, fmt, locale)) == expected


def test_formats_are_described_for_the_catalog(call):
    fmt = {"type": "currency", "currency": "BRL", "decimals": 2}
    assert call("describeFormat", fmt) == "currency BRL · 2 decimals"
    assert call("describeFormat", {"type": "percent", "decimals": 1}) == "percent · 1 decimal"
    assert call("describeFormat", {"type": "integer"}) == "integer"
    assert call("describeFormat", None) == ""
