"""Power BI row-level security imported as row filters (DEC-89, DEC-118).

Only the exact dynamic pattern `T[c] = USERPRINCIPALNAME()` (or `USERNAME()`, or `[c] = ...`) on
the role's own table, in a model with a single role, is translated, onto `T` and every table
that reaches it through a chain of many-to-one relationships; everything else stays a warning.
The filtered answers are checked against hand-written SQL on every available database."""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest
import yaml
from typer.testing import CliRunner

from cosmos_semantic import demo_data
from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.errors import PolicyError, QueryError
from cosmos_semantic.interchange import dump_project, import_model
from cosmos_semantic.planner import Planner, Principal, QueryRequest
from cosmos_semantic.spec import Project

SOURCES = [
    "duckdb_connector",
    "postgres_connector",
    "sqlserver_connector",
    "databricks_connector",
    "snowflake_connector",
    "mysql_connector",
    "mariadb_connector",
    "oracle_connector",
    "bigquery_connector",
    "trino_connector",
]
RLS = "Sellers[email] = USERPRINCIPALNAME()"


def _table(name: str, physical: str, columns, measures: dict[str, str] | None = None):
    return {
        "name": name,
        "columns": [
            {"name": c, "dataType": t, "sourceColumn": c, **({"isHidden": True} if h else {})}
            for c, t, h in columns
        ],
        "partitions": [
            {"name": name, "source": {"type": "query", "query": f"SELECT * FROM {physical}"}}
        ],
        "measures": [{"name": k, "expression": v} for k, v in (measures or {}).items()],
    }


def _bim(
    directory: Path,
    roles: list[dict] | None = None,
    relationships: list[dict] | None = None,
) -> Path:
    """`Sellers` (the hidden `email` the role reads), `Sales` (many-to-one to `Sellers`) and
    `Lines` (many-to-one to `Sales`, so two relationships away from `Sellers`)."""
    tables = [
        _table(
            "Sellers",
            "public.powerbi_rls_sellers",
            [
                ("seller_id", "int64", True),
                ("seller_name", "string", False),
                ("region", "string", False),
                ("email", "string", True),
            ],
        ),
        _table(
            "Sales",
            "public.powerbi_rls_sales",
            [("sale_id", "int64", True), ("seller_id", "int64", True), ("amount", "double", False)],
            {"Amount": "SUM(Sales[amount])", "Sales Count": "COUNTROWS(Sales)"},
        ),
        _table(
            "Lines",
            "public.powerbi_rls_lines",
            [("line_id", "int64", True), ("sale_id", "int64", True), ("qty", "int64", False)],
            {"Quantity": "SUM(Lines[qty])"},
        ),
    ]
    if relationships is None:
        relationships = [
            {
                "name": "sales_seller",
                "fromTable": "Sales",
                "fromColumn": "seller_id",
                "toTable": "Sellers",
                "toColumn": "seller_id",
            },
            {
                "name": "lines_sale",
                "fromTable": "Lines",
                "fromColumn": "sale_id",
                "toTable": "Sales",
                "toColumn": "sale_id",
            },
        ]
    if roles is None:
        roles = [_role("Own sales", RLS)]
    model = {"model": {"tables": tables, "relationships": relationships, "roles": roles}}
    path = directory / "m.bim"
    path.write_text(json.dumps(model), encoding="utf-8")
    return path


def _role(name: str, *filters: str, table: str = "Sellers", permission: str = "read") -> dict:
    return {
        "name": name,
        "modelPermission": permission,
        "tablePermissions": [{"name": table, "filterExpression": f} for f in filters],
    }


def _imported(path: Path, **options):
    result = import_model("powerbi", path, **options)
    # The generated YAML must be a valid v1 model on its own.
    project = Project.model_validate(yaml.safe_load(dump_project(result.project)))
    graph = compile_project(project)
    return result, graph


