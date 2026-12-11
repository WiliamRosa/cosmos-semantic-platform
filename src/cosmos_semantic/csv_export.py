"""An answer as CSV (DEC-113): the server side of the console's CSV download (DEC-94).

``POST /v1/query`` with ``Accept: text/csv`` writes its answer with these helpers, for Excel
and Power Query. The rules are the console's, in ``console/lib/download.ts``, one for one:

- UTF-8 with a byte order mark, so spreadsheet programs keep accents intact;
- RFC 4180: a field holding a comma, a quote, CR or LF is quoted, its quotes doubled; lines
  end with CRLF, the last one included; a header row of member names comes first;
- the formula guard (CSV injection): a text cell, header included, that starts with ``=``,
  ``+``, ``-``, ``@``, a tab, a carriage return or a line feed gets a leading single quote,
  unless it is a plain decimal number such as ``-12.5``;
- numbers and booleans are written as they are (``true``/``false``), null is an empty field,
  a list or an object is compact JSON. Numbers are written the way JavaScript writes them
  (``1234``, not ``1234.0``; ``1e-7``), so both sides give the same text for the same JSON.

``tests/test_csv_export.py`` pins the rules, and runs the console's helpers on the same
inputs when Node is available, so a change to one side that the other does not follow fails.
The only deliberate difference: an integer is written exactly here, where the browser holds
it as a double (so beyond 2**53 the console may round it).

The helpers only format: the rows and columns come from the same ``service.query`` call that
answers in JSON, so row filters and the personal-data rules have already applied.
"""

from __future__ import annotations

import decimal
import json
import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

BOM = "﻿"
MEDIA_TYPE = "text/csv; charset=utf-8"

# A plain decimal number written as text, such as `-12.5` or `1e-7`: safe to leave as it is.
_PLAIN_NUMBER = re.compile(r"-?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")
_NEEDS_QUOTES = re.compile(r'[",\r\n]')


def neutralize_formula(text: str) -> str:
    """``text`` made safe from CSV formula injection (see the module docstring)."""
    if text.startswith(_FORMULA_START) and not _PLAIN_NUMBER.fullmatch(text):
        return f"'{text}"
    return text


def csv_field(text: str) -> str:
    """One CSV field (RFC 4180): quoted when it holds a comma, a quote, CR or LF."""
    if _NEEDS_QUOTES.search(text):
        return '"' + text.replace('"', '""') + '"'
    return text


def js_number(value: float) -> str:
    """A finite float as JavaScript's ``String(number)`` writes it (ECMAScript
    Number::toString): the shortest round-trip digits, positional between 1e-7 and 1e21."""
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    digits_tuple, exponent = decimal.Decimal(repr(abs(value))).normalize().as_tuple()[1:]
    digits = "".join(map(str, digits_tuple))
    k = len(digits)
    n = int(exponent) + k  # the value is 0.<digits> * 10**n
    if k <= n <= 21:
        text = digits + "0" * (n - k)
    elif 0 < n <= 21:
        text = f"{digits[:n]}.{digits[n:]}"
    elif -6 < n <= 0:
        text = "0." + "0" * -n + digits
    else:
        e = n - 1
        mantissa = digits if k == 1 else f"{digits[0]}.{digits[1:]}"
        text = f"{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
    return sign + text


def csv_cell(value: Any) -> str:
    """A value as a CSV cell. Text, and JSON of lists and objects, passes the formula guard."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, decimal.Decimal):
        value = float(value)
    if isinstance(value, float):
        if math.isfinite(value):
            return js_number(value)
        text = "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
        return csv_field(neutralize_formula(text))
    if isinstance(value, Mapping | list | tuple):
        text = json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)
    else:
        text = str(value)
    return csv_field(neutralize_formula(text))


def to_csv(columns: Iterable[tuple[str, str]], rows: Iterable[Mapping[str, Any]]) -> str:
    """The rows as a CSV document: a BOM, a header row, then one CRLF-terminated line per row.
    ``columns`` holds ``(key, label)`` pairs: the key of the value in each row, the header."""
    columns = list(columns)
    lines = [",".join(csv_field(neutralize_formula(label)) for _, label in columns)]
    for row in rows:
        lines.append(",".join(csv_cell(row.get(key)) for key, _ in columns))
    return BOM + "\r\n".join(lines) + "\r\n"


def answer_csv(answer: Mapping[str, Any]) -> str:
    """A ``service.query`` answer as CSV: its columns (headed by member name) and rows."""
    columns = [(c["name"], c.get("member") or c["name"]) for c in answer["columns"]]
    return to_csv(columns, answer["rows"])


def evidence_headers(answer: Mapping[str, Any]) -> dict[str, str]:
    """The answer's evidence as response headers, for a CSV body that cannot carry it:
    the query id, the SQL hash and the result hash, and ``X-Cosmos-Truncated: true`` when
    the row limit cut the answer."""
    evidence = answer.get("evidence") or {}
    headers = {
        "X-Cosmos-Query-Id": str(evidence.get("query_id", "")),
        "X-Cosmos-Sql-Hash": str((evidence.get("sql") or {}).get("hash", "")),
        "X-Cosmos-Result-Hash": str((evidence.get("result") or {}).get("hash", "")),
    }
    if answer.get("truncated"):
        headers["X-Cosmos-Truncated"] = "true"
    return headers


EVIDENCE_HEADERS = (
    "X-Cosmos-Query-Id",
    "X-Cosmos-Sql-Hash",
    "X-Cosmos-Result-Hash",
    "X-Cosmos-Truncated",
)


def _media_ranges(accept: str) -> dict[str, float]:
    ranges: dict[str, float] = {}
    for part in accept.split(","):
        media, *params = (p.strip() for p in part.split(";"))
        if not media:
            continue
        quality = 1.0
        for param in params:
            name, _, value = param.partition("=")
            if name.strip().lower() == "q":
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0.0
        media = media.lower()
        ranges[media] = max(quality, ranges.get(media, 0.0))
    return ranges


def wants_csv(accept: str | None) -> bool:
    """Whether an ``Accept`` header asks for CSV: ``text/csv`` named with a quality above
    zero, and ``application/json`` not named with a higher one. JSON stays the default:
    no header, ``*/*``, ``text/*`` or ``application/json`` answer in JSON."""
    if not accept:
        return False
    ranges = _media_ranges(accept)
    csv_quality = ranges.get("text/csv", 0.0)
    return csv_quality > 0 and csv_quality >= ranges.get("application/json", 0.0)
