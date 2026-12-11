"""Dialect fixes for SQL that SQLGlot's generic translation does not cover (ADR 0011).

The planner builds one dialect-neutral SQLGlot tree; ``adapt`` rewrites the few constructs a
source cannot run before the tree is printed in that source's dialect:

- **Time truncation:** MySQL/MariaDB have no ``DATE_TRUNC`` (SQLGlot's ``DATE_ADD`` from year
  0 is not Monday-based for weeks); Oracle uses ``TRUNC`` with format models (``'IW'`` is the
  ISO week, starting on Monday). Every grain returns a timestamp, as on the other sources.
- **Oracle:** no ``IS [NOT] DISTINCT FROM`` (``DECODE`` treats two NULLs as equal), no
  ``DATE_ADD`` (interval functions instead) and no ``GROUP BY`` by position unless a session
  parameter is set (the positions are expanded instead). A time dimension reached through a
  one-to-many bridge is truncated again where the aggregate reads it (``bridged_time``,
  DEC-67).
- **BigQuery:** ``WEEK`` truncates to Sunday, so weeks use ``ISOWEEK`` (Monday), as on the
  other sources. A time without a time zone is a ``DATETIME`` there (SQLGlot writes it for
  ``TIMESTAMP``), and ``TIMESTAMP_TRUNC`` and ``DATE_ADD`` accept it.
  A ``TIMESTAMP`` is an instant in UTC: comparing it with a ``DATE`` or ``DATETIME`` has no
  matching signature, so a time dimension marked ``column_type: timestamp`` is read as its UTC
  civil time, ``DATETIME(column, 'UTC')``, before any truncation, comparison or arithmetic
  (``civil_time``, DEC-57). Everything after that is the ``DATETIME`` path above.
- **Trino:** ``DATE_TRUNC('week', ...)`` already starts on Monday and ``/`` on integers
  truncates as in PostgreSQL, so SQLGlot's translation stands. Interval literals have no
  ``WEEK`` or ``QUARTER`` and a ``DATE`` takes no hours, so ``date ± INTERVAL`` becomes
  ``DATE_ADD`` and a date that gets hours, minutes or seconds is read as a ``TIMESTAMP`` first.
  Trino does not compare a timestamp with text, so a date in text compared with a truncated
  time (a filter on ``__day``, ``__week``, ...) is written as a typed literal (DEC-82).
- **Date arithmetic:** ``add_days`` and ``shift`` build one ``DATE_ADD`` node that SQLGlot prints
  per dialect; Oracle gets ``+ NUMTODSINTERVAL``/``NUMTOYMINTERVAL`` here.
- **Period series (DEC-72):** ``digits`` and ``period_series`` build the periods of a
  ``fill_periods`` request from a cross join of ten digits and one ``DATE_ADD``, the same tree on
  every dialect; Oracle's digits select ``FROM DUAL``.
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

_TRUNC_TEMPLATES = {
    "mysql": {
        "HOUR": "CAST(DATE_ADD(DATE(x), INTERVAL HOUR(x) HOUR) AS DATETIME)",
        "DAY": "CAST(DATE(x) AS DATETIME)",
        "WEEK": "CAST(DATE_SUB(DATE(x), INTERVAL WEEKDAY(x) DAY) AS DATETIME)",
        "MONTH": "CAST(DATE_SUB(DATE(x), INTERVAL DAYOFMONTH(x) - 1 DAY) AS DATETIME)",
        "QUARTER": (
            "CAST(DATE_ADD(MAKEDATE(YEAR(x), 1), INTERVAL (QUARTER(x) - 1) * 3 MONTH) AS DATETIME)"
        ),
        "YEAR": "CAST(MAKEDATE(YEAR(x), 1) AS DATETIME)",
    },
    "oracle": {
        "HOUR": "CAST(TRUNC(x, 'HH24') AS TIMESTAMP)",
        "DAY": "CAST(TRUNC(x, 'DD') AS TIMESTAMP)",
        "WEEK": "CAST(TRUNC(x, 'IW') AS TIMESTAMP)",
        "MONTH": "CAST(TRUNC(x, 'MM') AS TIMESTAMP)",
        "QUARTER": "CAST(TRUNC(x, 'Q') AS TIMESTAMP)",
        "YEAR": "CAST(TRUNC(x, 'YYYY') AS TIMESTAMP)",
    },
}

# Oracle interval functions per unit: (function, unit name, multiplier).
_ORACLE_INTERVALS = {
    "SECOND": ("NUMTODSINTERVAL", "SECOND", 1),
    "MINUTE": ("NUMTODSINTERVAL", "MINUTE", 1),
    "HOUR": ("NUMTODSINTERVAL", "HOUR", 1),
    "DAY": ("NUMTODSINTERVAL", "DAY", 1),
    "WEEK": ("NUMTODSINTERVAL", "DAY", 7),
    "MONTH": ("NUMTOYMINTERVAL", "MONTH", 1),
    "QUARTER": ("NUMTOYMINTERVAL", "MONTH", 3),
    "YEAR": ("NUMTOYMINTERVAL", "YEAR", 1),
}


def trunc(value: exp.Expression, unit: str, dialect: str) -> exp.Expression:
    """Truncates ``value`` to ``unit`` (HOUR, DAY, WEEK, MONTH, QUARTER, YEAR) in ``dialect``."""
    unit = unit.upper()
    if dialect in _TRUNC_TEMPLATES:
        template = sqlglot.parse_one(_TRUNC_TEMPLATES[dialect][unit], read=dialect)
        return template.transform(
            lambda n: value.copy() if isinstance(n, exp.Column) and n.name == "x" else n
        )
    if unit == "WEEK" and dialect == "tsql":
        unit = "ISO_WEEK"  # SQL Server weeks depend on DATEFIRST; ISO weeks start on Monday
    if unit == "WEEK" and dialect == "bigquery":
        unit = "ISOWEEK"  # BigQuery's WEEK starts on Sunday; ISOWEEK starts on Monday
    if unit in _TIME_OF_DAY_UNITS and dialect == "trino":
        # Trino refuses DATE_TRUNC('hour', date); a date read as a time is midnight.
        # TIMESTAMP(6), not TIMESTAMP (= timestamp(3)): Trino rounds when a cast lowers
        # the precision, which would move 10:59:59.9996 on a timestamp(6) column to 11:00.
        value = exp.Cast(this=value, to=exp.DataType.build("TIMESTAMP(6)", dialect="trino"))
    return exp.TimestampTrunc(this=value, unit=exp.Var(this=unit))


def civil_time(value: exp.Expression, dialect: str) -> exp.Expression:
    """A ``TIMESTAMP`` column (an instant) as the civil time the other paths expect (DEC-57).

    Only BigQuery needs it: its ``TIMESTAMP`` does not compare with ``DATE`` or ``DATETIME``,
    and ``TIMESTAMP_TRUNC`` on it truncates in a time zone. The column is read in UTC, written
    out (``DATETIME(column, 'UTC')``) so the SQL does not depend on a default. Every other
    dialect gets ``value`` unchanged, so its SQL (and ``sql_hash``) does not change."""
    if dialect != "bigquery":
        return value
    return exp.Datetime(this=value, expression=exp.Literal.string("UTC"))


def bridged_time(column: exp.Expression, grain: str | None, dialect: str) -> exp.Expression:
    """The aggregate's value of a time dimension that a one-to-many bridge already truncated.

    Oracle 23ai rejected order revenue by ``payments.paid_at__day`` with a rolling window and a
    customer filter with ORA-00979 on the bridge's column (``bridge.payments__paid_at__day``),
    although the aggregate selects and groups by exactly that column and runs on its own
    (DEC-67). A diagnostic run on Oracle (DEC-78) showed that grouping the aggregate by an
    expression over the column, the same truncation again, runs and gives the same numbers;
    renaming the column, reading the aggregate once, materializing it and ``ROWNUM`` fences on
    the bridge and the aggregate did not. Truncating a truncated value changes nothing, and no
    hint is needed (Autonomous Data Warehouse ignores hints by default). Every other dialect,
    and a dimension without a grain, gets ``column`` unchanged, so its SQL (and ``sql_hash``)
    does not change."""
    if dialect != "oracle" or not grain:
        return column
    return trunc(column, grain, dialect)


def add_days(value: exp.Expression, days: int) -> exp.Expression:
    """``value`` plus ``days`` days. SQLGlot prints it in each dialect (``DATEADD``,
    ``DATE_ADD``, ``+ INTERVAL``); ``adapt`` rewrites it for Oracle."""
    return exp.DateAdd(this=value, expression=exp.Literal.number(days), unit=exp.Var(this="DAY"))


def shift(value: exp.Expression, amount: int, unit: str) -> exp.Expression:
    """``value`` plus ``amount`` days or months (DEC-18), printed as ``add_days`` is. The
    planner only shifts period starts (the first day of a month, quarter or year for months),
    so no database has to clamp a day that does not exist in the target month."""
    return exp.DateAdd(
        this=value, expression=exp.Literal.number(amount), unit=exp.Var(this=unit.upper())
    )


def adapt(tree: exp.Expression, dialect: str) -> exp.Expression:
    """Rewrites what ``dialect`` cannot run; a no-op for the other dialects."""
    if dialect == "bigquery":
        from cosmos_semantic.expressions import portable

        # date ± INTERVAL -> DateAdd first: in BigQuery a DATE plus an INTERVAL is a DATETIME.
        return portable(tree).transform(_bigquery)
    if dialect == "trino":
        from cosmos_semantic.expressions import portable

        # date ± INTERVAL -> DateAdd: Trino's interval literals have no WEEK or QUARTER.
        return _trino_period_bounds(portable(tree).transform(_trino))
    if dialect not in _TRUNC_TEMPLATES:
        return tree
    if dialect == "oracle":
        from cosmos_semantic.expressions import portable

        tree = portable(tree)  # date ± INTERVAL -> DateAdd, rewritten below

    def sub(node: exp.Expression) -> exp.Expression:
        # ``transform`` does not descend into a replacement; adapt its parts explicitly.
        return adapt(node.copy(), dialect)

    def fix(node: exp.Expression) -> exp.Expression:
        if (
            isinstance(node, exp.TimestampTrunc | exp.DateTrunc)
            and node.text("unit").upper() in _TRUNC_TEMPLATES[dialect]
        ):
            return trunc(sub(node.this), node.text("unit"), dialect)
        if dialect != "oracle":
            return node
        if isinstance(node, exp.CurrentDate):
            # Oracle's CURRENT_DATE is a DATE with the time of day; the others have no time.
            return exp.Anonymous(this="TRUNC", expressions=[node.copy()])
        if isinstance(node, exp.NullSafeEQ | exp.NullSafeNEQ):
            same = exp.Anonymous(
                this="DECODE",
                expressions=[
                    sub(node.this),
                    sub(node.expression),
                    exp.Literal.number(1),
                    exp.Literal.number(0),
                ],
            )
            flag = 1 if isinstance(node, exp.NullSafeEQ) else 0
            return exp.EQ(this=same, expression=exp.Literal.number(flag))
        if isinstance(node, exp.DateAdd | exp.TsOrDsAdd) and node.text("unit"):
            function, unit, factor = _ORACLE_INTERVALS[node.text("unit").upper()]
            amount = sub(node.expression)
            if factor != 1:
                amount = exp.Mul(this=exp.Paren(this=amount), expression=exp.Literal.number(factor))
            interval = exp.Anonymous(this=function, expressions=[amount, exp.Literal.string(unit)])
            return exp.Add(this=sub(node.this), expression=interval)
        if isinstance(node, exp.Cast) and node.to.is_type(exp.DataType.Type.DATETIME):
            # Oracle has no DATETIME; its TIMESTAMP holds a date and a time of day, as
            # DATETIME does elsewhere (a request filter such as `CAST(CURRENT_DATE AS DATETIME)`).
            return exp.Cast(this=sub(node.this), to=exp.DataType.build("timestamp"))
        if isinstance(node, exp.Select) and node.args.get("group"):
            _expand_group_positions(node)
        return node

    return tree.transform(fix)


def _bigquery(node: exp.Expression) -> exp.Expression:
    """BigQuery rewrites: Monday weeks in hand-written ``DATE_TRUNC('week', ...)`` (reference
    SQL), ``DATETIME_ADD`` for date arithmetic on a time (``DATE_ADD`` takes only a ``DATE``
    and no hours), and ``DATETIME(date)`` for a date read as a time: the same value as the
    cast, which the BigQuery emulator used in tests gets wrong (1970-01-01)."""
    if (
        isinstance(node, exp.Cast)
        and node.to.is_type(*_TIME_TYPES)
        and (_is_date(node.this) or isinstance(node.this, exp.Date))
    ):
        return exp.Anonymous(this="DATETIME", expressions=[node.this.copy()])
    if isinstance(node, exp.TimestampTrunc | exp.DateTrunc) and node.text("unit").upper() == "WEEK":
        node = node.copy()
        node.set("unit", exp.Var(this="ISOWEEK"))
        return node
    if isinstance(node, exp.Sub) and _is_date(node.this) and _is_date(node.expression):
        # DATE - DATE is an INTERVAL in BigQuery; elsewhere it is a number of days.
        return exp.DateDiff(
            this=node.this.copy(), expression=node.expression.copy(), unit=exp.Var(this="DAY")
        )
    if isinstance(node, exp.DateAdd | exp.TsOrDsAdd) and node.text("unit"):
        if _is_date(node.this) and node.text("unit").upper() not in ("HOUR", "MINUTE", "SECOND"):
            return node
        value = node.this.copy()
        civil = isinstance(value, exp.Datetime)  # DATETIME(timestamp, 'UTC') from civil_time
        if not civil and not (isinstance(value, exp.Cast) and value.to.is_type(*_TIME_TYPES)):
            value = exp.Cast(this=value, to=exp.DataType.build("TIMESTAMP"))
        # ``transform`` does not descend into a replacement; adapt its value explicitly.
        value = value.transform(_bigquery)
        return exp.DatetimeAdd(
            this=value, expression=node.expression.copy(), unit=exp.Var(this=node.text("unit"))
        )
    return node


def _trino(node: exp.Expression) -> exp.Expression:
    """Trino rewrites: units are singular (``INTERVAL '3 days'`` arrives as ``DAYS``, which
    ``DATE_ADD`` refuses), and ``DATE_ADD('hour', n, date)`` fails (a ``DATE`` has no time of
    day), so a date that gets hours, minutes or seconds is cast to ``TIMESTAMP`` first, which is
    what PostgreSQL does implicitly for ``date + INTERVAL '3' HOUR``."""
    if not (isinstance(node, exp.DateAdd | exp.TsOrDsAdd) and node.text("unit")):
        return node
    unit = node.text("unit").upper()
    singular = unit[:-1] if unit.endswith("S") and unit[:-1] in _DATE_ADD_UNITS else unit
    to_time = singular in _TIME_OF_DAY_UNITS and _is_date(node.this)
    if singular == unit and not to_time:
        return node
    node = node.copy()
    node.set("unit", exp.Var(this=singular))
    if to_time:
        node.set("this", exp.Cast(this=node.this, to=exp.DataType.build("TIMESTAMP")))
    return node


def _trino_period_bounds(tree: exp.Expression) -> exp.Expression:
    """A date or date-time in text compared with a truncated time, as a typed literal (DEC-82).

    A filter on a time dimension with a grain, such as ``{orders.ordered_at__day} <=
    '2026-10-31'``, compares ``DATE_TRUNC('DAY', ts)`` with text. The other sources convert the
    text; Trino refuses to compare a timestamp with a ``varchar`` (``TYPE_MISMATCH``). The text
    becomes ``CAST('2026-10-31' AS DATE)`` (what SQLGlot writes for ``DATE '2026-10-31'``), or
    ``CAST('2026-10-31 12:00:00' AS TIMESTAMP(6))`` when it has a time of day, with a space for
    the ISO ``T``, which Trino does not read. ``TIMESTAMP(6)``, not ``TIMESTAMP`` (=
    timestamp(3)), so microseconds are not rounded. Only the operands of ``=``, ``<>``, ``<``,
    ``<=``, ``>``, ``>=``, ``BETWEEN`` and ``IN`` whose other side is a truncation change; text
    that is not an ISO date or date-time stays as it is. ``tree`` is changed in place."""
    for node in list(tree.find_all(*_COMPARISON_TYPES, exp.Between, exp.In)):
        if isinstance(node, exp.Between | exp.In):
            if not _is_truncation(node.this):
                continue
            bounds = (
                [node.args.get("low"), node.args.get("high")]
                if isinstance(node, exp.Between)
                else list(node.expressions)
            )
        elif _is_truncation(node.this):
            bounds = [node.expression]
        elif _is_truncation(node.expression):
            bounds = [node.this]
        else:
            continue
        for bound in bounds:
            typed = _typed_moment(bound)
            if typed is not None:
                bound.replace(typed)
    return tree


_COMPARISON_TYPES = (exp.EQ, exp.NEQ, exp.LT, exp.LTE, exp.GT, exp.GTE)
_ISO_MOMENT = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?))?")


def _is_truncation(value: exp.Expression | None) -> bool:
    while isinstance(value, exp.Paren):
        value = value.this
    return isinstance(value, exp.TimestampTrunc | exp.DateTrunc)


def _typed_moment(value: exp.Expression | None) -> exp.Expression | None:
    """``value`` as a ``DATE`` or ``TIMESTAMP(6)`` when it is text holding an ISO date or
    date-time, else ``None``."""
    if not (isinstance(value, exp.Literal) and value.is_string):
        return None
    found = _ISO_MOMENT.fullmatch(value.this)
    if found is None:
        return None
    day, time = found.groups()
    if time is None:
        return exp.Cast(this=exp.Literal.string(day), to=exp.DataType.build("DATE"))
    return exp.Cast(
        this=exp.Literal.string(f"{day} {time}"),
        to=exp.DataType.build("TIMESTAMP(6)", dialect="trino"),
    )


_TIME_OF_DAY_UNITS = ("HOUR", "MINUTE", "SECOND")
_DATE_ADD_UNITS = ("YEAR", "QUARTER", "MONTH", "WEEK", "DAY", *_TIME_OF_DAY_UNITS)


# SQLGlot writes TIMESTAMP (without a time zone) as BigQuery's DATETIME.
_TIME_TYPES = (exp.DataType.Type.TIMESTAMP, exp.DataType.Type.DATETIME)


def _is_date(value: exp.Expression) -> bool:
    return isinstance(value, exp.CurrentDate) or (
        isinstance(value, exp.Cast) and value.to.is_type(exp.DataType.Type.DATE)
    )


def _expand_group_positions(select: exp.Select) -> None:
    """``GROUP BY 1, 2`` -> the select expressions themselves (Oracle needs a session parameter
    for positions, which older versions and Autonomous Database may not allow)."""
    group = select.args["group"]
    outputs = select.expressions
    expanded = []
    for item in group.expressions:
        if isinstance(item, exp.Literal) and item.is_int and 0 < int(item.name) <= len(outputs):
            chosen = outputs[int(item.name) - 1]
            expanded.append((chosen.this if isinstance(chosen, exp.Alias) else chosen).copy())
        else:
            expanded.append(item)
    group.set("expressions", expanded)


# -- Periods with no facts (DEC-72) ------------------------------------------------------------

# The most digits of the period series: 10**5 candidate periods, more than ``fill_periods``
# accepts (the planner refuses a range of more than 10,000 periods before any SQL is built).
MAX_SERIES_DIGITS = 5
# Each grain of the series: the unit ``DATE_ADD`` moves by and how many of it make a period.
_SERIES_STEPS = {"day": ("DAY", 1), "week": ("DAY", 7), "month": ("MONTH", 1)}


def digits(dialect: str) -> exp.Query:
    """The ten digits 0 to 9 as rows of one column, ``digit``: ``SELECT 0 AS digit UNION ALL
    ...``. Each copy of it in a cross join multiplies the series by ten, so the series needs no
    recursion (SQL Server stops a recursive CTE at 100 levels unless the whole statement ends
    with ``OPTION (MAXRECURSION 0)``), no ``generate_series`` (PostgreSQL and DuckDB only) and
    no table of the source. Oracle before 23ai needs a ``FROM`` in every ``SELECT``: ``DUAL``.
    """
    parts = []
    for value in range(10):
        part = exp.select(exp.Literal.number(value).as_("digit"))
        if dialect == "oracle":
            part = part.from_("DUAL")
        parts.append(part)
    query: exp.Query = parts[0]
    for part in parts[1:]:
        query = exp.union(query, part, distinct=False)
    return query


def period_series(
    start: exp.Expression, grain: str, places: int, source: str, alias: str
) -> exp.Select:
    """The periods ``start``, ``start + 1 grain``, ... ``start + (10**places - 1) grains`` as
    the column ``alias``. The ``source`` CTE (``digits``) cross joined ``places`` times gives
    the numbers 0 to 10**places - 1, and each number moves ``start``, a period start, by that
    many periods with one ``DATE_ADD`` node, which SQLGlot prints in every dialect and ``adapt``
    rewrites for Oracle, as ``shift`` does. A week is 7 days from the Monday ``trunc`` gives; a
    month is added to the first day of a month, so no database clamps a day the month lacks."""
    if not 1 <= places <= MAX_SERIES_DIGITS:
        raise ValueError(f"places must be between 1 and {MAX_SERIES_DIGITS}")
    tables = [f"cosmos_d{i}" for i in range(places)]
    number: exp.Expression = exp.column("digit", table=tables[0])
    for i, table in enumerate(tables[1:], start=1):
        number = exp.Add(
            this=number,
            expression=exp.Mul(
                this=exp.column("digit", table=table), expression=exp.Literal.number(10**i)
            ),
        )
    unit, length = _SERIES_STEPS[grain]
    if length != 1:
        number = exp.Mul(this=exp.Paren(this=number), expression=exp.Literal.number(length))
    period = exp.DateAdd(this=start, expression=number, unit=exp.Var(this=unit))
    select = exp.select(period.as_(alias)).from_(exp.to_table(source).as_(tables[0]))
    for table in tables[1:]:
        select = select.join(exp.to_table(source).as_(table), join_type="cross")
    return select