def _filters(result) -> dict[str, list[tuple[str, str]]]:
    return {
        m.name: [(f.name, f.filter) for f in m.row_filters]
        for m in result.project.semantic_models
        if m.row_filters
    }


@pytest.mark.parametrize(
    "dax",
    [
        RLS,
        "'Sellers'[email] = USERPRINCIPALNAME()",
        "USERPRINCIPALNAME() = Sellers[email]",
        "Sellers[email] = USERNAME()",
        "Sellers[email] == USERPRINCIPALNAME()",
        "(Sellers[email] = USERPRINCIPALNAME())",
        # Unqualified: in a role filter, `[c]` is a column of the role's own table.
        "[email] = USERPRINCIPALNAME()",
        "USERPRINCIPALNAME() = [email]",
    ],
)
def test_user_principal_name_becomes_row_filters(tmp_path, dax):
    result, graph = _imported(_bim(tmp_path, roles=[_role("Own sales", dax)]))
    assert _filters(result) == {
        "sellers": [("rls_own_sales", "{email} = $user.email")],
        # The facts with a direct many-to-one join to `Sellers` get the filter too.
        "sales": [("rls_own_sales_sellers", "{sellers.email} = $user.email")],
        # `Lines` reaches `Sellers` through `Sales`: the same filter, the engine adds the joins.
        "lines": [("rls_own_sales_sellers", "{sellers.email} = $user.email")],
    }
    context = result.project.user_context
    assert list(context) == ["email"]
    assert (context["email"].claim, context["email"].required) == ("email", True)
    # The hidden column becomes a dimension because the filter reads it.
    sellers = next(m for m in result.project.semantic_models if m.name == "sellers")
    sensitivity = {d.name: d.sensitivity for d in sellers.dimensions}
    # The identity column of the security filter is personal data; the others are not.
    assert sensitivity == {"seller_name": None, "region": None, "email": "personal"}
    joined = "\n".join(result.warnings)
    assert (
        "imported as row filters on `sellers` and `sales`, `lines` (lines -> sales -> sellers)"
        in joined
    )
    assert "ignoring case" in joined
    assert "also restricts" not in joined and "more than one path" not in joined
    assert "modelPermission" not in joined  # the role states `read`
    assert not [i for i in graph.issues if i.severity == "error"]
    # The planner reads `sellers` from `lines` through `sales`.
    sql = Planner(graph, "duckdb").plan(
        QueryRequest(metrics=["quantity"]), Principal(user={"email": "alice@example.com"})
    )
    assert "powerbi_rls_sales" in sql.sql and "powerbi_rls_sellers" in sql.sql


def test_a_visible_rls_column_is_marked_personal_too(tmp_path):
    path = _bim(tmp_path)
    model = json.loads(path.read_text(encoding="utf-8"))
    email = model["model"]["tables"][0]["columns"][3]
    assert email["name"] == "email"
    del email["isHidden"]
    path.write_text(json.dumps(model), encoding="utf-8")
    result, graph = _imported(path)
    sellers = next(m for m in result.project.semantic_models if m.name == "sellers")
    assert [(d.name, d.sensitivity) for d in sellers.dimensions if d.name == "email"] == [
        ("email", "personal")
    ]
    # Agents cannot group by it; the row filters that read it still apply to them.
    planner = Planner(graph, "duckdb")
    agent = Principal(user={"email": "alice@example.com"}, channel="mcp")
    with pytest.raises(PolicyError, match="personal data"):
        planner.plan(QueryRequest(metrics=["amount"], dimensions=["sellers.email"]), agent)
    assert "ALICE@EXAMPLE.COM" in planner.plan(QueryRequest(metrics=["amount"]), agent).sql.upper()


