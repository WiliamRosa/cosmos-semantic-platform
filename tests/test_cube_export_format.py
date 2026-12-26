"""Cube export of a metric's display `format` (DEC-162, DEC-173): each format becomes Cube's
named measure format (`number`, `percent`, `currency` with a `_N` precision) and, for a
currency, the measure's ISO 4217 `currency`. The format is metadata only: nothing else in the
export changes, and `cosmos import cube` still reads the export back."""

from __future__ import annotations

import pytest
import yaml

from cosmos_semantic.interchange import import_model
from cosmos_semantic.interchange.cube import export_cube
from cosmos_semantic.spec import Project

FORMATS = {
    "average_order_value": {"type": "currency", "currency": "BRL", "decimals": 2},
    "completed_revenue": {"type": "currency", "currency": "USD"},
    "discount_rate": {"type": "percent", "decimals": 1},
    "orders_per_buyer": {"type": "number", "decimals": 3},
    "items_per_order": {"type": "number"},
    "revenue_year_to_date": {"type": "currency", "currency": "JPY", "decimals": 0},
    "revenue_rolling_7_days": {"type": "integer"},
    "revenue_mom_growth": {"type": "percent"},
    "revenue_yoy_growth": {"type": "percent", "decimals": 0},
}
EXPECTED = {
    "average_order_value": {"format": "currency_2", "currency": "BRL"},
    "completed_revenue": {"format": "currency", "currency": "USD"},
    "discount_rate": {"format": "percent_1"},
    "orders_per_buyer": {"format": "number_3"},
    "items_per_order": {"format": "number"},
    "revenue_year_to_date": {"format": "currency_0", "currency": "JPY"},
    "revenue_rolling_7_days": {"format": "number_0"},
    # Without decimals, a percentage shows up to 1, as in the console.
    "revenue_mom_growth": {"format": "percent_1"},
    "revenue_yoy_growth": {"format": "percent_0"},
}


def _with_formats(project: Project, formats: dict[str, dict]) -> Project:
    data = project.model_dump(mode="json")
    for metric in data["metrics"]:
        if metric["name"] in formats:
            metric["format"] = formats[metric["name"]]
    return Project.model_validate(data)


def _measures(text: str) -> dict[str, dict]:
    doc = yaml.safe_load(text)
    return {m["name"]: m for c in doc["cubes"] for m in c.get("measures", [])}


def _export(project: Project):
    return export_cube(project, allow_metric_loss=True, allow_policy_loss=True)


def test_cube_export_writes_each_format(graph):
    measures = _measures(_export(_with_formats(graph.project, FORMATS)).text)
    for name, keys in EXPECTED.items():
        got = {k: measures[name][k] for k in ("format", "currency") if k in measures[name]}
        assert got == keys, name
    # A metric without `format` and a measure get neither key.
    for name in ("net_revenue", "revenue"):
        assert "format" not in measures[name]
        assert "currency" not in measures[name]


def test_cube_export_format_is_metadata_only(graph):
    plain = _export(graph.project)
    formatted = _export(_with_formats(graph.project, FORMATS))
    before, after = _measures(plain.text), _measures(formatted.text)
    assert before.keys() == after.keys()
    for name, item in after.items():
        rest = {k: v for k, v in item.items() if k not in ("format", "currency")}
        assert rest == before[name], name
    assert formatted.warnings == plain.warnings


@pytest.mark.parametrize(
    ("fmt", "written"),
    [
        ({"type": "number", "decimals": 8}, "number_6"),
        ({"type": "percent", "decimals": 7}, "percent_6"),
        ({"type": "currency", "currency": "EUR", "decimals": 10}, "currency_6"),
    ],
)
def test_cube_export_caps_decimals_at_six_with_a_warning(graph, fmt, written):
    result = _export(_with_formats(graph.project, {"discount_rate": fmt}))
    assert _measures(result.text)["discount_rate"]["format"] == written
    note = [w for w in result.warnings if w.startswith("metrics.discount_rate: `format`")]
    assert note == [
        f"metrics.discount_rate: `format` has {fmt['decimals']} decimals; Cube's named formats "
        f"stop at 6, so it is written as `{written}`"
    ]


def test_cube_export_with_formats_imports_back(graph, tmp_path):
    project = _with_formats(graph.project, FORMATS)
    path = tmp_path / "cube" / "model.yml"
    path.parent.mkdir()
    path.write_text(_export(project).text, encoding="utf-8")
    back = import_model("cube", path)
    names = {m.name for m in back.project.metrics} | {
        m.name for model in back.project.semantic_models for m in model.measures
    }
    assert set(EXPECTED) <= names
