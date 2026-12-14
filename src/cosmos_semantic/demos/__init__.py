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

# The tables `CALL dbgen` creates, with the prefix of their columns. A table of the same name
# whose columns lack the prefix is someone else's (the e-commerce demo has an `orders`), and is
# never replaced.
TPCH_TABLES = {
    "lineitem": "l_",
    "orders": "o_",
    "customer": "c_",
    "nation": "n_",
    "region": "r_",
    "part": "p_",
    "partsupp": "ps_",
    "supplier": "s_",
}


def _foreign_tables(con) -> list[str]:
    rows = con.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_catalog = current_database()"
    ).fetchall()
    found: dict[str, list[str]] = {}
    for table, column in rows:
        found.setdefault(table.lower(), []).append(column.lower())
    return sorted(
        t
        for t, prefix in TPCH_TABLES.items()
        if t in found and not all(c.startswith(prefix) for c in found[t])
    )


def load_tpch(connector: Connector, scale_factor: float = DEFAULT_SCALE_FACTOR) -> dict[str, int]:
    """Generates the TPC-H tables at ``scale_factor`` into a DuckDB data source.

    Replaces earlier TPC-H tables; refuses to replace a table of the same name that is not
    TPC-H's. Returns the row count of each table."""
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
    if foreign:
        raise CosmosError(
            f"refusing to replace {', '.join(foreign)}: not TPC-H tables; "
            "point the data source at another DuckDB file (e.g. data/tpch.duckdb)"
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
    for table in TPCH_TABLES:
        con.execute(f"DROP TABLE IF EXISTS {table}")
    con.execute(f"CALL dbgen(sf={float(scale_factor)})")
    return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TPCH_TABLES}