def test_rls_claim_names_the_token_claim(tmp_path):
    result, _ = _imported(_bim(tmp_path), rls_claim="upn")
    assert _filters(result)["sales"] == [("rls_own_sales_sellers", "{sellers.email} = $user.upn")]
    assert result.project.user_context["upn"].claim == "upn"
    result, _ = _imported(_bim(tmp_path), rls_claim="preferred_username")
    assert result.project.user_context["preferred_username"].claim == "preferred_username"
    for bad in ("", "has space", "$user", "1abc"):
        with pytest.raises(ValueError, match="invalid claim name"):
            import_model("powerbi", _bim(tmp_path), rls_claim=bad)


@pytest.mark.parametrize(
    ("dax", "reason"),
    [
        ('Sellers[region] = "West"', "a static role"),
        ('[region] = "West"', "a static role"),
        ("[seller_id] = USERPRINCIPALNAME()", "is not text"),
        ("[missing] = USERPRINCIPALNAME()", "`Sellers[missing]` was not imported"),
        (
            "Sellers[region] = LOOKUPVALUE(Managers[region], Managers[email], USERPRINCIPALNAME())",
            "LOOKUPVALUE",
        ),
        ("Sellers[email] = USEROBJECTID()", "USEROBJECTID is not translated"),
        ("Sellers[email] = CUSTOMDATA()", "CUSTOMDATA is not translated"),
        ("LOWER(Sellers[email]) = USERPRINCIPALNAME()", "only `Sellers[column] ="),
        ("Sellers[email] = LOWER(USERPRINCIPALNAME())", "only `Sellers[column] ="),
        ("[email] <> USERPRINCIPALNAME()", "only `Sellers[column] ="),
        ("Sellers[email] <> USERPRINCIPALNAME()", "only `Sellers[column] ="),
        ("Sellers[email] IN {USERPRINCIPALNAME()}", "only `Sellers[column] ="),
        (
            'Sellers[email] = USERPRINCIPALNAME() && Sellers[region] = "West"',
            "only `Sellers[column] =",
        ),
        (
            'Sellers[email] = USERPRINCIPALNAME() || Sellers[region] = "West"',
            "only `Sellers[column] =",
        ),
        ('Sellers[email] = USERPRINCIPALNAME() & ""', "only `Sellers[column] ="),
        ("Sales[seller_id] = USERPRINCIPALNAME()", "not the role's table `Sellers`"),
        ("Sellers[seller_id] = USERPRINCIPALNAME()", "is not text"),
        ("Sellers[missing] = USERPRINCIPALNAME()", "was not imported"),
        ("Sellers[email] = USERPRINCIPALNAME(1)", "with arguments"),
        ("NOT(Sellers[email] = USERPRINCIPALNAME())", "could not be read"),
        ("VAR u = USERPRINCIPALNAME() RETURN Sellers[email] = u", "could not be read"),
        ("FALSE()", "FALSE is not translated"),
    ],
)
def test_other_role_filters_stay_warnings(tmp_path, dax, reason):
    result, _ = _imported(_bim(tmp_path, roles=[_role("Own sales", dax)]))
    assert _filters(result) == {}
    assert result.project.user_context == {}
    joined = "\n".join(result.warnings)
    assert "role `Own sales`: row-level security on `Sellers`" in joined
    assert reason in joined, joined
    assert " ".join(dax.split()) in joined  # the warning names the condition it skipped


def test_several_roles_stay_warnings(tmp_path):
    roles = [_role("Own sales", RLS), _role("Everyone")]
    result, _ = _imported(_bim(tmp_path, roles=roles))
    assert _filters(result) == {}
    assert result.project.user_context == {}
    joined = "\n".join(result.warnings)
    assert "the model has 2 roles (`Own sales`, `Everyone`)" in joined
    assert RLS in joined


def test_a_role_that_is_not_read_stays_a_warning(tmp_path):
    result, _ = _imported(_bim(tmp_path, roles=[_role("Own sales", RLS, permission="none")]))
    assert _filters(result) == {}
    assert "model permission is `none`" in "\n".join(result.warnings)


