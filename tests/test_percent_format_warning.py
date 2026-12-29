"""`cosmos validate` warns about a metric with `format: {type: percent}` whose expression
already multiplies by 100 (DEC-172): it would display 100 times too large. A warning, never
an error: the format is metadata only and the numbers do not change."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.drafts import validate_text
from cosmos_semantic.formats import multiplies_by_100, percent_format_issues
from cosmos_semantic.spec import Project

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ecommerce" / "semantic"
PERCENT = {"type": "percent", "decimals": 1}


@pytest.mark.parametrize(
    "expr",
    [
        "100.0 * {discounts} / {revenue}",
        "100 * {discounts} / {revenue}",
        "{discounts} / {revenue} * 100",
        "{discounts} / {revenue}*100",
        "({discounts} / {revenue}) * 100.00",
        "discount * 100",
        "100. * discount",
    ],
)
def test_multiplications_by_100_are_found(expr):
    assert multiplies_by_100(expr)


@pytest.mark.parametrize(
    "expr",
    [
        None,
        "",
        "{discounts} / {revenue}",
        "{discounts} / {revenue} * 1000",
        "1000 * discount",
        "discount * 1005",
        "discount * 100.5",
        "discount * 0.100",
        "{discounts} + 100",
        "{discounts} / 100",
        "price_100 * discount",
        "case when label = '* 100' then discount end",
    ],
)
def test_other_expressions_are_not_flagged(expr):
    assert not multiplies_by_100(expr)


# -- DEC-184: comments, string literals and divisions by 100 -----------------------------------


@pytest.mark.parametrize(
    "expr",
    [
        "{discounts} / {revenue} -- not * 100: the format multiplies",
        "{discounts} / {revenue} /* was 100.0 * {discounts} / {revenue} */",
        "/* 100 * */ {discounts} / {revenue}",
        "{discounts} -- * 100\n/ {revenue}",
        "{discounts} /* multi-line\n * 100\n */ / {revenue}",
        "{points} / 100 * {base}",
        "{points} / 100.0",
        "{points}/100.0 * {base}",
        "{points} /  100.00*{base}",
        "{points} / 100.0 * {revenue} / {revenue}",
        "case when label = '--' then {discounts} end / {revenue}",
        '"rate * 100" / {revenue}',
    ],
)
def test_comments_and_divisions_by_100_are_not_flagged(expr):
    assert not multiplies_by_100(expr)


@pytest.mark.parametrize(
    "expr",
    [
        # A `--` inside a string literal does not start a comment.
        "case when label = '--' then 100.0 * {discounts} end / {revenue}",
        "coalesce(note, '-- x') || '' , {discounts} * 100 / {revenue}",
        # A `/*` inside a string literal does not start a comment either.
        "case when label = '/*' then 100 * {discounts} end / {revenue}",
        # Code after a comment is still read.
        "-- points\n100.0 * {discounts} / {revenue}",
        "/* points */ {discounts} * 100 / {revenue}",
        # A division by 100 does not hide a multiplication elsewhere.
        "{points} / 100 * 100",
        "100 * {discounts} / 100.0",
        "{a} / {b} * 100 /* percent points */",
        # A backslash-escaped quote leaves an unclosed quote, which hides nothing.
        "E'it\\'s' || x, {discounts} * 100 / {revenue}",
        "'unterminated , {discounts} * 100",
    ],
)
def test_real_multiplications_still_warn_around_comments_and_strings(expr):
    assert multiplies_by_100(expr)


def test_a_commented_out_scaling_in_a_percent_metric_does_not_warn(graph):
    g = _graph(
        graph,
        [
            {
                "name": "discount_pct",
                "type": "derived",
                "expr": "{discounts} / {revenue} -- not 100.0 * {discounts} / {revenue}",
                "format": PERCENT,
            },
            {
                "name": "discount_share",
                "type": "ratio",
                "numerator": "discounts",
                "denominator": "revenue",
                "format": PERCENT,
            },
        ],
        measures={"discounts": "discount /* was discount * 100 */"},
    )
    assert percent_format_issues(g) == []


def _graph(graph, metrics: list[dict] = (), measures: dict[str, str] | None = None):
    """The example model with extra metrics and measure expressions replaced."""
    data = graph.project.model_dump(mode="json")
    for model in data["semantic_models"]:
        for measure in model.get("measures", []):
            if measures and measure["name"] in measures:
                measure["expr"] = measures[measure["name"]]
    data["metrics"].extend(metrics)
    return compile_project(Project.model_validate(data))


def test_the_example_model_has_no_warning(graph):
    assert percent_format_issues(graph) == []


def test_a_derived_percent_that_multiplies_by_100_warns(graph):
    g = _graph(
        graph,
        [
            {
                "name": "discount_pct",
                "type": "derived",
                "expr": "100.0 * {discounts} / {revenue}",
                "format": PERCENT,
            }
        ],
    )
    [issue] = percent_format_issues(g)
    assert issue.severity == "warning"
    assert issue.location == "metrics.discount_pct"
    assert "100 times too large" in issue.message
    assert "100.0 * {discounts} / {revenue}" in issue.message
    assert "`type: number`" in issue.message
    assert not any(i.severity == "error" for i in g.issues)


def test_a_ratio_whose_numerator_measure_multiplies_by_100_warns(graph):
    g = _graph(
        graph,
        [
            {
                "name": "discount_pct",
                "type": "ratio",
                "numerator": "discounts",
                "denominator": "revenue",
                "format": PERCENT,
            }
        ],
        measures={"discounts": "discount * 100"},
    )
    [issue] = percent_format_issues(g)
    assert issue.location == "metrics.discount_pct"
    assert "measure `discounts`" in issue.message


def test_a_simple_percent_on_a_scaled_measure_warns(graph):
    g = _graph(
        graph,
        [{"name": "discount_points", "type": "simple", "measure": "discounts", "format": PERCENT}],
        measures={"discounts": "100 * discount"},
    )
    assert [i.location for i in percent_format_issues(g)] == ["metrics.discount_points"]


def test_a_fraction_with_a_percent_format_does_not_warn(graph):
    g = _graph(
        graph,
        [
            {
                "name": "discount_pct",
                "type": "derived",
                "expr": "{discounts} / {revenue}",
                "format": PERCENT,
            },
            {
                "name": "discount_share",
                "type": "ratio",
                "numerator": "discounts",
                "denominator": "revenue",
                "format": {"type": "percent"},
            },
        ],
    )
    assert percent_format_issues(g) == []


def test_a_scaled_metric_with_another_format_does_not_warn(graph):
    g = _graph(
        graph,
        [
            {
                "name": "discount_points",
                "type": "derived",
                "expr": "100.0 * {discounts} / {revenue}",
                "format": {"type": "number"},
            },
            {
                "name": "discount_points_raw",
                "type": "derived",
                "expr": "100.0 * {discounts} / {revenue}",
            },
        ],
    )
    assert percent_format_issues(g) == []


def test_a_denominator_or_filter_with_100_does_not_warn(graph):
    # Only the expressions that set the value's scale are read: not the denominator, not
    # the metric's filter.
    g = _graph(
        graph,
        [
            {
                "name": "discount_pct",
                "type": "ratio",
                "numerator": "discounts",
                "denominator": "revenue",
                "filter": "{amount} * 100 > 5",
                "format": PERCENT,
            }
        ],
        measures={"revenue": "amount * 100"},
    )
    assert percent_format_issues(g) == []


# -- cosmos validate and the console's draft validation --------------------------------------

SCALED = """
  - name: discount_pct
    type: derived
    owner: controllership
    expr: "100.0 * {discounts} / {revenue}"
    format: { type: percent, decimals: 1 }
    description: Discounts as a percentage of revenue
