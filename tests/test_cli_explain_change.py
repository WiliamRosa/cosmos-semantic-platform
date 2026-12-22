"""`cosmos explain-change` (DEC-85): the `explain_change` answer from the terminal, through the
same service function as MCP and REST, so the numbers are the same."""

from __future__ import annotations

import csv
import datetime as dt
import io
import json

import pytest
from typer.testing import CliRunner

from cosmos_semantic import demo_data
from cosmos_semantic.cli import app
from cosmos_semantic.connectors import DataSourceConfig, connect, load_connections
from cosmos_semantic.engine import Engine
from cosmos_semantic.planner import Principal
from cosmos_semantic.service import ChangeRequest, SemanticService

from .conftest import EXAMPLE

runner = CliRunner()


def _months() -> tuple[str, str]:
    """The two whole months before the current one (the demo data is anchored to today), as
    START..END periods."""
    first = dt.date.today().replace(day=1)
    after_end = first - dt.timedelta(days=1)
    after_start = after_end.replace(day=1)
    before_end = after_start - dt.timedelta(days=1)
    before_start = before_end.replace(day=1)
    return f"{before_start}..{before_end}", f"{after_start}..{after_end}"


BEFORE, AFTER = _months()
AS_OF = dt.date.today().isoformat()


@pytest.fixture(scope="module")
def connections(tables, tmp_path_factory):
    """A connections.yml whose default source is a DuckDB file with the demo data."""
    folder = tmp_path_factory.mktemp("explain_change_cli")
    path = folder / "demo.duckdb"
    connector = connect(DataSourceConfig(type="duckdb", path=str(path)))
    demo_data.load(connector, tables)
    connector.close()
    conn = folder / "connections.yml"
    conn.write_text(
        f"default: local\ndata_sources:\n  local:\n    type: duckdb\n    path: '{path.as_posix()}'\n",
        encoding="utf-8",
    )
    return conn


def _cli(connections, *args: str):
    return runner.invoke(
        app,
        [
            "explain-change",
            *args,
            "-m",
            str(EXAMPLE),
            "-c",
            str(connections),
        ],
    )


def _service_answer(connections, **change) -> dict:
    engine = Engine.from_paths(EXAMPLE, load_connections(connections))
    period = {}
    for side, text in (("before", BEFORE), ("after", AFTER)):
        start, end = text.split("..")
        period[side] = {"start": start, "end": end}
    change = {"metric": "revenue"} | change
    request = ChangeRequest(**period, as_of=AS_OF, **change)
    principal = Principal(user={"region": "Midwest"}, channel="cli")
    return SemanticService(engine).explain_change(request, principal)


REQUEST = [
    "revenue",
    "--before",
    BEFORE,
    "--after",
    AFTER,
    "--as-of",
    AS_OF,
    "-u",
    "region=Midwest",
]


def _without_ids(answer: dict) -> dict:
    """The answer without what differs between two runs of the same request: the query ids
    and the per-query envelopes (which carry them)."""
    answer = json.loads(json.dumps(answer, default=str))
    answer["evidence"].pop("query_ids")
    answer["evidence"].pop("queries")
    return answer


def test_json_equals_the_service_answer(connections):
    result = _cli(
        connections, *REQUEST, "--by", "orders.status", "--by", "customers.region", "--json"
    )
    assert result.exit_code == 0, result.output
    got = json.loads(result.stdout)
    expected = _service_answer(connections, dimensions=["orders.status", "customers.region"])
    assert _without_ids(got) == _without_ids(expected)
    # The numbers themselves, to the last digit.
    assert got["before"]["value"] == expected["before"]["value"]
    assert got["after"]["value"] == expected["after"]["value"]
    assert got["change"] == expected["change"]
    assert got["breakdowns"] == expected["breakdowns"]
    assert set(got["evidence"]["query_ids"]) == {"before", "after", "before_total", "after_total"}


def test_row_filters_apply_as_in_query(connections):
    result = _cli(connections, *REQUEST, "--by", "customers.region", "--json")
    assert result.exit_code == 0, result.output
    (split,) = json.loads(result.stdout)["breakdowns"]
    # The user sees Midwest only, as `cosmos query -u region=Midwest` does.
    assert [v["value"] for v in split["values"]] == ["Midwest"]
    envelope = json.loads(result.stdout)["evidence"]["queries"]["before"]
    assert envelope["principal"]["channel"] == "cli"
    assert envelope["policies"]["row_filters"]


def test_csv_has_a_header_and_one_ranked_row_per_value(connections):
    result = _cli(connections, *REQUEST, "--by", "orders.status", "--limit", "2", "--csv")
    assert result.exit_code == 0, result.output
    rows = list(csv.reader(io.StringIO(result.stdout)))
    assert rows[0] == [
        "dimension",
        "rank",
        "value",
        "before",
        "after",
        "change",
        "share_of_change",
    ]
    expected = _service_answer(connections, dimensions=["orders.status"], limit=2)
    (split,) = expected["breakdowns"]
    body = rows[1:]
    assert len(body) == len(split["values"]) + (1 if split["other"] else 0)
    for rank, (row, item) in enumerate(zip(body, split["values"], strict=False), start=1):
        assert row[:3] == ["orders.status", str(rank), item["value"]]
        assert [float(x) for x in row[3:]] == [
            item["before"],
            item["after"],
            item["change"],
            item["share_of_change"],
        ]
    # Ranked as the text table: largest contribution first, then `other`.
    sizes = [abs(float(r[5])) for r in body if r[1] != "other"]
    assert sizes == sorted(sizes, reverse=True)
    assert split["other"] and body[-1][1] == "other"
    assert float(body[-1][5]) == split["other"]["change"]