def test_a_role_without_model_permission_is_read_with_a_warning(tmp_path):
    role = _role("Own sales", RLS)
    del role["modelPermission"]
    result, _ = _imported(_bim(tmp_path, roles=[role]))
    assert set(_filters(result)) == {"sellers", "sales", "lines"}
    assert "role `Own sales` has no modelPermission; treated as `read`" in "\n".join(
        result.warnings
    )


def test_a_role_on_a_table_that_was_not_imported_stays_a_warning(tmp_path):
    role = _role("Own sales", "Managers[email] = USERPRINCIPALNAME()", table="Managers")
    result, _ = _imported(_bim(tmp_path, roles=[role]))
    assert _filters(result) == {}
    assert "table `Managers` was not imported" in "\n".join(result.warnings)


def test_paths_power_bi_may_follow_are_reported(tmp_path):
    relationships = [
        {
            "fromTable": "Sales",
            "fromColumn": "seller_id",
            "toTable": "Sellers",
            "toColumn": "seller_id",
            "securityFilteringBehavior": "bothDirections",
        },
        {
            "fromTable": "Lines",
            "fromColumn": "sale_id",
            "toTable": "Sellers",
            "toColumn": "seller_id",
            "fromCardinality": "one",
            "toCardinality": "one",
        },
    ]
    result, _ = _imported(_bim(tmp_path, relationships=relationships))
    joined = "\n".join(result.warnings)
    assert "Sales[seller_id] -> Sellers[seller_id] (security filter in both directions)" in joined
    assert "Lines[sale_id] -> Sellers[seller_id] (one-to-one)" in joined
    # The direct many-to-one join still carries the filter.
    assert _filters(result)["sales"] == [("rls_own_sales_sellers", "{sellers.email} = $user.email")]


def test_a_partial_role_imports_the_supported_filters_only(tmp_path):
    role = _role("Own sales", RLS)
    role["tablePermissions"].append({"name": "Sales", "filterExpression": "Sales[amount] > 0"})
    result, _ = _imported(_bim(tmp_path, roles=[role]))
    assert set(_filters(result)) == {"sellers", "sales", "lines"}
    assert "row-level security on `Sales` (Sales[amount] > 0) not imported" in "\n".join(
        result.warnings
    )


def _relationship(many: str, many_col: str, one: str, one_col: str, **extra) -> dict:
    return {
        "fromTable": many,
        "fromColumn": many_col,
        "toTable": one,
        "toColumn": one_col,
        **extra,
    }


def _with_tables(path: Path, *tables: dict, relationships: list[dict] = ()) -> Path:
    model = json.loads(path.read_text(encoding="utf-8"))
    model["model"]["tables"] += list(tables)
    model["model"]["relationships"] += list(relationships)
    path.write_text(json.dumps(model), encoding="utf-8")
    return path


def test_three_hops_are_filtered_through_their_path(tmp_path):
    # `Shipments` -> `Lines` -> `Sales` -> `Sellers`.
    path = _with_tables(
        _bim(tmp_path),
        _table(
            "Shipments",
            "public.powerbi_rls_shipments",
            [("shipment_id", "int64", True), ("line_id", "int64", True)],
            {"Shipment Count": "COUNTROWS(Shipments)"},
        ),
        relationships=[_relationship("Shipments", "line_id", "Lines", "line_id")],
    )
    result, graph = _imported(path)
    rule = [("rls_own_sales_sellers", "{sellers.email} = $user.email")]
    assert _filters(result) == {
        "sellers": [("rls_own_sales", "{email} = $user.email")],
        "sales": rule,
        "lines": rule,
        "shipments": rule,
    }
    assert "`shipments` (shipments -> lines -> sales -> sellers)" in "\n".join(result.warnings)
    sql = Planner(graph, "duckdb").plan(
        QueryRequest(metrics=["shipment_count"]), Principal(user={"email": "a@example.com"})
    )
    for table in ("lines", "sales", "sellers"):
        assert f"powerbi_rls_{table}" in sql.sql


