"""DEC-181: the Explore page shows the latest check's freshness next to an answer.

The pill reads `check_freshness`, which the evidence of `POST /v1/query` carries when a model
the answer reads declares `freshness` (DEC-178). The helper in
``console/app/explore/freshness.ts`` turns it into a status and one tooltip line per model;
like ``tests/test_console_why.py``, these tests run that file as it is with Node and are
skipped when Node is missing or too old. The end-to-end test sends a query through the REST
API as an analyst whose `customers` model filters by `$user.region`: the day the check measured
for `customers` is withheld in the response (DEC-90) and therefore never reaches the pill."""

from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.trust import local_today
from tests.test_evidence_check_freshness import _entry, _graph, _orders, _service, _write_runs

# The runs log carries a fixed timestamp; "today" is frozen to agree with it (DEC-189).
pytestmark = pytest.mark.usefixtures("frozen_today")

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "console" / "app" / "explore" / "freshness.ts"
I18N = ROOT / "console" / "lib" / "i18n.tsx"

DRIVER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[1]).href);
const calls = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(calls.map((args) => mod.freshnessSummary(...args))));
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
            str(HELPER),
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


@pytest.fixture(scope="module")
def declared():
    return _graph()


@pytest.fixture
def summary(node):
    def _summary(block):
        done = _run(node, [[block]])
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)[0]

    return _summary


def _model(**overrides):
    row = {
        "model": "orders",
        "time_dimension": "orders.ordered_at",
        "max_age": "1 day",
        "status": "yes",
        "reason": "fresh_through",
        "checked_at": "2026-12-24T09:00:00+00:00",
        "checked_on": "2026-12-24",
        "data_through": "2026-12-24",
        "age_days": 0,
    }
    return row | overrides


def _block(*models, status="yes", **extra):
    return {
        "status": status,
        "today": "2026-12-24",
        "checked_at": "2026-12-24T09:00:00+00:00",
        "models": list(models),
        "undeclared": [],
        **extra,
    }


@pytest.mark.parametrize("block", [None, _block(status="unknown", reason="freshness_not_declared")])
def test_nothing_is_shown_without_a_declared_model(summary, block):
    assert summary(block) is None


def test_a_fresh_model_names_its_day(summary):
    got = summary(_block(_model()))
    assert got["status"] == "yes"
    assert got["lines"] == [
        {
            "key": "trust.reason.fresh_through",
            "params": {
                "model": "orders",
                "max_age": "1 day",
                "checked_on": "2026-12-24",
                "data_through": "2026-12-24",
                "age_days": "0",
            },
            "status": "yes",
        }
    ]


def test_the_worst_status_is_the_servers(summary):
    stale = _model(
        model="customers", status="no", reason="stale_at_check", data_through="2026-12-01"
    )
    got = summary(_block(_model(), stale, status="no"))
    assert got["status"] == "no"
    assert [line["key"] for line in got["lines"]] == [
        "trust.reason.fresh_through",
        "trust.reason.stale_at_check",
    ]


def test_an_unreadable_runs_log_is_said_first(summary):
    unchecked = _model(
        status="unknown",
        reason="freshness_not_checked",
        checked_at=None,
        checked_on=None,
        data_through=None,
        age_days=None,
    )
    got = summary(_block(unchecked, status="unknown", reason="runs_log_unreadable"))
    assert got["status"] == "unknown"
    assert got["lines"][0] == {"key": "trust.reason.runs_log_unreadable", "params": {}}
    assert got["lines"][1]["key"] == "trust.reason.freshness_not_checked"


def test_a_withheld_day_stays_withheld(summary):
    withheld = _model(model="customers", data_through=None, age_days=None, withheld="row_filters")
    got = summary(_block(withheld))
    (line,) = got["lines"]
    assert line["key"] == "explore.freshness.withheld"
    assert line["params"]["data_through"] == "—"
    assert line["status"] == "yes"


