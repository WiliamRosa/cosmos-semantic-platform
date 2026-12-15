"""The bundled demos (DEC-111): start on the e-commerce or the TPC-H example without a database.

``cosmos init --demo ecommerce`` (the default) writes the retail pack's model;
``cosmos init --demo tpch`` writes the TPC-H model shipped here, a copy of
``examples/tpch/semantic/tpch.yml`` (a test keeps the two identical). ``cosmos demo-data --demo
tpch`` fills a DuckDB file with the data of DuckDB's ``tpch`` extension (``CALL dbgen``), the
same data the TPC-H reference cases run on. DuckDB downloads the extension once.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from cosmos_semantic.errors import CosmosError

if TYPE_CHECKING:
    from cosmos_semantic.connectors import Connector

DEMOS = ("ecommerce", "tpch")
TPCH_MODEL = Path(__file__).parent / "tpch" / "tpch.yml"
DEFAULT_SCALE_FACTOR = 0.01

# The tables `CALL dbgen` creates.
TPCH_TABLES = (
    "lineitem",
    "orders",
    "customer",
    "nation",
    "region",
    "part",
    "partsupp",
    "supplier",
)

# The comment `load_tpch` sets on each table it creates. A table of a TPC-H name without it was
# not made by `cosmos demo-data --demo tpch` (a user's own `orders`, or the e-commerce demo's),
# and is never replaced unless the caller passes ``force``; a table with it is replaced on the
# next load.
MARKER = "cosmos demo-data --demo tpch"


def _existing_tables(con) -> dict[str, str]:
    """The TPC-H-named tables and views in the current schema, with their type."""
    rows = con.execute(
        "SELECT table_name, table_type FROM information_schema.tables "
        "WHERE table_schema = current_schema() AND table_catalog = current_database()"
    ).fetchall()
    return {name.lower(): kind for name, kind in rows if name.lower() in TPCH_TABLES}


def _marked_tables(con) -> set[str]:
    rows = con.execute(
        "SELECT table_name FROM duckdb_tables() "
        "WHERE schema_name = current_schema() AND database_name = current_database() "
        "AND comment = ?",
        [MARKER],
    ).fetchall()
    return {name.lower() for (name,) in rows}


def _foreign_tables(con) -> list[str]:
    """The TPC-H-named tables or views that `load_tpch` did not create."""
    marked = _marked_tables(con)
    return sorted(t for t in _existing_tables(con) if t not in marked)


def load_tpch(
    connector: Connector, scale_factor: float = DEFAULT_SCALE_FACTOR, *, force: bool = False
) -> dict[str, int]:
    """Generates the TPC-H tables at ``scale_factor`` into a DuckDB data source.

    Replaces the TPC-H tables an earlier load made (each carries the comment ``MARKER``);
    refuses to replace any other table or view of a TPC-H name unless ``force``. The check runs
    before DuckDB's extension is loaded, so a refusal needs no network. Returns the row count
    of each table."""
    if connector.config.type != "duckdb":
        raise CosmosError(
            "the TPC-H demo data comes from DuckDB's `tpch` extension; "
            f"use a `duckdb` data source, not `{connector.config.type}`"
        )
    if not 0 < scale_factor <= 10:
        raise CosmosError("--scale-factor must be greater than 0 and at most 10")
    import duckdb

    con = connector.connection
    foreign = _foreign_tables(con)
    if foreign and not force:
        raise CosmosError(
            f"refusing to replace {', '.join(foreign)}: not made by "
            "`cosmos demo-data --demo tpch`; point the data source at another DuckDB file "
            "(e.g. data/tpch.duckdb), or pass --force to drop them"
        )
    try:
        try:
            con.execute("LOAD tpch")
        except duckdb.Error:
            con.execute("INSTALL tpch; LOAD tpch")
    except duckdb.Error as exc:
        first = str(exc).splitlines()[0]
        raise CosmosError(
            "DuckDB could not load its `tpch` extension (it downloads it once, so the first "
            f"run needs network access): {first}"
        ) from exc
    for table, kind in _existing_tables(con).items():
        con.execute(f"DROP {'VIEW' if kind == 'VIEW' else 'TABLE'} IF EXISTS {table}")
    con.execute(f"CALL dbgen(sf={float(scale_factor)})")
    for table in TPCH_TABLES:
        con.execute(f"COMMENT ON TABLE {table} IS '{MARKER}'")
    return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TPCH_TABLES}