def test_a_many_to_many_path_stays_a_warning(tmp_path):
    # `Targets` is many-to-many with `Sales`, and `Bonuses` is many-to-one to `Targets`: Power BI
    # may carry the filter across the many-to-many; Cosmos does not, and says so.
    path = _with_tables(
        _bim(tmp_path),
        _table(
            "Targets",
            "public.powerbi_rls_targets",
            [("target_id", "int64", True), ("seller_id", "int64", True)],
            {"Target Count": "COUNTROWS(Targets)"},
        ),
        _table(
            "Bonuses",
            "public.powerbi_rls_bonuses",
            [("bonus_id", "int64", True), ("target_id", "int64", True)],
            {"Bonus Count": "COUNTROWS(Bonuses)"},
        ),
        relationships=[
            _relationship(
                "Targets",
                "seller_id",
                "Sales",
                "seller_id",
                fromCardinality="many",
                toCardinality="many",
            ),
            _relationship("Bonuses", "target_id", "Targets", "target_id"),
        ],
    )
    result, _ = _imported(path)
    # Only the many-to-one chain is filtered: not `targets`, nor `bonuses` beyond it.
    assert set(_filters(result)) == {"sellers", "sales", "lines"}
    joined = "\n".join(result.warnings)
    assert "Targets[seller_id] -> Sales[seller_id]: many-to-many relationships are not" in joined
    assert (
        "the filter on `Sellers` may also reach another table across relationship "
        "Targets[seller_id] -> Sales[seller_id] (many-to-many); check it"
    ) in joined
    assert "imported as row filters on `sellers` and `sales`, `lines` (" in joined


def test_a_second_longer_path_is_filtered_through_the_shortest_with_a_warning(tmp_path):
    # `Lines` also has its own `seller_id`: two paths to `Sellers`; Power BI keeps one active.
    path = _bim(
        tmp_path,
        relationships=[
            _relationship("Sales", "seller_id", "Sellers", "seller_id"),
            _relationship("Lines", "sale_id", "Sales", "sale_id"),
            _relationship("Lines", "seller_id", "Sellers", "seller_id"),
        ],
    )
    model = json.loads(path.read_text(encoding="utf-8"))
    model["model"]["tables"][2]["columns"].append(
        {"name": "seller_id", "dataType": "int64", "sourceColumn": "seller_id", "isHidden": True}
    )
    path.write_text(json.dumps(model), encoding="utf-8")
    result, graph = _imported(path)
    assert _filters(result)["lines"] == [("rls_own_sales_sellers", "{sellers.email} = $user.email")]
    joined = "\n".join(result.warnings)
    assert (
        "reaches `Lines` through more than one path (lines -> sellers | lines -> sales -> "
        "sellers); the row filter on `lines` reads `sellers` through the shortest, "
        "lines -> sellers"
    ) in joined
    assert not [i for i in graph.issues if i.severity == "error"]


def test_two_paths_of_the_same_length_are_reported_and_fail_closed(tmp_path):
    # `Lines` reaches `Sellers` through `Sales` and through `Returns`, both two hops.
    path = _with_tables(
        _bim(tmp_path),
        _table(
            "Returns",
            "public.powerbi_rls_returns",
            [("return_id", "int64", True), ("seller_id", "int64", True)],
        ),
        relationships=[
            _relationship("Returns", "seller_id", "Sellers", "seller_id"),
            _relationship("Lines", "return_id", "Returns", "return_id"),
        ],
    )
    model = json.loads(path.read_text(encoding="utf-8"))
    model["model"]["tables"][2]["columns"].append(
        {"name": "return_id", "dataType": "int64", "sourceColumn": "return_id", "isHidden": True}
    )
    path.write_text(json.dumps(model), encoding="utf-8")
    result = import_model("powerbi", path)
    joined = "\n".join(result.warnings)
    assert (
        "reaches `Lines` through more than one path of the same length "
        "(lines -> returns -> sellers | lines -> sales -> sellers)"
    ) in joined
    # The filter is still written; the model does not validate until the ambiguity is fixed,
    # and a query on `lines` is refused rather than answered unfiltered.
    assert _filters(result)["lines"] == [("rls_own_sales_sellers", "{sellers.email} = $user.email")]
    graph = compile_project(result.project, strict=False)
    assert any("ambiguous join path" in i.message for i in graph.issues if i.severity == "error")
    with pytest.raises(QueryError, match="ambiguous join path"):
        Planner(graph, "duckdb").plan(
            QueryRequest(metrics=["quantity"]), Principal(user={"email": "a@example.com"})
        )