def test_a_withheld_model_gives_its_own_status_and_reason(summary):
    """DEC-192: a withheld model's line carries that model's own status, not the block's, and a
    reason whose wording names no day is that model's own reason. The server withholds only a
    measured day, so the dayless reason it can send withheld is `freshness_check_failed`: a
    check that recorded a day after today (the `age < 0` branch of `judge_freshness`)."""
    failed = _model(
        model="customers",
        status="warn",
        reason="freshness_check_failed",
        data_through=None,
        age_days=None,
        withheld="row_filters",
    )
    stale = _model(
        model="regions",
        status="no",
        reason="stale_at_check",
        data_through=None,
        age_days=None,
        withheld="row_filters",
    )
    got = summary(_block(_model(), failed, stale, status="no"))
    lines = {line["params"]["model"]: line for line in got["lines"]}
    assert lines["customers"]["key"] == "trust.reason.freshness_check_failed"
    assert lines["customers"]["status"] == "warn"
    assert lines["customers"]["params"]["data_through"] == "—"
    assert lines["regions"]["key"] == "explore.freshness.withheld"
    assert lines["regions"]["status"] == "no"
    assert lines["regions"]["params"]["data_through"] == "—"


def test_the_withheld_line_words_the_models_status():
    source = I18N.read_text(encoding="utf-8")
    found = re.findall(r'"explore\.freshness\.withheld":\s*"([^"]*)"', source)
    assert len(found) == 2
    assert all("{status}" in text for text in found)


def test_an_unknown_status_reads_as_unknown(summary):
    assert summary(_block(_model(), status="maybe"))["status"] == "unknown"


def test_every_key_the_pill_uses_exists_in_every_locale():
    """The keys the helper can produce: each reason code `judge_freshness` gives, the unreadable
    runs log and the withheld line, in English and Portuguese."""
    source = I18N.read_text(encoding="utf-8")
    codes = [
        "fresh_through",
        "fresh_through_model_changed",
        "stale_at_check",
        "freshness_aged_since_check",
        "freshness_record_old",
        "freshness_check_failed",
        "freshness_not_checked",
        "freshness_needs_user",
        "runs_log_unreadable",
    ]
    keys = [f"trust.reason.{c}" for c in codes]
    keys += ["explore.freshness.withheld", "explore.freshnessHint", "trust.badge.fresh"]
    for key in keys:
        assert len(re.findall(rf'^\s*"{re.escape(key)}":', source, re.M)) == 2, key


def test_through_the_api_a_withheld_day_never_reaches_the_pill(
    summary, declared, duckdb_connector, tmp_path
):
    today = local_today(declared)
    through = today - dt.timedelta(days=2)
    customers = _entry(
        "customers", "customers.created_at", "2 weeks", 14, "ok", as_of=today, through=through
    )
    runs = _write_runs(tmp_path / "runs.jsonl", declared, _orders("ok", today, today), customers)
    service = _service(declared, duckdb_connector, runs)
    settings = AuthSettings(
        dev_keys={"northeast": DevKey(subject="ana@example.com", user={"region": "Northeast"})}
    )
    client = TestClient(create_app(service, Authenticator(settings, declared.project.user_context)))
    response = client.post(
        "/v1/query",
        json={"metrics": ["revenue"], "dimensions": ["customers.region"]},
        headers={"X-API-Key": "northeast"},
    )
    assert response.status_code == 200, response.text
    block = response.json()["evidence"]["check_freshness"]
    got = summary(block)
    assert got["status"] == "yes"
    lines = {line["params"]["model"]: line for line in got["lines"]}
    assert lines["customers"]["key"] == "explore.freshness.withheld"
    assert lines["orders"]["key"] == "trust.reason.fresh_through"
    assert lines["orders"]["params"]["data_through"] == today.isoformat()
    assert f'"{through.isoformat()}"' not in json.dumps(got)