"""


@pytest.fixture
def model(tmp_path, monkeypatch) -> Path:
    shutil.copytree(EXAMPLE, tmp_path / "semantic")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COSMOS_RUNS_LOG", raising=False)
    sales = tmp_path / "semantic" / "sales.yml"
    text = sales.read_text(encoding="utf-8")
    sales.write_text(text.replace("\nmetrics:\n", "\nmetrics:" + SCALED, 1), encoding="utf-8")
    return Path("semantic")


def test_cosmos_validate_warns_and_still_passes(model):
    result = CliRunner().invoke(app, ["validate", "-m", str(model)])
    assert result.exit_code == 0, result.output
    assert "[warning] metrics.discount_pct:" in result.output
    assert "100 times too large" in result.output
    assert "\nok: 6 models, 15 measures, 23 metrics\n" in result.output


def test_cosmos_validate_json_names_the_file(model):
    result = CliRunner().invoke(app, ["validate", "-m", str(model), "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["ok"] is True
    [issue] = [i for i in report["issues"] if i["member"] == "metrics.discount_pct"]
    assert issue["severity"] == "warning"
    assert issue["file"] == "semantic/sales.yml"


def test_draft_validation_warns_too():
    text = yaml.safe_dump(
        {
            "version": 1,
            "semantic_models": [
                {
                    "name": "orders",
                    "table": "orders",
                    "measures": [
                        {"name": "discounts", "agg": "sum", "expr": "discount"},
                        {"name": "revenue", "agg": "sum", "expr": "amount"},
                    ],
                }
            ],
            "metrics": [
                {
                    "name": "discount_pct",
                    "type": "derived",
                    "expr": "{discounts} * 100 / {revenue}",
                    "format": PERCENT,
                }
            ],
        }
    )
    report = validate_text(text)
    assert report["ok"] is True
    assert [(i["severity"], i["member"]) for i in report["issues"]] == [
        ("warning", "metrics.discount_pct")
    ]