def test_more_paths_than_the_cap_say_the_search_stopped(tmp_path):
    # `Lines` -> X1..X5 -> Y1..Y5 -> `Sellers`: 25 paths of the same length, over the cap of 20.
    hub = [f"X{i}" for i in range(1, 6)]
    mid = [f"Y{i}" for i in range(1, 6)]
    tables = [
        _table("Sellers", "public.s", [("seller_id", "int64", True), ("email", "string", True)]),
        *[
            _table(y, f"public.{y}", [(f"{y}_id", "int64", True), ("seller_id", "int64", True)])
            for y in mid
        ],
        *[
            _table(
                x,
                f"public.{x}",
                [(f"{x}_id", "int64", True)] + [(f"{y}_id", "int64", True) for y in mid],
            )
            for x in hub
        ],
        _table(
            "Lines",
            "public.lines",
            [("line_id", "int64", True)] + [(f"{x}_id", "int64", True) for x in hub],
            {"Line Count": "COUNTROWS(Lines)"},
        ),
    ]
    relationships = [_relationship(y, "seller_id", "Sellers", "seller_id") for y in mid]
    relationships += [_relationship(x, f"{y}_id", y, f"{y}_id") for x in hub for y in mid]
    relationships += [_relationship("Lines", f"{x}_id", x, f"{x}_id") for x in hub]
    model = {
        "model": {"tables": tables, "relationships": relationships, "roles": [_role("Own", RLS)]}
    }
    path = tmp_path / "m.bim"
    path.write_text(json.dumps(model), encoding="utf-8")
    result = import_model("powerbi", path)
    lines = [w for w in result.warnings if "reaches `Lines`" in w]
    assert len(lines) == 1
    assert "more than one path of the same length" in lines[0]
    assert " | ...: the search stopped at 20 paths; there may be more" in lines[0]
    # Tables with fewer paths than the cap do not say so; the filter still fails closed.
    assert not [w for w in result.warnings if "stopped" in w and "reaches `Lines`" not in w]
    assert _filters(result)["lines"] == [("rls_own_sellers", "{sellers.email} = $user.email")]


def test_row_level_security_warnings_come_first(tmp_path):
    # A measure DAX the importer cannot translate and a bidirectional relationship both warn;
    # the row-level security warnings are listed before them, the set unchanged.
    path = _bim(
        tmp_path,
        relationships=[
            _relationship("Sales", "seller_id", "Sellers", "seller_id"),
            _relationship(
                "Lines", "sale_id", "Sales", "sale_id", crossFilteringBehavior="bothDirections"
            ),
        ],
    )
    model = json.loads(path.read_text(encoding="utf-8"))
    model["model"]["tables"][1]["measures"].append(
        {"name": "Rank", "expression": "RANKX(ALL(Sellers), [Amount])"}
    )
    path.write_text(json.dumps(model), encoding="utf-8")
    result = import_model("powerbi", path)
    security = [w for w in result.warnings if w.startswith("role `Own sales`")]
    assert security and len(security) < len(result.warnings)
    assert result.warnings[: len(security)] == security
    done = CliRunner().invoke(
        app, ["import", "powerbi", str(path), "-o", str(tmp_path / "out.yml")]
    )
    assert done.exit_code == 0, done.output
    printed = [line for line in done.output.splitlines() if line.startswith("warning: ")]
    assert printed[0].startswith("warning: role `Own sales`")
    assert len(printed) == len(result.warnings)