def test_text_table_is_ranked(connections):
    result = _cli(connections, *REQUEST, "--by", "orders.status")
    assert result.exit_code == 0, result.output
    expected = _service_answer(connections, dimensions=["orders.status"])
    lines = result.stdout.splitlines()
    assert lines[0].startswith(f"revenue  {BEFORE} -> {AFTER}  (orders.ordered_at)")
    header = next(i for i, line in enumerate(lines) if line.split()[:2] == ["#", "value"])
    ranked = [line.split()[1] for line in lines[header + 2 :] if line.strip()[:1].isdigit()]
    assert ranked == [v["value"] for v in expected["breakdowns"][0]["values"]]
    assert "contributions_sum_to_total passed" in result.stdout
    assert "query_ids before=q_" in result.stdout


def test_evidence_prints_the_four_queries(connections):
    result = _cli(connections, *REQUEST, "--by", "customers.region", "--evidence")
    assert result.exit_code == 0, result.output
    assert result.stdout.count("\nevidence  q_") == 4
    assert "policy  customers.by_region" in result.stdout


@pytest.mark.parametrize("period", ["2026-10-01", "2026-10-01..", "2026-10-01..soon", "oct"])
def test_bad_period_fails_clearly(connections, period):
    result = _cli(connections, "revenue", "--before", period, "--after", AFTER, "--by", "x")
    assert result.exit_code == 1
    assert "--before expects START..END with ISO dates" in result.output
    assert f"got `{period}`" in result.output


def test_json_and_csv_are_exclusive(connections):
    result = _cli(connections, *REQUEST, "--by", "orders.status", "--json", "--csv")
    assert result.exit_code == 1
    assert "use either --csv or --json" in result.output


def test_a_metric_that_cannot_be_split_is_refused(connections):
    args = ["net_revenue", *REQUEST[1:], "--by", "customers.region"]
    result = _cli(connections, *args)
    assert result.exit_code == 1
    assert "`net_revenue` cannot be split into contributions" in result.output


RATIO = ["average_order_value", *REQUEST[1:], "--by", "orders.status"]


def test_a_ratio_prints_its_rate_and_mix_effects(connections):
    """DEC-84: the text table and the CSV add the rate and mix effects of each value."""
    expected = _service_answer(
        connections, metric="average_order_value", dimensions=["orders.status"]
    )
    values = expected["breakdowns"][0]["values"]
    text = _cli(connections, *RATIO)
    assert text.exit_code == 0, text.output
    assert "rate and mix effects (midpoint_shift_share) of `revenue` over `order_count`" in (
        text.stdout
    )
    header = next(line for line in text.stdout.splitlines() if line.split()[:2] == ["#", "value"])
    assert header.split()[-2:] == ["rate", "mix"]
    assert "contributions_sum_to_total passed" in text.stdout

    result = _cli(connections, *RATIO, "--csv")
    assert result.exit_code == 0, result.output
    rows = list(csv.reader(io.StringIO(result.stdout)))
    assert rows[0][-2:] == ["rate_effect", "mix_effect"]
    for row, item in zip(rows[1:], values, strict=True):
        assert row[2] == item["value"]
        assert [float(x) for x in row[-2:]] == [item["effects"]["rate"], item["effects"]["mix"]]
        assert float(row[-2]) + float(row[-1]) == pytest.approx(float(row[5]), abs=1e-9)

    as_json = _cli(connections, *RATIO, "--json")
    assert json.loads(as_json.stdout)["breakdowns"] == expected["breakdowns"]


def test_a_row_filter_gap_is_its_own_row(connections):
    """DEC-119: a split a row filter restricts and the totals do not gets a `row_filter_gap`
    row after its values, in the text table, the CSV and the summary line."""
    expected = _service_answer(connections, dimensions=["customers.region"])
    gap = expected["breakdowns"][0]["row_filter_gap"]

    result = _cli(connections, *REQUEST, "--by", "customers.region", "--csv")
    assert result.exit_code == 0, result.output
    rows = list(csv.reader(io.StringIO(result.stdout)))
    assert [r[1] for r in rows[1:]] == ["1", "row_filter_gap"]
    assert rows[-1][2] == "(outside the row filter)"
    assert [float(x) for x in rows[-1][3:]] == [
        gap["before"],
        gap["after"],
        gap["change"],
        gap["share_of_change"],
    ]

    text = _cli(connections, *REQUEST, "--by", "customers.region")
    assert text.exit_code == 0, text.output
    assert any(line.startswith("row_filter_gap") for line in text.stdout.splitlines())
    assert "contributions_sum_to_total FAILED" in text.stdout
    assert "  row_filter_gap " in text.stdout.split("contributions_sum_to_total")[1]

    ratio = ["average_order_value", *REQUEST[1:], "--by", "customers.region"]
    result = _cli(connections, *ratio, "--csv")
    assert result.exit_code == 0, result.output
    last = list(csv.reader(io.StringIO(result.stdout)))[-1]
    assert last[1] == "row_filter_gap" and last[-2:] == ["", ""]
    assert _cli(connections, *ratio).exit_code == 0