def test_cli_rls_claim(tmp_path):
    runner = CliRunner()
    out = tmp_path / "out.yml"
    done = runner.invoke(
        app, ["import", "powerbi", str(_bim(tmp_path)), "-o", str(out), "--rls-claim", "upn"]
    )
    assert done.exit_code == 0, done.output
    written = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert list(written["user_context"]) == ["upn"]
    assert written["user_context"]["upn"]["claim"] == "upn"
    assert written["user_context"]["upn"].get("required", True) is True
    refused = runner.invoke(
        app, ["import", "cube", str(tmp_path), "-o", str(out), "--rls-claim", "upn"]
    )
    assert refused.exit_code == 1
    assert "--rls-claim applies to the Power BI import only" in refused.output


# -- the filtered answer, against hand-written SQL --------------------------------------------

SELLERS = [
    (1, "Ana", "West", "alice@example.com"),
    (2, "Bruno", "East", "bob@example.com"),
    # DAX compares text ignoring case, so Power BI also shows this seller to alice. Cosmos
    # compares as the database does: exactly on most, ignoring case under the default
    # collations of SQL Server, MySQL and MariaDB.
    (3, "Carla", "West", "Alice@Example.com"),
    (4, "Davi", "East", None),
]
SALES = [
    (10, 1, 100.0),
    (11, 1, 50.0),
    (12, 2, 70.0),
    (13, 3, 30.0),
    (14, 4, 20.0),
    (15, None, 5.0),  # no seller: Power BI's blank row, which the role filter removes too
]
LINES = [
    (100, 10, 1),
    (101, 11, 2),
    (102, 12, 3),
    (103, 13, 4),
    (104, 15, 5),  # a sale without a seller: hidden from everyone, as in Power BI
    (105, 99, 6),  # no such sale (Power BI's blank row of `Sales`): hidden from everyone
    (106, None, 7),  # no sale at all: hidden from everyone
]


def _load(connector) -> dict[str, str]:
    schema = connector.config.schema_map.get("public", "public")
    data = {
        "powerbi_rls_sellers": pa.table(
            list(zip(*SELLERS, strict=True)),
            schema=pa.schema(
                [
                    ("seller_id", pa.int64()),
                    ("seller_name", pa.string()),
                    ("region", pa.string()),
                    ("email", pa.string()),
                ]
            ),
        ),
        "powerbi_rls_sales": pa.table(
            list(zip(*SALES, strict=True)),
            schema=pa.schema(
                [("sale_id", pa.int64()), ("seller_id", pa.int64()), ("amount", pa.float64())]
            ),
        ),
        "powerbi_rls_lines": pa.table(
            list(zip(*LINES, strict=True)),
            schema=pa.schema(
                [("line_id", pa.int64()), ("sale_id", pa.int64()), ("qty", pa.int64())]
            ),
        ),
    }
    demo_data.load(connector, data)
    return {name.removeprefix("powerbi_rls_"): f"{schema}.{name}" for name in data}


def _values(connector, sql: str) -> list[tuple]:
    out = []
    for row in connector.execute(sql).to_pylist():
        out.append(
            tuple(
                round(float(v), 4) if isinstance(v, int | float) and not isinstance(v, bool) else v
                for v in row.values()
            )
        )
    return sorted(out, key=str)


@pytest.mark.parametrize("source", SOURCES)
def test_filtered_answer_matches_hand_written_sql(source, request, tmp_path):
    connector = request.getfixturevalue(source)
    t = _load(connector)
    try:
        _, graph = _imported(_bim(tmp_path))
        planner = Planner(graph, connector.dialect, connector.config.schema_map)

        def cosmos(req: QueryRequest, email: str, channel: str = "cli") -> list[tuple]:
            sql = planner.plan(req, Principal(user={"email": email}, channel=channel)).sql
            return _values(connector, sql)

        def hand(select: str, group: str = "") -> list[tuple]:
            return _values(
                connector,
                f"SELECT {select} FROM {t['sales']} s JOIN {t['sellers']} p "
                f"ON s.seller_id = p.seller_id WHERE p.email = '{email}' {group}",
            )

        for email in ("alice@example.com", "bob@example.com", "nobody@example.com"):
            # Revenue alone reads `sales` only: its own row filter restricts it.
            alone = cosmos(QueryRequest(metrics=["amount", "sales_count"]), email)
            assert alone == hand("SUM(s.amount), COUNT(*)")
            by_name = cosmos(
                QueryRequest(metrics=["amount"], dimensions=["sellers.seller_name"]), email
            )
            assert by_name == hand("p.seller_name, SUM(s.amount)", "GROUP BY p.seller_name")
        alice = cosmos(QueryRequest(metrics=["amount"]), "alice@example.com")
        # Never the unassigned sale; seller 3 (`Alice@Example.com`) only where the database
        # compares text ignoring case, as DAX does.
        ignores_case = _values(
            connector,
            f"SELECT COUNT(*) FROM {t['sellers']} p WHERE p.email = 'ALICE@EXAMPLE.COM'",
        ) != [(0,)]
        assert alice == ([(180.0,)] if ignores_case else [(150.0,)])
        # The email dimension is personal: an agent gets the same filtered answer, but cannot
        # group by the raw emails.
        assert cosmos(QueryRequest(metrics=["amount"]), "alice@example.com", "mcp") == alice
        with pytest.raises(PolicyError, match="personal data"):
            planner.plan(
                QueryRequest(metrics=["amount"], dimensions=["sellers.email"]),
                Principal(user={"email": "alice@example.com"}, channel="mcp"),
            )

        # `Lines` is two relationships away (`lines -> sales -> sellers`): each user sees
        # exactly the lines of their own sellers' sales, as in Power BI.
        def two_hops(select: str, group: str = "") -> list[tuple]:
            return _values(
                connector,
                f"SELECT {select} FROM {t['lines']} l "
                f"JOIN {t['sales']} s ON l.sale_id = s.sale_id "
                f"JOIN {t['sellers']} p ON s.seller_id = p.seller_id "
                f"WHERE p.email = '{email}' {group}",
            )

        for email in ("alice@example.com", "bob@example.com", "nobody@example.com"):
            lines = cosmos(QueryRequest(metrics=["quantity"]), email)
            assert lines == two_hops("SUM(l.qty)")
            by_name = cosmos(
                QueryRequest(metrics=["quantity"], dimensions=["sellers.seller_name"]), email
            )
            assert by_name == two_hops("p.seller_name, SUM(l.qty)", "GROUP BY p.seller_name")
            # Both facts in one request: each restricted through its own path.
            both = cosmos(
                QueryRequest(metrics=["amount", "quantity"], dimensions=["sellers.region"]),
                email,
            )
            expected = {
                region: (amount, None)
                for region, amount in hand("p.region, SUM(s.amount)", "GROUP BY p.region")
            }
            for region, qty in two_hops("p.region, SUM(l.qty)", "GROUP BY p.region"):
                expected[region] = (expected.get(region, (None,))[0], qty)
            assert both == sorted(((r, a, q) for r, (a, q) in expected.items()), key=str)
        lines = cosmos(QueryRequest(metrics=["quantity"]), "alice@example.com")
        assert lines == ([(7.0,)] if ignores_case else [(3.0,)])

        # A caller without the claim is denied, not shown every row.
        with pytest.raises(PolicyError, match="email"):
            planner.plan(QueryRequest(metrics=["amount"]), Principal(user={}))
    finally:
        for table in t.values():
            connector.run_script(f"DROP TABLE {table}")
