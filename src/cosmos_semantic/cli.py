"""Command line: ``cosmos validate``, ``query``, ``explain-change``, ``sql``, ``schema``, ``test``, ``import``,
``demo-data``, ``reference``, ``verify``, ``serve`` and ``mcp``."""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import io
import json
import sys
from pathlib import Path
from typing import Annotated, Literal, NoReturn

import typer

from cosmos_semantic import errors
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import DataSourceConfig, connect, load_connections
from cosmos_semantic.engine import Engine
from cosmos_semantic.loader import load_project
from cosmos_semantic.planner import Principal, QueryRequest

app = typer.Typer(
    help="Cosmos Semantic: a semantic layer with its own engine.", no_args_is_help=True
)

ModelOpt = Annotated[Path, typer.Option("--model", "-m", help="Semantic model file or folder.")]
ConnOpt = Annotated[Path, typer.Option("--connections", "-c", help="connections.yml file.")]
SourceOpt = Annotated[
    str | None, typer.Option("--source", "-s", help="Data source in connections.yml.")
]
UserOpt = Annotated[
    list[str] | None, typer.Option("--user", "-u", help="User context, such as region=Midwest.")
]
DEFAULT_CASES = [Path("reference/queries.yml"), Path("reference/queries_advanced.yml")]


@app.callback()
def _setup() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower() != "utf-8":
            stream.reconfigure(encoding="utf-8")


def _fail(exc: Exception) -> None:
    typer.secho(f"error: {exc}", fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


def _principal(user: list[str] | None, channel: str = "cli") -> Principal:
    values = {}
    for item in user or []:
        key, sep, value = item.partition("=")
        if not sep:
            _fail(ValueError(f"--user expects key=value, got `{item}`"))
        values[key] = value
    return Principal(user=values, channel=channel)  # type: ignore[arg-type]


def _request(
    metrics: list[str],
    dimensions,
    filters,
    order_by,
    limit,
    as_of,
    rules_as_of=None,
    metric_filters=None,
    fill_periods: bool = False,
) -> QueryRequest:
    return QueryRequest(
        metrics=metrics,
        dimensions=dimensions or [],
        filters=filters or [],
        metric_filters=metric_filters or [],
        order_by=order_by or [],
        limit=limit,
        as_of=dt.date.fromisoformat(as_of) if as_of else None,
        rules_as_of=dt.date.fromisoformat(rules_as_of) if rules_as_of else None,
        fill_periods=fill_periods,
    )


DimOpt = Annotated[list[str] | None, typer.Option("--by", "-b", help="Dimensions to group by.")]
WhereOpt = Annotated[list[str] | None, typer.Option("--where", "-w", help="Filter expressions.")]
MetricFilterOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--metric-filter",
        help=(
            "Keep only the rows where a requested metric meets a condition, after aggregation, "
            "such as `{revenue} > 1000`; repeatable (conditions are joined by AND)."
        ),
    ),
]
FillOpt = Annotated[
    bool,
    typer.Option(
        "--fill-periods",
        help=(
            "Return every period between the bounds of the date filter, including periods "
            "with no facts (counts 0, other metrics empty). Needs one time dimension at day, "
            "week or month grain and --where filters with both bounds on it."
        ),
    ),
]
OrderOpt = Annotated[
    list[str] | None, typer.Option("--order", help="Order by; `-` for descending.")
]
LimitOpt = Annotated[int | None, typer.Option("--limit", "-l")]
AsOfOpt = Annotated[str | None, typer.Option("--as-of", help="Reference date YYYY-MM-DD.")]
RulesAsOfOpt = Annotated[
    str | None,
    typer.Option(
        "--rules-as-of", help="Use the business rule versions in effect on this date (YYYY-MM-DD)."
    ),
]
AgentOpt = Annotated[bool, typer.Option(help="Query as an AI agent (MCP channel).")]


@app.command()
def init(
    directory: Annotated[Path, typer.Argument(help="Where to create the project.")] = Path("."),
    force: Annotated[bool, typer.Option(help="Overwrite existing files.")] = False,
    demo: Annotated[
        str, typer.Option(help="Example to start on: ecommerce (default) or tpch.")
    ] = "ecommerce",
) -> None:
    """Creates a starter project with an example model (e-commerce or TPC-H) and a local DuckDB
    source."""
    _write_project(directory, force=force, demo=demo)
    where = "" if directory == Path(".") else f"cd {directory} && "
    typer.secho("next steps:", bold=True)
    if demo == "tpch":
        typer.echo(f"  {where}cosmos demo-data --demo tpch   # TPC-H data into data/tpch.duckdb")
        typer.echo("  cosmos query revenue --by region.name --evidence")
        typer.echo("  cosmos explain metric:promo_revenue_share")
        return
    typer.echo(f"  {where}cosmos demo-data            # synthetic data into data/ecommerce.duckdb")
    typer.echo("  cosmos query revenue --by orders.status --evidence")
    typer.echo("  cosmos explain rule:active_customer")


def _write_project(directory: Path, *, force: bool, demo: str) -> None:
    """`cosmos init`'s work: writes the starter project and lists what it created."""
    from cosmos_semantic.starter import write_starter

    try:
        written = write_starter(directory, force=force, demo=demo)
    except errors.CosmosError as exc:
        _fail(exc)
    for path in written:
        typer.echo(f"  created {path}")


@app.command()
def explain(
    name: Annotated[
        str,
        typer.Argument(
            help="metric:x, rule:x, concept:x, team:x, system:x, process:x or a dimension."
        ),
    ],
    model: ModelOpt = Path("semantic"),
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Explains a member of the model: definition, owner, source systems, processes and logic."""
    from cosmos_semantic.catalog import Catalog

    try:
        out = Catalog(compile_project(load_project(model))).explain(name)
    except errors.CosmosError as exc:
        _fail(exc)
    if as_json:
        typer.echo(json.dumps(out, default=str, ensure_ascii=False, indent=2))
        return
    typer.secho(f"{out.get('kind')} {out.get('name')}", bold=True)
    for key, value in out.items():
        if key in ("kind", "name") or value in (None, [], {}, ""):
            continue
        if isinstance(value, dict | list):
            value = json.dumps(value, default=str, ensure_ascii=False)
        typer.echo(f"  {key:15} {value}")


GithubOpt = Annotated[
    bool,
    typer.Option(
        "--github",
        help="Print each error and warning as a GitHub Actions annotation (for CI).",
    ),
]


def _escape_data(text: str) -> str:
    """A workflow command's message, escaped as GitHub Actions reads it back."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(text: str) -> str:
    """A workflow command's property value (file, title), escaped like a message plus `:`
    and `,`, which separate properties."""
    return _escape_data(text).replace(":", "%3A").replace(",", "%2C")


def _display_path(path: Path) -> str:
    """A path relative to the working directory when it is under it, with `/` separators:
    GitHub matches annotation files against paths from the repository root."""
    resolved = path.resolve()
    with contextlib.suppress(ValueError):
        return resolved.relative_to(Path.cwd().resolve()).as_posix()
    return resolved.as_posix()


def _annotation(
    severity: str,
    message: str,
    *,
    file: Path | None = None,
    line: int | None = None,
    title: str | None = None,
) -> str:
    """One GitHub Actions annotation: ``::error file=…,line=…,title=…::message``."""
    props = []
    if file is not None:
        props.append(f"file={_escape_property(_display_path(file))}")
        if line is not None:
            props.append(f"line={line}")
    if title:
        props.append(f"title={_escape_property(title)}")
    head = f"{severity} {','.join(props)}" if props else severity
    return f"::{head}::{_escape_data(message)}"


def _issue_dicts(issues, model: Path) -> list[dict]:
    """Issues as dicts, with the YAML file and line of the member when a file declares it."""
    from cosmos_semantic.loader import locate_members, member_source

    members = locate_members(model) if issues else {}
    out = []
    for issue in issues:
        item = {"severity": issue.severity, "member": issue.location, "message": issue.message}
        source = member_source(issue.location, members)
        if source is not None:
            item["file"] = _display_path(source[0])
            item["line"] = source[1]
        out.append(item)
    return out


def _source_dialects(path: Path) -> dict[str | None, str]:
    """Each data source's SQL dialect from a connections file, by name, and under ``None``
    the default source's (``default:``, or the only source), which answers a model without
    ``data_source`` as ``cosmos check`` does. Only ``type`` is read: no environment variable
    is expanded and nothing is opened, so ``cosmos validate`` works without credentials. A
    source without a known ``type`` (as ``cosmos check`` refuses it), or a ``default:`` that
    names no source, is refused rather than read as standard SQL without a word."""
    import yaml

    from cosmos_semantic.connectors import DIALECTS

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError) as exc:
        reason = getattr(exc, "strerror", None) or type(exc).__name__
        raise typer.BadParameter(
            f"cannot read {path}: {reason}", param_hint="--connections"
        ) from None
    except yaml.YAMLError as exc:
        # Never the YAML error's text: it quotes the line, which can hold a password.
        reason = "not valid YAML"
        mark = getattr(exc, "problem_mark", None)
        if mark is not None:
            reason += f" (line {mark.line + 1}, column {mark.column + 1})"
        raise typer.BadParameter(
            f"cannot read {path}: {reason}", param_hint="--connections"
        ) from None
    sources = raw.get("data_sources") if isinstance(raw, dict) else None
    if not isinstance(sources, dict) or not sources:
        raise typer.BadParameter(f"{path} names no data_sources", param_hint="--connections")
    out: dict[str | None, str] = {}
    for name, config in sources.items():
        kind = config.get("type") if isinstance(config, dict) else None
        if not isinstance(kind, str) or kind not in DIALECTS:
            # Never the value itself: a misplaced line could hold a secret.
            raise typer.BadParameter(
                f"{path}: data source `{name}` has no known `type` (one of: "
                f"{', '.join(sorted(DIALECTS))})",
                param_hint="--connections",
            )
        out[str(name)] = DIALECTS[kind]
    default = raw.get("default")
    if default is not None and str(default) not in out:
        raise typer.BadParameter(
            f"{path}: `default` names no data source (sources: {', '.join(map(str, sources))})",
            param_hint="--connections",
        )
    default = default or (next(iter(sources)) if len(sources) == 1 else None)
    if default is not None:
        out[None] = out[str(default)]
    return out


def _connection_file_issues(path: Path) -> list:
    """The `files` of each DuckDB source (DEC-161), checked as connecting would check them: a
    URL, a glob, a path outside the connections file's folder or a missing file is an error.
    Nothing is opened. A path that needs an unset environment variable is a warning."""
    import yaml

    from cosmos_semantic.compiler import Issue
    from cosmos_semantic.connectors import _expand_env, resolve_file

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    issues: list = []
    for name, config in (raw.get("data_sources") or {}).items():
        files = config.get("files") if isinstance(config, dict) else None
        if files is None:
            continue
        where = f"connections:{name}"
        if config.get("type") != "duckdb":
            issues.append(Issue("error", where, "`files` is only valid for `type: duckdb`"))
            continue
        if not isinstance(files, dict):
            issues.append(Issue("error", where, "`files` must map table names to file paths"))
            continue
        for table, file in files.items():
            location = f"{where}.files.{table}"
            if not isinstance(file, str):
                issues.append(Issue("error", location, "the path must be a string"))
                continue
            # Messages show the path as written in the YAML, never the expanded value: an
            # environment variable can hold anything.
            written = f" (written as `{file}`)"
            try:
                expanded = _expand_env(file)
            except errors.ModelError as exc:
                issues.append(Issue("warning", location, f"not checked: {exc}{written}"))
                continue
            try:
                resolve_file(str(table), expanded, path.resolve().parent)
            except errors.CosmosError as exc:
                message = str(exc).removeprefix("connections: ")
                issues.append(Issue("error", location, message + written))
    return issues


def _load_failure_issues(exc: Exception, model: Path) -> list[dict]:
    """The issues behind a model that does not load or compile: a file that cannot be read,
    the model's validation errors, or the error itself."""
    from cosmos_semantic.loader import ModelFileError

    if isinstance(exc, ModelFileError):
        message = str(exc).removeprefix(f"{exc.file}: ")
        return [
            {
                "severity": "error",
                "member": None,
                "message": message,
                "file": _display_path(exc.file),
            }
        ]
    if isinstance(exc, errors.ModelError):
        with contextlib.suppress(Exception):
            issues = compile_project(load_project(model), strict=False).issues
            found = _issue_dicts([i for i in issues if i.severity == "error"], model)
            if found:
                return found
    return [{"severity": "error", "member": None, "message": str(exc)}]


def _print_annotations(issues: list[dict]) -> None:
    for issue in issues:
        file = issue.get("file")
        typer.echo(
            _annotation(
                issue["severity"],
                issue["message"],
                file=Path(file) if file else None,
                line=issue.get("line"),
                title=issue.get("member"),
            )
        )


def _exclusive(as_json: bool, github: bool) -> None:
    if as_json and github:
        raise typer.BadParameter("use --json or --github, not both")


@app.command()
def validate(
    model: ModelOpt = Path("semantic"),
    as_json: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Print the issues as JSON: severity, member, message and the YAML file.",
        ),
    ] = False,
    github: GithubOpt = False,
    connections: Annotated[
        Path | None,
        typer.Option(
            "--connections",
            "-c",
            help="connections.yml file. Only each data source's `type` and a DuckDB source's "
            "`files` are read (nothing is opened, no environment variable is needed), so an "
            "alert's filters are read in the SQL dialect of the source its metric lives on, as "
            "`cosmos check` reads them, and a file that is missing, outside the connections "
            "file's folder, a URL or a glob is reported.",
        ),
    ] = None,
) -> None:
    """Validates the model: references, entities, join paths and row filters."""
    _exclusive(as_json, github)
    dialects = _source_dialects(connections) if connections is not None else None
    file_issues = _connection_file_issues(connections) if connections is not None else []
    try:
        graph = compile_project(load_project(model), strict=False)
    except errors.CosmosError as exc:
        if as_json or github:
            issues = _load_failure_issues(exc, model)
            if as_json:
                report = {"ok": False, "models": None, "measures": None, "metrics": None}
                typer.echo(json.dumps({**report, "issues": issues}, ensure_ascii=False, indent=2))
                raise typer.Exit(1) from exc
            _print_annotations(issues)
        _fail(exc)
    from cosmos_semantic.alerts import alert_issues
    from cosmos_semantic.evidence import row_filter_gaps
    from cosmos_semantic.formats import percent_format_issues
    from cosmos_semantic.readiness import verified_question_issues

    # Row filters a model with measures does not reach (DEC-83): warnings, never errors.
    graph.issues.extend(row_filter_gaps(graph))
    # Percent formats on metrics that already multiply by 100 (DEC-172): warnings too.
    graph.issues.extend(percent_format_issues(graph))
    # Verified questions an agent could not ask (DEC-104) and alerts that cannot be checked
    # (DEC-110); planned only on a valid model.
    if not any(i.severity == "error" for i in graph.issues):
        graph.issues.extend(verified_question_issues(graph))
        graph.issues.extend(alert_issues(graph, dialects))
    # The connections file's DuckDB `files` (DEC-161).
    graph.issues.extend(file_issues)
    ok = not any(i.severity == "error" for i in graph.issues)
    if as_json:
        report = {
            "ok": ok,
            "models": len(graph.models),
            "measures": len(graph.measure_owner),
            "metrics": len(graph.metrics),
            "issues": _issue_dicts(graph.issues, model),
        }
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        if not ok:
            raise typer.Exit(1)
        return
    if github:
        _print_annotations(_issue_dicts(graph.issues, model))
    else:
        for issue in graph.issues:
            color = typer.colors.RED if issue.severity == "error" else typer.colors.YELLOW
            typer.secho(str(issue), fg=color)
    if not ok:
        raise typer.Exit(1)
    typer.secho(
        f"ok: {len(graph.models)} models, {len(graph.measure_owner)} measures, "
        f"{len(graph.metrics)} metrics",
        fg=typer.colors.GREEN,
    )


@app.command()
def schema(
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
) -> None:
    """Generates the JSON Schema of the v1 authoring format."""
    from cosmos_semantic.spec import json_schema

    text = json.dumps(json_schema(), indent=2, ensure_ascii=False) + "\n"
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8", newline="\n")
        typer.echo(f"schema written to {output}")
    else:
        sys.stdout.write(text)


@app.command()
def sql(
    metrics: Annotated[list[str], typer.Argument(help="Metrics or measures.")],
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
    dimension: DimOpt = None,
    filter: WhereOpt = None,
    metric_filter: MetricFilterOpt = None,
    order_by: OrderOpt = None,
    limit: LimitOpt = None,
    as_of: AsOfOpt = None,
    rules_as_of: RulesAsOfOpt = None,
    fill_periods: FillOpt = False,
    user: UserOpt = None,
    agent: AgentOpt = False,
) -> None:
    """Shows the SQL the engine generates, without running it."""
    try:
        engine = Engine.from_paths(model, load_connections(connections))
        compiled = engine.compile(
            _request(
                metrics,
                dimension,
                filter,
                order_by,
                limit,
                as_of,
                rules_as_of,
                metric_filter,
                fill_periods,
            ),
            _principal(user, "mcp" if agent else "cli"),
        )
    except errors.CosmosError as exc:
        _fail(exc)
    typer.echo(compiled.sql)


@app.command()
def query(
    metrics: Annotated[list[str], typer.Argument(help="Metrics or measures.")],
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
    dimension: DimOpt = None,
    filter: WhereOpt = None,
    metric_filter: MetricFilterOpt = None,
    order_by: OrderOpt = None,
    limit: LimitOpt = None,
    as_of: AsOfOpt = None,
    rules_as_of: RulesAsOfOpt = None,
    fill_periods: FillOpt = False,
    user: UserOpt = None,
    agent: AgentOpt = False,
    show_sql: Annotated[bool, typer.Option("--show-sql")] = False,
    evidence: Annotated[
        bool, typer.Option("--evidence", help="Print the evidence envelope after the result.")
    ] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print rows and evidence as JSON.")
    ] = False,
    as_csv: Annotated[
        bool, typer.Option("--csv", help="Print rows as CSV (header + one row per result row).")
    ] = False,
) -> None:
    """Runs a metrics request on the data source.

    Set COSMOS_AUDIT_LOG to a .jsonl file to record the query for `cosmos replay`.

    Example:

        cosmos query revenue average_order_value --by orders.status --csv

        cosmos query revenue --by customers.state --metric-filter "{revenue} > 1000"

        cosmos query order_count --by orders.ordered_at__day --fill-periods
        --where "{orders.ordered_at} >= '2026-01-01'" --where "{orders.ordered_at} < '2026-02-01'"
    """
    from cosmos_semantic.service import SemanticService

    if as_csv and as_json:
        _fail(ValueError("use either --csv or --json"))
    try:
        engine = Engine.from_paths(model, load_connections(connections))
        result = SemanticService(engine).query(
            _request(
                metrics,
                dimension,
                filter,
                order_by,
                limit,
                as_of,
                rules_as_of,
                metric_filter,
                fill_periods,
            ),
            _principal(user, "mcp" if agent else "cli"),
        )
    except errors.CosmosError as exc:
        _fail(exc)
    if as_json:
        typer.echo(json.dumps(result, default=str, ensure_ascii=False, indent=2))
        return
    if as_csv:
        sys.stdout.write(_csv_text(result))
        typer.secho(
            f"{len(result['rows'])} rows  query_id={result['evidence']['query_id']}",
            fg=typer.colors.BRIGHT_BLACK,
            err=True,
        )
        if evidence:
            _print_evidence(result["evidence"], out=lambda s: typer.echo(s, err=True))
        return
    if show_sql:
        typer.secho(result["evidence"]["sql"]["text"], fg=typer.colors.BRIGHT_BLACK, err=True)
    rows = result["rows"]
    names = [c["name"] for c in result["columns"]]
    widths = [max([len(n)] + [len(_fmt(r[n])) for r in rows]) for n in names]
    typer.echo("  ".join(n.ljust(w) for n, w in zip(names, widths, strict=True)))
    typer.echo("  ".join("-" * w for w in widths))
    for row in rows:
        typer.echo("  ".join(_fmt(row[n]).ljust(w) for n, w in zip(names, widths, strict=True)))
    typer.secho(
        f"{len(rows)} rows  query_id={result['evidence']['query_id']}",
        fg=typer.colors.BRIGHT_BLACK,
        err=True,
    )
    if evidence:
        _print_evidence(result["evidence"])


def _csv_text(result: dict) -> str:
    """Render a query result as CSV: column names as header, then one row
    per result row, with values exactly as the engine returns them (no
    thousands separators or fixed decimals); None becomes an empty field."""
    names = [c["name"] for c in result["columns"]]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(names)
    for row in result["rows"]:
        writer.writerow(["" if row[n] is None else row[n] for n in names])
    return buf.getvalue()


def _period(option: str, text: str) -> dict[str, dt.date]:
    """A ``START..END`` period of ISO dates, both included, as `explain_change` takes it."""
    start, sep, end = text.partition("..")
    try:
        if not sep:
            raise ValueError
        return {"start": dt.date.fromisoformat(start), "end": dt.date.fromisoformat(end)}
    except ValueError:
        _fail(
            ValueError(
                f"{option} expects START..END with ISO dates, such as "
                f"2026-10-01..2026-10-31; got `{text}`"
            )
        )
        raise  # unreachable: _fail exits


def _change_rows(result: dict) -> list[dict]:
    """The rows of an `explain_change` answer, one per dimension value in the ranked order
    the service returns (largest contribution first), then the dimension's `other` row and
    its `row_filter_gap` row (DEC-119), when the answer has them."""
    rows = []
    for split in result["breakdowns"]:
        for rank, item in enumerate(split["values"], start=1):
            rows.append({"dimension": split["dimension"], "rank": rank, **_flat(item)})
        other = split["other"]
        if other:
            keys = ("before", "after", "change", "share_of_change", "effects")
            rows.append(
                {
                    "dimension": split["dimension"],
                    "rank": "other",
                    "value": f"({other['values']} more)",
                    **_flat({k: other[k] for k in keys if k in other}),
                    "present_in": [],
                }
            )
        gap = split.get("row_filter_gap")
        if gap:
            # The part of the totals a row filter keeps out of the split (DEC-119): no rate
            # and mix effects, since its rows are not in the grouped queries.
            rows.append(
                {
                    "dimension": split["dimension"],
                    "rank": "row_filter_gap",
                    "value": "(outside the row filter)",
                    **{k: gap[k] for k in ("before", "after", "change", "share_of_change")},
                    "rate_effect": None,
                    "mix_effect": None,
                    "present_in": [],
                }
            )
    return rows


def _flat(item: dict) -> dict:
    """A value of a split with its rate and mix effects (DEC-84) as columns of their own."""
    effects = item.get("effects")
    out = {k: v for k, v in item.items() if k != "effects"}
    if effects:
        out |= {"rate_effect": effects["rate"], "mix_effect": effects["mix"]}
    return out


CHANGE_COLUMNS = ["dimension", "rank", "value", "before", "after", "change", "share_of_change"]
# The columns a ratio's or an average's answer adds (DEC-84).
EFFECT_COLUMNS = ["rate_effect", "mix_effect"]


def _change_csv(result: dict) -> str:
    """An `explain_change` answer as CSV: a header, then one row per dimension value, ranked
    as the text table, with values exactly as the service returns them; a ratio or an average
    adds its rate and mix effects."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    columns = CHANGE_COLUMNS + (EFFECT_COLUMNS if "decomposition" in result else [])
    writer.writerow(columns)
    for row in _change_rows(result):
        writer.writerow(["" if row[c] is None else row[c] for c in columns])
    return buf.getvalue()


def _signed(value) -> str:
    text = _fmt(value)
    return f"+{text}" if isinstance(value, int | float) and value > 0 else text


def _share(value) -> str:
    return "" if value is None else f"{value * 100:+.1f}%"


def _print_change(result: dict) -> None:
    """The text form of an `explain_change` answer: the periods' values and the change, then
    one ranked table per dimension."""
    before, after = result["before"], result["after"]
    typer.echo(
        f"{result['metric']}  {before['start']}..{before['end']} -> "
        f"{after['start']}..{after['end']}  ({result['time_dimension']})"
    )
    typer.echo(
        f"  before {_fmt(before['value'])}  after {_fmt(after['value'])}  "
        f"change {_signed(result['change'])} ({_share(result['relative_change']) or 'n/a'})"
    )
    shift_share = "decomposition" in result
    if shift_share:
        parts = result["decomposition"]
        typer.echo(
            f"  rate and mix effects ({parts['method']}) of `{parts['numerator']}` "
            f"over `{parts['denominator']}`"
        )
    names = ["#", "value", "before", "after", "change", "share"]
    names += ["rate", "mix"] if shift_share else []
    for split in result["breakdowns"]:
        rows = [
            [
                str(r["rank"]),
                _fmt(r["value"]),
                _fmt(r["before"]),
                _fmt(r["after"]),
                _signed(r["change"]),
                _share(r["share_of_change"]),
            ]
            + ([_signed(r["rate_effect"]), _signed(r["mix_effect"])] if shift_share else [])
            for r in _change_rows({"breakdowns": [split]})
        ]
        widths = [max([len(n)] + [len(r[i]) for r in rows]) for i, n in enumerate(names)]
        # Text left, numbers right.
        align = [str.rjust, str.ljust] + [str.rjust] * (len(names) - 2)
        typer.echo("")
        count = split["value_count"]
        typer.echo(f"{split['dimension']}  ({count} value{'' if count == 1 else 's'})")
        typer.echo("  ".join(a(n, w) for a, n, w in zip(align, names, widths, strict=True)))
        typer.echo("  ".join("-" * w for w in widths))
        for row in rows:
            typer.echo("  ".join(a(v, w) for a, v, w in zip(align, row, widths, strict=True)))


def _print_change_summary(ev: dict, out=typer.echo) -> None:
    """The check and the four `query_id`s of an `explain_change` answer."""
    checks = ev["checks"]
    by_dim = checks["contributions"]["by_dimension"]
    status = "passed" if checks["contributions_sum_to_total"] else "FAILED"
    out(
        f"contributions_sum_to_total {status}  total change "
        f"{_signed(checks['contributions']['total_change'])}  "
        + "  ".join(f"{d}: sum {_signed(c['sum'])}" for d, c in by_dim.items())
        + (
            f"  row_filter_gap {_signed(checks['contributions']['row_filter_gap'])}"
            if "row_filter_gap" in checks["contributions"]
            else ""
        )
    )
    out("query_ids " + "  ".join(f"{side}={qid}" for side, qid in ev["query_ids"].items()))


@app.command("explain-change")
def explain_change(
    metric: Annotated[
        str,
        typer.Argument(
            help=(
                "A simple metric over a sum or count measure, or such a measure; or a ratio "
                "of two of those, or an avg measure, split into rate and mix effects too."
            )
        ),
    ],
    before: Annotated[
        str,
        typer.Option(
            "--before", help="The period compared against: START..END, ISO dates, both included."
        ),
    ],
    after: Annotated[
        str,
        typer.Option(
            "--after", help="The period whose change is explained: START..END, ISO dates."
        ),
    ],
    dimension: Annotated[
        list[str] | None,
        typer.Option("--by", "-b", help="Dimensions to split the change by; repeatable."),
    ] = None,
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
    filter: WhereOpt = None,
    time_dimension: Annotated[
        str | None,
        typer.Option(
            "--time-dimension",
            help="The time dimension the periods apply to; default: the only one of the model.",
        ),
    ] = None,
    limit: Annotated[
        int | None,
        typer.Option(
            "--limit", "-l", help="Values per dimension (default 20); the rest go to `other`."
        ),
    ] = None,
    as_of: AsOfOpt = None,
    rules_as_of: RulesAsOfOpt = None,
    user: UserOpt = None,
    agent: AgentOpt = False,
    evidence: Annotated[
        bool,
        typer.Option("--evidence", help="Print the evidence of the four queries after the result."),
    ] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the answer and its evidence as JSON.")
    ] = False,
    as_csv: Annotated[
        bool,
        typer.Option("--csv", help="Print the splits as CSV (header + one row per value)."),
    ] = False,
) -> None:
    """Explains why a metric changed between two periods: the change split by the values of
    each dimension, largest contribution first. The same answer as the MCP tool
    `explain_change` and `POST /v1/explain-change`, with the same row filters.

    Example:

        cosmos explain-change revenue --before 2026-10-01..2026-10-31
        --after 2026-11-01..2026-11-30 --by customers.region -u region=Midwest
    """
    from cosmos_semantic.service import ChangeRequest, SemanticService

    if as_csv and as_json:
        _fail(ValueError("use either --csv or --json"))
    periods = {"before": _period("--before", before), "after": _period("--after", after)}
    dates = {}
    for option, value in (("--as-of", as_of), ("--rules-as-of", rules_as_of)):
        try:
            dates[option] = dt.date.fromisoformat(value) if value else None
        except ValueError:
            _fail(ValueError(f"{option} expects an ISO date (YYYY-MM-DD), got `{value}`"))
    try:
        change = ChangeRequest(
            metric=metric,
            before=periods["before"],
            after=periods["after"],
            dimensions=dimension or [],
            time_dimension=time_dimension,
            filters=filter or [],
            limit=limit,
            as_of=dates["--as-of"],
            rules_as_of=dates["--rules-as-of"],
        )
        engine = Engine.from_paths(model, load_connections(connections))
        result = SemanticService(engine).explain_change(
            change, _principal(user, "mcp" if agent else "cli")
        )
    except errors.CosmosError as exc:
        _fail(exc)
    ev = result["evidence"]

    def err(text: str) -> None:
        typer.secho(text, fg=typer.colors.BRIGHT_BLACK, err=True)

    if as_json:
        typer.echo(json.dumps(result, default=str, ensure_ascii=False, indent=2))
        return
    if as_csv:
        sys.stdout.write(_change_csv(result))
        _print_change_summary(ev, out=err)
    else:
        _print_change(result)
        typer.echo("")
        _print_change_summary(ev)
        for caveat in ev["caveats"]:
            typer.echo(f"  note    {caveat}")
    if not ev["checks"]["contributions_sum_to_total"]:
        typer.secho(
            "warning: the splits do not add up to the change; see the notes",
            fg=typer.colors.YELLOW,
            err=True,
        )
    if evidence:
        out = (lambda s: typer.echo(s, err=True)) if as_csv else typer.echo
        for envelope in ev["queries"].values():
            _print_evidence(envelope, out=out)


def _print_evidence(ev: dict, out=typer.echo) -> None:
    out("")
    out(f"evidence  {ev['query_id']}")
    out(f"  model   {ev['model_hash'][:16]}  engine {ev['engine_version']}")
    out(
        f"  as of   {ev['as_of']} ({ev['timezone']})  source {ev['data_source']['name']} "
        f"({ev['data_source']['dialect']})"
    )
    out(
        f"  who     {ev['principal']['subject'] or '-'} via {ev['principal']['channel']} "
        f"{ev['principal']['user_context'] or ''}"
    )
    for m in ev["metrics"]:
        out(f"  metric  {m['name']} = {m['formula']}")
    for r in ev["rules"]:
        out(
            f"  rule    {r['name']} ({r['kind']}, {', '.join(r['used_as'])}) owner={r['owner']} "
            f"since={r['effective_from']}{'' if r['current_version'] else ' (earlier version)'} "
            f"tests={r['tests']['status']} {r['tests']['passed']}/{r['tests']['total']}"
        )
    for f in ev["policies"]["row_filters"]:
        out(f"  policy  {f['model']}.{f['name']}: {f['filter']} {f['user_fields']}")
    for f in ev.get("metric_filters", []):
        out(f"  kept    {f['text']} (metric filter, after aggregation)")
    if ev.get("filled_periods"):
        filled = ev["filled_periods"]
        out(f"  filled  every {filled['grain']} of {filled['dimension']} between the bounds")
    out(f"  lineage {', '.join(ev['lineage']['models'])}")
    out(
        f"  sql     {ev['sql']['hash'][:16]}  result {ev['result']['hash'][:16]} "
        f"({ev['result']['row_count']} rows)"
    )
    for c in ev["caveats"]:
        out(f"  note    {c}")


@app.command()
def replay(
    query_id: Annotated[str, typer.Argument(help="query_id from the audit log.")],
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
    audit: Annotated[
        Path | None, typer.Option("--audit", help="Audit log (.jsonl); default: COSMOS_AUDIT_LOG.")
    ] = None,
) -> None:
    """Re-runs an audited query and tells whether the model, the SQL or the data changed."""
    from cosmos_semantic.service import SemanticService

    try:
        engine = Engine.from_paths(model, load_connections(connections))
        report = SemanticService(engine, audit_path=audit).replay(query_id)
    except errors.CosmosError as exc:
        _fail(exc)
    color = typer.colors.GREEN if report["verdict"] == "identical" else typer.colors.YELLOW
    typer.secho(f"{report['verdict']}: {report['explanation']}", fg=color)
    for key, same in report["matches"].items():
        typer.echo(
            f"  {key:12} {'same' if same else 'differs'}  "
            f"{str(report['original'][key])[:16]} -> {str(report['replayed'][key])[:16]}"
        )


@app.command()
def verify(
    answer: Annotated[
        Path,
        typer.Argument(
            help=(
                "An answer (REST, MCP or `cosmos query --json`), an evidence envelope (JSON), "
                "or an answer CSV (the console's download) with --evidence."
            )
        ),
    ],
    public_key: Annotated[
        Path,
        typer.Option("--public-key", "-k", help="The server's Ed25519 public key (PEM)."),
    ],
    evidence: Annotated[
        Path | None,
        typer.Option(
            "--evidence",
            "-e",
            help=(
                "The evidence of an answer CSV: the console's evidence download, or the "
                "answer as JSON. With it, ANSWER is read as CSV."
            ),
        ),
    ] = None,
) -> None:
    """Checks a signed answer offline (DEC-101): the evidence signature, and the result hash
    recomputed from the rows when the file has them. Needs no data source.

    A CSV answer (DEC-115), such as the console's "Download CSV", is checked with its evidence
    file: `cosmos verify answer.csv --evidence answer-evidence.json --public-key key.pub`.

    The public key must come from the server's operator through a channel you trust: the
    command does not compare it with the envelope's `key_id`, which is only a label.

    Exit codes: 0 the signature is valid and the rows match the signed `result.hash`;
    1 the evidence is unsigned, the signature is invalid, the evidence JSON repeats a key in
    an object, or the rows do not match (a CSV whose header, a row or a value was changed); 2 a file or the key cannot be read; 3 the
    signature is valid but the rows are NOT verified (the file has no rows, or not all of
    them, such as a CSV cut at the row limit, or they do not match while holding values the
    file cannot carry exactly: nulls that may be a NaN or infinity the server hashed, which
    JSON and CSV cannot carry, and, in a CSV, empty cells that may be null or empty text).

    Example:

        cosmos verify answer.json --public-key key.pub
        cosmos verify answer.csv --evidence answer-evidence.json --public-key key.pub
    """
    from cosmos_semantic.evidence import (
        DuplicateKeyError,
        SignatureError,
        csv_rows_match_result_hash,
        load_public_key,
        loads_evidence,
        read_csv_answer,
        rows_match_result_hash,
        signature_valid,
    )

    def stop(message: str, code: int) -> NoReturn:
        typer.secho(message, fg=typer.colors.RED, err=True)
        raise typer.Exit(code)

    def load(path: Path) -> tuple[dict, object, dict]:
        """The envelope, the rows (None when absent) and the whole JSON document."""
        try:
            data = loads_evidence(path.read_text(encoding="utf-8"))
        except DuplicateKeyError as exc:  # DEC-193: one reading for every parser
            stop(f'invalid: {path}: evidence JSON has a duplicate key: "{_printable(exc.key)}"', 1)
        except (OSError, UnicodeDecodeError, ValueError):
            stop(f"error: cannot read {path} as JSON", 2)
        if isinstance(data, dict) and isinstance(data.get("evidence"), dict):
            return data["evidence"], data.get("rows"), data
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            return data, None, data  # the console's "Download evidence" file (DEC-94)
        stop(f"error: {path} is neither an answer nor an evidence envelope", 2)

    if evidence is None and answer.suffix.lower() == ".csv":
        stop(f"error: {answer} is a CSV; give its evidence with --evidence", 2)
    if evidence is not None and answer.suffix.lower() == ".json":
        stop(
            f"error: with --evidence, {answer} must be the answer CSV; verify a JSON answer "
            "without --evidence",
            2,
        )
    table: tuple[list[str], list[list[str]]] | None = None
    if evidence is not None:
        envelope, _, data = load(evidence)
        rows = None
        try:
            table = read_csv_answer(answer.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError):
            stop(f"error: cannot read {answer} as UTF-8 text", 2)
        except ValueError as exc:
            stop(f"error: cannot read {answer} as CSV: {exc}", 2)
    else:
        envelope, rows, data = load(answer)
    try:
        pem = public_key.read_bytes()
    except OSError:
        stop(f"error: cannot read the public key {public_key}", 2)
    try:
        key = load_public_key(pem)
    except SignatureError as exc:
        stop(f"error: {exc}", 2)
    try:
        valid = signature_valid(envelope, key)
    except SignatureError as exc:
        stop(f"invalid: {exc}", 1)
    signature = envelope["signature"]
    key_id = _printable(signature.get("key_id"))
    if not valid:
        stop(
            f"invalid: the signature (key_id {key_id}) does not match: the "
            "evidence was changed after it was signed, or it was signed with another key",
            1,
        )
    result = envelope.get("result") or {}
    typer.secho(
        f"signature valid  key_id={key_id}  query_id={_printable(envelope.get('query_id'))}",
        fg=typer.colors.GREEN,
    )
    signed_hash = _printable(result.get("hash"))[:16]
    if table is not None:
        check = csv_rows_match_result_hash(envelope, *table)
        detail = _printable(check.detail, limit=1000)
        if check.status == "truncated":
            stop(
                f"rows NOT verified: {detail}, so result_hash {signed_hash} was not recomputed",
                3,
            )
        if check.status == "unverifiable":
            stop(
                f"rows NOT verified: the CSV does not match the signed result_hash "
                f"{signed_hash}, and it may have lost what the server hashed: {detail}; a "
                "change cannot be told apart",
                3,
            )
        if check.status != "match":
            stop(
                f"invalid: the CSV does not match the signed result_hash {signed_hash}: {detail}", 1
            )
        typer.secho(f"result_hash matches the {check.rows} rows of the CSV", fg=typer.colors.GREEN)
        return
    if not isinstance(rows, list):
        stop(
            f"rows NOT verified: the file has no rows (an evidence file), so result_hash "
            f"{signed_hash} was not recomputed; verify the full answer to check the rows",
            3,
        )
    if data.get("truncated") or len(rows) != result.get("row_count"):
        stop(
            f"rows NOT verified: the file has {len(rows)} of "
            f"{_printable(result.get('row_count'))} rows, so result_hash {signed_hash} was "
            "not recomputed",
            3,
        )
    if not rows_match_result_hash(envelope, rows):
        if any(isinstance(row, dict) and None in row.values() for row in rows):
            # The server hashes NaN and infinity as they are, while JSON carries null for them,
            # so a mismatch with nulls in the rows cannot be told from a change.
            stop(
                f"rows NOT verified: they do not match the signed result_hash {signed_hash}, "
                "and they contain nulls; a NaN or infinity the server hashed is null in JSON "
                "(non-finite values are not representable in JSON), so a change cannot be "
                "told apart",
                3,
            )
        stop(
            f"invalid: the {len(rows)} rows do not match the signed result_hash "
            f"{signed_hash}: the rows were changed",
            1,
        )
    typer.secho(f"result_hash matches the {len(rows)} rows", fg=typer.colors.GREEN)


def _printable(value: object, limit: int = 200) -> str:
    """A value from an untrusted file, safe to print: control and format characters (escape
    sequences, line breaks, bidirectional overrides) become `?`, and long text is cut."""
    import unicodedata

    text = str(value)[:limit]
    return "".join("?" if unicodedata.category(c).startswith("C") else c for c in text)


def _fmt(value) -> str:
    if isinstance(value, float):
        return f"{value:,.2f}"
    if isinstance(value, dt.datetime) and value.time() == dt.time():
        return value.date().isoformat()
    return "" if value is None else str(value)


@app.command("demo-data")
def demo_data_cmd(
    target: Annotated[
        str, typer.Option(help="Data source in connections.yml, or `parquet:<folder>`.")
    ] = "local",
    connections: ConnOpt = Path("connections.yml"),
    customers: Annotated[int, typer.Option(help="Number of customers; orders = 3x.")] = 2_000,
    seed: int = 42,
    anchor: Annotated[
        str | None, typer.Option(help="Anchor date YYYY-MM-DD; default: today.")
    ] = None,
    locale: Annotated[
        str, typer.Option(help="en_US (default) or pt_BR (Brazilian data with CPF).")
    ] = "en_US",
    demo: Annotated[
        str,
        typer.Option(
            help="ecommerce (default, synthetic data) or tpch (DuckDB's TPC-H generator; "
            "a duckdb data source only)."
        ),
    ] = "ecommerce",
    scale_factor: Annotated[
        float, typer.Option(help="TPC-H scale factor (--demo tpch); 0.01 is 60,000 lines.")
    ] = 0.01,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="--demo tpch: drop tables of a TPC-H name (orders, customer, ...) that an "
            "earlier `demo-data --demo tpch` did not make.",
        ),
    ] = False,
) -> None:
    """Generates the demo data (e-commerce or TPC-H) and loads it into a data source."""
    _load_demo_data(
        demo,
        target,
        connections,
        customers=customers,
        seed=seed,
        anchor=anchor,
        locale=locale,
        scale_factor=scale_factor,
        force=force,
    )


def _load_demo_data(
    demo: str,
    target: str,
    connections: Path,
    *,
    customers: int = 2_000,
    seed: int = 42,
    anchor: str | None = None,
    locale: str = "en_US",
    scale_factor: float = 0.01,
    force: bool = False,
) -> None:
    """`cosmos demo-data`'s work, shared with `cosmos serve --demo`."""
    from cosmos_semantic import demo_data, demos

    if demo not in demos.DEMOS:
        _fail(errors.ModelError(f"unknown demo `{demo}`; choose one of: {', '.join(demos.DEMOS)}"))
    if demo == "tpch":
        _load_tpch(target, connections, scale_factor, force=force)
        return
    tables = demo_data.generate(
        customers,
        seed=seed,
        anchor=dt.date.fromisoformat(anchor) if anchor else None,
        locale=locale,
    )
    if target.startswith("parquet:"):
        for path in demo_data.write_parquet(tables, target.split(":", 1)[1]):
            typer.echo(f"wrote {path}")
        return
    try:
        config = load_connections(connections).data_sources[target]
    except KeyError:
        _fail(errors.ModelError(f"data source `{target}` is not in {connections}"))
    except errors.CosmosError as exc:
        _fail(exc)
    if config.path:
        Path(config.path).parent.mkdir(parents=True, exist_ok=True)
    connector = connect(config)
    try:
        demo_data.load(connector, tables)
    finally:
        connector.close()
    counts = ", ".join(f"{n}={t.num_rows}" for n, t in tables.items())
    typer.secho(f"data loaded into `{target}`: {counts}", fg=typer.colors.GREEN)


def _load_tpch(target: str, connections: Path, scale_factor: float, *, force: bool) -> None:
    from cosmos_semantic import demos

    if target.startswith("parquet:"):
        _fail(errors.ModelError("--demo tpch loads into a duckdb data source, not parquet"))
    try:
        config = load_connections(connections).data_sources[target]
    except KeyError:
        _fail(errors.ModelError(f"data source `{target}` is not in {connections}"))
    except errors.CosmosError as exc:
        _fail(exc)
    if config.type != "duckdb":
        _fail(
            errors.ModelError(
                f"--demo tpch needs a duckdb data source; `{target}` is {config.type}"
            )
        )
    if config.path:
        Path(config.path).parent.mkdir(parents=True, exist_ok=True)
    connector = connect(config)
    try:
        counts = demos.load_tpch(connector, scale_factor, force=force)
    except errors.CosmosError as exc:
        _fail(exc)
    finally:
        connector.close()
    summary = ", ".join(f"{n}={c}" for n, c in counts.items())
    typer.secho(f"TPC-H data loaded into `{target}`: {summary}", fg=typer.colors.GREEN)


@app.command()
def reference(
    model: ModelOpt = Path("examples/ecommerce/semantic"),
    cases: Annotated[
        list[Path] | None, typer.Option(help="Case files; default: basic and advanced.")
    ] = None,
    connections: ConnOpt = Path("examples/ecommerce/connections.yml"),
    source: SourceOpt = None,
    phase: Annotated[int, typer.Option(help="Run cases up to this phase.")] = 2,
) -> None:
    """Runs the reference queries and compares the engine with hand-written SQL."""
    from cosmos_semantic.reference import load_cases, run_case

    graph = compile_project(load_project(model))
    try:
        conns = load_connections(connections)
    except errors.CosmosError as exc:
        _fail(exc)
    config: DataSourceConfig = conns.data_sources[source or conns.default or "local"]
    connector = connect(config)
    resolver = _glossary_resolver(graph)
    colors = {"pass": typer.colors.GREEN, "fail": typer.colors.RED, "skip": typer.colors.YELLOW}
    failed = 0
    try:
        for file in cases or DEFAULT_CASES:
            for case in load_cases(file):
                if case.phase > phase:
                    continue
                result = run_case(case, graph, connector, resolver=resolver)
                typer.secho(
                    f"{case.id} {result.status:4}  {case.title}  {result.detail}",
                    fg=colors[result.status],
                )
                failed += result.status == "fail"
    finally:
        connector.close()
    if failed:
        raise typer.Exit(1)


@app.command()
def reconcile(
    metric: Annotated[str | None, typer.Argument(help="Metric to reconcile.")] = None,
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
    source: SourceOpt = None,
    dimension: DimOpt = None,
    filter: WhereOpt = None,
    as_of: AsOfOpt = None,
    user: UserOpt = None,
    sql: Annotated[
        Path | None, typer.Option("--sql", help="File with the legacy SQL to compare with.")
    ] = None,
    other_model: Annotated[
        Path | None, typer.Option("--other-model", help="Another semantic model to compare with.")
    ] = None,
    expected: Annotated[
        Path | None,
        typer.Option(
            "--expected",
            help="CSV of a report's numbers to compare with: the dimension columns and the "
            "metric's column.",
        ),
    ] = None,
    cases: Annotated[
        Path | None, typer.Option("--cases", help="Run a divergence zoo file instead.")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Compares a governed metric with legacy SQL, another model or a report's exported numbers
    (CSV) and explains divergences.

    Legacy SQL can read anything the database user can, so this is an operator tool. The REST
    API and MCP run only the cases declared in COSMOS_CHECK_CASES, and refuse those that read
    data under row filters.
    """
    from cosmos_semantic.reconcile import (
        check_zoo_case,
        load_zoo,
        reconcile_csv,
        reconcile_models,
        reconcile_sql,
    )

    try:
        graph = compile_project(load_project(model))
        conns = load_connections(connections)
        connector = connect(conns.data_sources[source or conns.default or "local"])
    except (errors.CosmosError, KeyError) as exc:
        _fail(exc)
    try:
        if cases:
            failed = 0
            for case in load_zoo(cases):
                ok, report = check_zoo_case(case, graph, connector)
                failed += not ok
                causes = ", ".join(c["code"] for c in report["causes"]) or "-"
                typer.secho(
                    f"{case.id} {'ok  ' if ok else 'FAIL'} {report['status']:9} {causes:40} "
                    f"{case.title}",
                    fg=typer.colors.GREEN if ok else typer.colors.RED,
                )
            if failed:
                raise typer.Exit(1)
            return
        if not metric or [sql, other_model, expected].count(None) != 2:
            _fail(
                ValueError(
                    "give a metric and exactly one of --sql, --other-model or --expected, "
                    "or --cases"
                )
            )
        request = _request([metric], dimension, filter, None, None, as_of)
        principal = _principal(user)
        if sql is not None:
            report = reconcile_sql(
                graph, connector, request, sql.read_text(encoding="utf-8"), principal
            )
        elif expected is not None:
            report = reconcile_csv(graph, connector, request, expected, principal)
        else:
            other = compile_project(load_project(other_model))
            report = reconcile_models(graph, other, connector, request, principal)
    except errors.CosmosError as exc:
        _fail(exc)
    finally:
        connector.close()
    if as_json:
        typer.echo(json.dumps(report, default=str, ensure_ascii=False, indent=2))
        return
    _print_reconciliation(report)


@app.command()
def check(
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
    source: SourceOpt = None,
    cases: Annotated[
        Path | None,
        typer.Option(
            "--cases",
            help="Reconciliation cases (legacy SQL per metric); without it only rule tests run.",
        ),
    ] = None,
    log: Annotated[
        Path | None,
        typer.Option("--log", help="Runs log to append to; default: COSMOS_RUNS_LOG."),
    ] = None,
    run_questions: Annotated[
        bool,
        typer.Option(
            "--run-questions",
            help="Also run the verified questions on the data source and compare their "
            "expected rows; without it (or --cases) they are only planned.",
        ),
    ] = False,
    freshness: Annotated[
        Literal["fail", "warn", "off"] | None,
        typer.Option(
            "--freshness",
            help="The freshness of each model that declares it, checked on the data source "
            "(always with --cases or --run-questions): `fail` (the default) fails the check "
            "when a model is stale, `warn` only reports it, `off` skips it. `fail` or `warn` "
            "alone opens the data source for it.",
        ),
    ] = None,
    alerts: Annotated[
        Literal["fail", "warn", "off"] | None,
        typer.Option(
            "--alerts",
            help="The threshold alerts of the model (DEC-110), evaluated on the data source "
            "whenever the check opens it: `warn` (the default) reports a firing alert, `fail` "
            "also fails the check, `off` skips them. `fail` or `warn` alone opens the data "
            "source for them.",
        ),
    ] = None,
    alerts_webhook: Annotated[
        str | None,
        typer.Option(
            "--alerts-webhook",
            help="An https URL that receives a JSON POST when an alert fires; default: "
            "COSMOS_ALERTS_WEBHOOK. Only its host is ever printed or recorded.",
            show_default=False,
        ),
    ] = None,
    alerts_webhook_allow_local_http: Annotated[
        bool,
        typer.Option(
            "--alerts-webhook-allow-local-http",
            help="Accept an http webhook URL to localhost or a loopback address (testing).",
        ),
    ] = False,
    alerts_email: Annotated[
        str | None,
        typer.Option(
            "--alerts-email",
            metavar="TO[,TO...]",
            help="Addresses that receive one plain-text email when an alert fires; default: "
            "COSMOS_ALERTS_EMAIL. Sent over SMTP with STARTTLS or TLS; the password is read "
            "from COSMOS_SMTP_PASSWORD only. No address is ever printed or recorded.",
            show_default=False,
        ),
    ] = None,
    alerts_smtp_host: Annotated[
        str | None,
        typer.Option("--alerts-smtp-host", help="SMTP server; default: COSMOS_SMTP_HOST."),
    ] = None,
    alerts_smtp_port: Annotated[
        int | None,
        typer.Option(
            "--alerts-smtp-port",
            help="SMTP port; default: COSMOS_SMTP_PORT, else 587 (STARTTLS) or 465 (TLS).",
        ),
    ] = None,
    alerts_smtp_from: Annotated[
        str | None,
        typer.Option("--alerts-smtp-from", help="Sender address; default: COSMOS_SMTP_FROM."),
    ] = None,
    alerts_smtp_user: Annotated[
        str | None,
        typer.Option(
            "--alerts-smtp-user",
            help="SMTP user, if the server needs a login; default: COSMOS_SMTP_USER. The "
            "password comes from COSMOS_SMTP_PASSWORD only.",
        ),
    ] = None,
    alerts_smtp_security: Annotated[
        Literal["starttls", "tls"] | None,
        typer.Option(
            "--alerts-smtp-security",
            help="`starttls` (required, the default) or `tls` (implicit TLS, the default on "
            "port 465); default: COSMOS_SMTP_SECURITY.",
        ),
    ] = None,
    alerts_email_allow_local_plaintext: Annotated[
        bool,
        typer.Option(
            "--alerts-email-allow-local-plaintext",
            help="Send without TLS to an SMTP server on localhost or a loopback address (testing).",
        ),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    github: GithubOpt = False,
) -> None:
    """Runs the rule tests, the reconciliation cases and the verified questions and records
    the run, so the console shows health over time. Exits with 1 when a test, a
    reconciliation or a verified question fails (for CI).
    With a data source it also checks the freshness of each model that declares it (DEC-90):
    a stale model fails the check, or only warns with --freshness warn. It also evaluates the
    model's threshold alerts (DEC-110): a firing alert is reported, sent to the webhook and
    emailed when they are set, and fails the check only with --alerts fail. Alerts notify;
    they never act.
    Risky data source settings, such as a BigQuery source without a byte cap, and risky
    identity settings, such as COSMOS_OIDC_ISSUER without COSMOS_OIDC_AUDIENCE, are warnings on
    standard error (with --github, annotations on standard output)."""
    import os

    from cosmos_semantic.checks import append_run, run_checks, run_ok
    from cosmos_semantic.connectors import source_warnings
    from cosmos_semantic.evidence import EvidenceBuilder
    from cosmos_semantic.reconcile import cases_from_bytes

    _exclusive(as_json, github)
    connector = None
    try:
        graph = compile_project(load_project(model))
        loaded, cases_hash = cases_from_bytes(cases.read_bytes()) if cases else ([], None)
        # The values behind a failing verified question: printed here, never logged.
        details: dict[str, str] = {}
        fresh_details: dict[str, str] = {}
        name = None
        default = None
        conns = None
        measure = freshness in ("fail", "warn")
        alerting = alerts in ("fail", "warn")
        # Each alert's values per period: printed, sent to the webhook, never logged.
        alert_values: dict[str, list[dict]] = {}
        alert_details: dict[str, str] = {}
        webhook = alerts_webhook or os.environ.get("COSMOS_ALERTS_WEBHOOK") or None
        if webhook and alerts != "off":
            from cosmos_semantic.alerts import redact_url, webhook_problem

            problem = webhook_problem(webhook, allow_local_http=alerts_webhook_allow_local_http)
            if problem:
                message = f"{problem} ({redact_url(webhook)}); alerts will not be sent"
                if github:
                    typer.echo(_annotation("warning", message))
                else:
                    typer.secho(f"warning: {message}", fg=typer.colors.YELLOW, err=True)
        email = None
        if alerts != "off":
            from cosmos_semantic.alerts import email_problem, email_settings

            email = email_settings(
                alerts_email,
                host=alerts_smtp_host,
                port=alerts_smtp_port,
                sender=alerts_smtp_from,
                user=alerts_smtp_user,
                security=alerts_smtp_security,
                allow_local_plaintext=alerts_email_allow_local_plaintext,
            )
            problem = email_problem(email) if email else None
            if problem:
                message = f"{problem} ({email.target}); alerts will not be emailed"
                if github:
                    typer.echo(_annotation("warning", message))
                else:
                    typer.secho(f"warning: {message}", fg=typer.colors.YELLOW, err=True)
        if loaded or run_questions or measure or alerting:
            conns = load_connections(connections)
        elif connections.exists():
            # Only for the warnings: without cases the check does not need the connections.
            with contextlib.suppress(Exception):
                conns = load_connections(connections)
        for warning in source_warnings(conns) if conns else []:
            if github:
                typer.echo(_annotation("warning", warning, file=connections))
            else:
                typer.secho(f"warning: {warning}", fg=typer.colors.YELLOW, err=True)
        for warning in _identity_warnings():
            if github:
                typer.echo(_annotation("warning", warning))
            else:
                typer.secho(f"warning: {warning}", fg=typer.colors.YELLOW, err=True)
        if loaded or run_questions or measure or alerting:
            name = source or conns.default or next(iter(conns.data_sources))
            # The source answers read a model without `data_source` from (Engine).
            default = conns.default or (
                next(iter(conns.data_sources)) if len(conns.data_sources) == 1 else None
            )
            connector = connect(conns.data_sources[name])
        run = run_checks(
            graph,
            model_hash=EvidenceBuilder(graph).model_hash,
            # --freshness alone opens the data source for freshness only: the verified
            # questions stay planned, as without it.
            connector=connector if loaded or run_questions else None,
            source=name,
            cases=loaded,
            verified_questions=True,
            verified_details=details,
            freshness=freshness != "off",
            freshness_mode=freshness or "fail",
            # --alerts alone opens the data source for the alerts only, as --freshness does.
            freshness_connector=connector if loaded or run_questions or measure else None,
            default_source=default,
            freshness_details=fresh_details,
            alerts=alerts != "off",
            alerts_mode=alerts or "warn",
            alerts_connector=connector,
            alert_values=alert_values,
            alert_details=alert_details,
        )
        # The cases file this run read: the API and MCP (COSMOS_CHECK_CASES) should read the
        # same one, since health matches cases by id.
        run["cases_hash"] = cases_hash
    except (errors.CosmosError, KeyError) as exc:
        if github:
            _print_annotations(_load_failure_issues(exc, model))
        _fail(exc)
    finally:
        if connector is not None:
            connector.close()
    if webhook and any(a["status"] == "firing" for a in run.get("alerts", [])):
        from cosmos_semantic.alerts import alert_payload, send_webhook

        delivery = send_webhook(
            webhook,
            alert_payload(run, alert_values, graph),
            allow_local_http=alerts_webhook_allow_local_http,
        )
        run["alerts_webhook"] = delivery
        if delivery["status"] != "sent":
            # A warning: a failed delivery never changes the exit code.
            message = f"alerts webhook {delivery['target']} failed: {delivery['detail']}"
            if github:
                typer.echo(_annotation("warning", message))
            else:
                typer.secho(f"warning: {message}", fg=typer.colors.YELLOW, err=True)
    if email and any(a["status"] == "firing" for a in run.get("alerts", [])):
        from cosmos_semantic.alerts import alert_payload, send_email

        delivery = send_email(
            email, alert_payload(run, alert_values, graph), project=_project_label(model)
        )
        run["alerts_email"] = delivery
        if delivery["status"] != "sent":
            # A warning, as for the webhook: a failed delivery never changes the exit code.
            message = f"alerts email {delivery['target']} failed: {delivery['detail']}"
            if github:
                typer.echo(_annotation("warning", message))
            else:
                typer.secho(f"warning: {message}", fg=typer.colors.YELLOW, err=True)
    path = log or os.environ.get("COSMOS_RUNS_LOG")
    if path:
        append_run(path, run)
    if as_json:
        # The values of the alerts reach the person who ran the check, never the runs log.
        shown = dict(run)
        if "alerts" in run:
            shown["alerts"] = [
                a | ({"values": alert_values[a["name"]]} if a["name"] in alert_values else {})
                for a in run["alerts"]
            ]
        typer.echo(json.dumps(shown, default=str, ensure_ascii=False, indent=2))
    else:
        tests = run["rule_tests"]
        typer.echo(f"rule tests       {tests['passed']}/{tests['total']} pass")
        if github:
            _print_check_annotations(run, model, cases, details)
        for failure in [] if github else tests["failures"]:
            typer.secho(
                f"  FAIL {failure['rule']} #{failure['test']}: {failure['detail']}", fg="red"
            )
        for case in run["reconciliations"]:
            causes = ", ".join(c["code"] for c in case.get("causes", [])) or "-"
            ok = case["outcome"] == "pass"
            if github and case["outcome"] in ("fail", "error"):
                continue
            typer.secho(
                f"{case['id']:6} {case['outcome']:7} {case.get('status', ''):9} {causes:30} "
                f"{case['title']}",
                fg=typer.colors.GREEN if ok else typer.colors.RED,
            )
        questions = run.get("verified_questions", [])
        if questions:
            passed = sum(1 for q in questions if q["outcome"] == "pass")
            skipped = sum(1 for q in questions if q["outcome"] == "skipped")
            typer.echo(
                f"verified questions {passed}/{len(questions)} pass"
                + (f", {skipped} planned only" if skipped else "")
            )
        for item in questions:
            if github and item["outcome"] in ("fail", "error"):
                continue
            typer.secho(
                f"{item['id']:30} {item['outcome']:7} "
                f"{details.get(item['id'], item.get('detail', ''))}",
                fg=typer.colors.RED
                if item["outcome"] in ("fail", "error")
                else typer.colors.GREEN
                if item["outcome"] == "pass"
                else None,
            )
        _print_freshness(run, fresh_details, github)
        _print_alerts(run, alert_values, alert_details, github)
        typer.echo(f"recorded in {path}" if path else "not recorded (set COSMOS_RUNS_LOG or --log)")
    if not run_ok(run):
        raise typer.Exit(1)


def _print_freshness(run: dict, details: dict[str, str], github: bool) -> None:
    """One line per model that declares freshness (DEC-90). With --github, the stale or
    failed ones are annotations instead."""
    entries = run.get("freshness", [])
    if not entries:
        return
    measured = [f for f in entries if f["status"] != "skipped"]
    fresh = sum(1 for f in measured if f["status"] == "ok")
    typer.echo(
        f"freshness        {fresh}/{len(measured)} fresh"
        + (" (stale data only warns)" if run.get("freshness_mode") == "warn" else "")
    )
    fail = run.get("freshness_mode") == "fail"
    for item in entries:
        status = item["status"]
        if github and status in ("stale", "error"):
            continue
        through = f"data through {item['data_through']}, " if item.get("data_through") else ""
        age = f"age {item['age_days']} days, " if item.get("age_days") is not None else ""
        detail = details.get(item["model"], item.get("detail", ""))
        typer.secho(
            f"{item['model']:20} {status:7} {through}{age}max_age {item['max_age']}"
            + (f"; {detail}" if detail else ""),
            fg=typer.colors.GREEN
            if status == "ok"
            else (typer.colors.RED if fail else typer.colors.YELLOW)
            if status in ("stale", "error")
            else None,
        )


def _print_alerts(
    run: dict, values: dict[str, list[dict]], details: dict[str, str], github: bool
) -> None:
    """One line per threshold alert (DEC-110), with its values per period and the answer's
    result hash. With --github, the firing or failed ones are annotations instead."""
    from cosmos_semantic.alerts import describe, format_alert_value

    entries = run.get("alerts", [])
    if not entries:
        return
    firing = sum(1 for a in entries if a["status"] == "firing")
    fail = run.get("alerts_mode") == "fail"
    typer.echo(
        f"alerts           {firing}/{len(entries)} firing" + ("" if fail else " (alerts only warn)")
    )
    for item in entries:
        status = item["status"]
        if github and status in ("firing", "error"):
            continue
        shown = ", ".join(
            f"{v['period']} {format_alert_value(v['value'])}" for v in values.get(item["name"], [])
        )
        evidence = item.get("evidence") or {}
        detail = details.get(item["name"], item.get("detail", ""))
        typer.secho(
            f"{item['name']:24} {status:7} {describe(item)}"
            + (f": {shown}" if shown else "")
            + (f"; result_hash {evidence['result_hash'][:12]}" if evidence else "")
            + (f"; {detail}" if detail else ""),
            fg=(typer.colors.RED if fail else typer.colors.YELLOW)
            if status in ("firing", "error")
            else typer.colors.GREEN
            if status == "ok"
            else None,
        )
    delivery = run.get("alerts_webhook")
    if delivery and delivery["status"] == "sent":
        typer.echo(f"alerts webhook   sent {delivery['alerts']} to {delivery['target']}")
    delivery = run.get("alerts_email")
    if delivery and delivery["status"] == "sent":
        refused = f", {delivery['refused']} refused" if delivery.get("refused") else ""
        typer.echo(f"alerts email     sent {delivery['alerts']} to {delivery['target']}{refused}")


def _project_label(model: Path) -> str:
    """A name for the project in an email's subject: the model folder, or the folder that
    holds it when the model folder is the usual ``semantic``."""
    path = Path(model).resolve()
    if path.is_file():
        path = path.parent
    return path.parent.name if path.name == "semantic" and path.parent.name else path.name


def _locate_cases(cases: Path) -> dict[str, int]:
    """The 1-based line of each reconciliation case in its file, by case id."""
    import yaml

    found: dict[str, int] = {}
    with contextlib.suppress(OSError, UnicodeDecodeError, yaml.YAMLError):
        root = yaml.compose(cases.read_text(encoding="utf-8"), Loader=yaml.SafeLoader)
        for key, value in root.value if isinstance(root, yaml.MappingNode) else []:
            if key.value != "cases" or not isinstance(value, yaml.SequenceNode):
                continue
            for item in value.value:
                for k, v in item.value if isinstance(item, yaml.MappingNode) else []:
                    if k.value == "id" and isinstance(v, yaml.ScalarNode):
                        found.setdefault(v.value, item.start_mark.line + 1)
    return found


def _print_check_annotations(
    run: dict, model: Path, cases: Path | None, details: dict[str, str] | None = None
) -> None:
    """A check run's failures as GitHub Actions annotations: each failing rule test on its
    rule's YAML, each failing or erroring reconciliation case on its case, and each stale
    model on the time dimension that declares its freshness (DEC-90; a warning under
    ``--freshness warn``)."""
    from cosmos_semantic.alerts import alerts_failed, describe
    from cosmos_semantic.checks import freshness_failed
    from cosmos_semantic.loader import locate_members, member_source

    failures = run["rule_tests"]["failures"]
    members = locate_members(model) if failures else {}
    for failure in failures:
        member = f"business_rules.{failure['rule']}"
        source = member_source(member, members)
        typer.echo(
            _annotation(
                "error",
                f"rule test #{failure['test']} failed: {failure['detail']}",
                file=source[0] if source else None,
                line=source[1] if source else None,
                title=member,
            )
        )
    bad = [c for c in run["reconciliations"] if c["outcome"] in ("fail", "error")]
    lines = _locate_cases(cases) if bad and cases else {}
    for case in bad:
        if case["outcome"] == "error":
            message = f"{case['title']}: {case.get('detail', 'case could not run')}"
        else:
            causes = ", ".join(f"{c['code']} ({c['summary']})" for c in case.get("causes", []))
            message = f"{case['title']}: {case.get('status', 'fail')}" + (
                f"; likely causes: {causes}" if causes else ""
            )
        typer.echo(
            _annotation(
                "error",
                message,
                file=cases,
                line=lines.get(case["id"]),
                title=f"reconciliation {case['id']}",
            )
        )
    bad = [q for q in run.get("verified_questions", []) if q["outcome"] in ("fail", "error")]
    members = locate_members(model) if bad else {}
    for item in bad:
        member = f"verified_questions.{item['id']}"
        source = member_source(member, members)
        typer.echo(
            _annotation(
                "error",
                f"{item['question']}: "
                f"{(details or {}).get(item['id'], item.get('detail', item['outcome']))}",
                file=source[0] if source else None,
                line=source[1] if source else None,
                title=member,
            )
        )
    fired = alerts_failed(run)
    members = locate_members(model) if fired else {}
    severity = "error" if run.get("alerts_mode") == "fail" else "warning"
    for item in fired:
        member = f"alerts.{item['name']}"
        source = member_source(member, members)
        # No value of the metric: annotations are public on a public repository.
        message = (
            f"alert firing: {describe(item)} ({item['periods'][0]} to {item['periods'][-1]})"
            if item["status"] == "firing"
            else f"alert could not be checked: {item.get('detail') or 'error'}"
        )
        typer.echo(
            _annotation(
                severity,
                message,
                file=source[0] if source else None,
                line=source[1] if source else None,
                title=member,
            )
        )
    stale = freshness_failed(run)
    members = locate_members(model) if stale else {}
    severity = "error" if run.get("freshness_mode") == "fail" else "warning"
    for item in stale:
        model_name, _, dim = item["time_dimension"].partition(".")
        member = f"semantic_models.{model_name}.dimensions.{dim}"
        source = member_source(member, members)
        if item["status"] == "stale":
            message = (
                f"data through {item['data_through']}, {item['age_days']} days old; "
                f"max_age is {item['max_age']}"
            )
        else:
            # The recorded detail only (an error type or a fixed sentence): annotations are
            # public on a public repository, and a database message may quote the SQL.
            message = f"freshness could not be checked: {item.get('detail') or 'error'}"
        typer.echo(
            _annotation(
                severity,
                message,
                file=source[0] if source else None,
                line=source[1] if source else None,
                title=f"freshness {item['model']}",
            )
        )


def _print_reconciliation(report: dict) -> None:
    color = typer.colors.GREEN if report["status"] == "match" else typer.colors.YELLOW
    typer.secho(f"{report['status']}: {report['metric']}", fg=color, bold=True)
    rows, totals = report["rows"], report["totals"]
    typer.echo(
        f"  rows     {rows['matched']} matched, {rows['differing']} differing, "
        f"{rows['only_in_cosmos']} only governed, {rows['only_in_legacy']} only legacy"
    )
    pct = totals["difference_pct"]
    typer.echo(
        f"  totals   governed {totals['cosmos']:,.2f}  legacy {totals['legacy']:,.2f}  "
        f"difference {totals['difference']:,.2f}" + (f" ({pct:+.2f}%)" if pct is not None else "")
    )
    typer.echo(f"  governed {report['cosmos']['formula']}  (as of {report['cosmos']['as_of']})")
    if report["legacy"].get("formula"):
        typer.echo(f"  other    {report['legacy']['formula']}")
    if report["legacy"]["kind"] == "csv":
        typer.echo(
            f"  report   {report['legacy']['file']} ({report['legacy']['rows']} rows); "
            '"legacy" below is the report'
        )
    tol = report["tolerance"]
    typer.echo(
        f"  tolerance abs {tol['abs_tolerance']:g}, rel {tol['rel_tolerance']:g} ({tol['source']})"
        + (f", {rows['within_tolerance']} rows within it" if rows["within_tolerance"] else "")
    )
    shown = [("example", e) for e in report["examples"][:5]]
    shown += [("within", e) for e in report["tolerated"][:5]]
    for label, example in shown:
        diff = example["difference"]
        typer.echo(
            f"  {label:8} {example['key']}: governed {example['cosmos']} / "
            f"legacy {example['legacy']}" + (f" (difference {diff:+g})" if diff is not None else "")
        )
    for cause in report["causes"]:
        typer.secho(f"  cause    [{cause['code']}] {cause['summary']}", fg=typer.colors.CYAN)


@app.command()
def impact(
    targets: Annotated[
        list[str] | None,
        typer.Argument(help="kind:name, such as rule:active_customer or dimension:orders.status."),
    ] = None,
    model: ModelOpt = Path("semantic"),
    changes_from: Annotated[
        Path | None,
        typer.Option("--changes-from", help="Previous model version: analyze what changed."),
    ] = None,
    audit: Annotated[
        Path | None, typer.Option("--audit", help="Audit log (.jsonl); default: COSMOS_AUDIT_LOG.")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Shows what a change to a rule, metric, measure, dimension or model affects, and who
    queried it."""
    import os

    from cosmos_semantic.impact import analyze, changed_members

    if audit is None and os.environ.get("COSMOS_AUDIT_LOG"):
        audit = Path(os.environ["COSMOS_AUDIT_LOG"])
    try:
        graph = compile_project(load_project(model))
        targets = list(targets or [])
        removed: list[str] = []
        if changes_from is not None:
            old = compile_project(load_project(changes_from))
            targets += changed_members(old, graph)
        if not targets:
            if changes_from is not None:
                typer.secho("no changes between the two model versions", fg=typer.colors.GREEN)
                return
            _fail(ValueError("give at least one target or --changes-from"))
        report = analyze(graph, targets, audit_path=audit, removed=removed)
    except errors.CosmosError as exc:
        _fail(exc)
    if as_json:
        typer.echo(json.dumps(report, default=str, ensure_ascii=False, indent=2))
        return
    typer.secho(f"impact of {', '.join(report['targets']) or '-'}", bold=True)
    for name in report.get("removed", []):
        typer.secho(f"  removed     {name}", fg=typer.colors.RED)
    for kind, items in report["affected"].items():
        if items:
            typer.echo(f"  {kind:11} {', '.join(items)}")
    if report["source_systems"]:
        typer.echo(f"  from        {', '.join(report['source_systems'])}")
    for owner, members in report["owners"].items():
        color = typer.colors.YELLOW if owner == "unowned" else None
        typer.secho(f"  owner       {owner}: {', '.join(members)}", fg=color)
    if audit:
        if not report["consumers"]:
            typer.echo("  consumers   none in the audit log")
        for c in report["consumers"]:
            typer.echo(
                f"  consumer    {c['subject'] or '-'} via {c['channel']}: {c['queries']} queries, "
                f"last {c['last_at']}, using {', '.join(c['members'])}"
            )


@app.command("diff")
def diff_cmd(
    old: Annotated[
        Path | None, typer.Argument(help="Previous model version (file or folder).")
    ] = None,
    new: Annotated[Path | None, typer.Argument(help="New model version (file or folder).")] = None,
    base: Annotated[
        str | None,
        typer.Option(
            "--base",
            help="Compare --model with its version at this Git reference, such as origin/main.",
        ),
    ] = None,
    model: ModelOpt = Path("semantic"),
    cases: Annotated[
        list[Path] | None,
        typer.Option(
            "--cases",
            help=(
                "Cases file whose requests are planned on both versions (reference queries, "
                "reconciliation cases); repeatable."
            ),
        ),
    ] = None,
    dialect: Annotated[
        str, typer.Option("--dialect", help="Data source type whose SQL is compared.")
    ] = "duckdb",
    as_of: AsOfOpt = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the report as JSON.")] = False,
    github: Annotated[
        bool,
        typer.Option("--github", help="Print each change as a GitHub Actions annotation (for CI)."),
    ] = False,
) -> None:
    """Shows what a model change does: members added, removed or changed with their
    definition before and after, requests whose SQL changes, and the owners affected.
    Exits with 0 whether or not the versions differ; 1 when a version cannot be read."""
    import tempfile

    from cosmos_semantic.connectors import DIALECTS
    from cosmos_semantic.diff import diff, load_requests, model_at

    _exclusive(as_json, github)
    if dialect not in DIALECTS:
        raise typer.BadParameter(f"use one of {', '.join(DIALECTS)}", param_hint="--dialect")
    if base is not None and old is not None:
        raise typer.BadParameter("give two model versions or --base, not both")
    if base is None and (old is None or new is None):
        raise typer.BadParameter("give two model versions, or --base <git-ref>")
    with tempfile.TemporaryDirectory(prefix="cosmos-diff-") as tmp:
        try:
            if base is not None:
                new_path = model
                old_path = model_at(base, model, Path(tmp))
            else:
                old_path, new_path = old, new
            old_graph = compile_project(load_project(old_path))
            new_graph = compile_project(load_project(new_path))
            requests = [r for file in cases or [] for r in load_requests(file)]
            report = diff(
                old_graph,
                new_graph,
                cases=requests,
                dialect=DIALECTS[dialect],
                as_of=dt.date.fromisoformat(as_of) if as_of else None,
            )
        except (errors.CosmosError, ValueError) as exc:
            _fail(exc)
    for item in report["requests"]["changed"]:
        item["file"] = _display_path(item["file"])
    if as_json:
        typer.echo(json.dumps(report, default=str, ensure_ascii=False, indent=2))
        return
    if github:
        _print_diff_annotations(report, new_path)
        typer.echo(_diff_summary(report))
        return
    _print_diff(report)


def _diff_summary(report: dict) -> str:
    from cosmos_semantic.diff import summary

    if not report["changed"]:
        return "no changes between the two model versions"
    return f"model diff: {summary(report)}"


def _diff_member_key(item: dict, members: dict) -> str | None:
    """The key under which ``locate_members`` finds a member of the new version."""
    kind, name = item["kind"], item["name"]
    if kind == "dimension":
        model, _, dim = name.partition(".")
        return f"semantic_models.{model}.dimensions.{dim}"
    if kind == "measure":
        suffix = f".measures.{name}"
        return next(
            (k for k in members if k.startswith("semantic_models.") and k.endswith(suffix)), None
        )
    return {
        "metric": f"metrics.{name}",
        "rule": f"business_rules.{name}",
        "concept": f"glossary.{name}",
        "system": f"systems.{name}",
        "process": f"processes.{name}",
        "model": f"semantic_models.{name}",
    }.get(kind)


def _request_change_text(item: dict) -> str:
    before, after = item["before"], item["after"]
    if item["change"] == "sql_changed":
        return (
            f"the generated SQL changes (sql_hash {before['sql_hash'][:12]} -> "
            f"{after['sql_hash'][:12]}); its numbers may change"
        )
    if item["change"] == "now_fails":
        return f"the request no longer plans: {after['error']}"
    return "the request now plans (it failed on the previous version)"


def _print_diff_annotations(report: dict, model: Path) -> None:
    from cosmos_semantic.diff import before_after
    from cosmos_semantic.loader import locate_members

    members = locate_members(model) if report["members"] else {}
    for item in report["members"]:
        source = None
        if item["change"] != "removed":
            key = _diff_member_key(item, members)
            source = members.get(key) if key else None
        lines = []
        if "before" in item:
            before, after = before_after(item)
            if item["change"] != "added":
                lines.append(f"before: {before}")
            if item["change"] != "removed":
                lines.append(f"after: {after}")
        title = f"{item['kind']} {item['name']} {item['change']}"
        typer.echo(
            _annotation(
                "notice",
                "\n".join(lines) or title,
                file=source[0] if source else None,
                line=source[1] if source else None,
                title=title,
            )
        )
    case_lines: dict[str, dict[str, int]] = {}
    for item in report["requests"]["changed"]:
        file = item["file"]
        if file not in case_lines:
            case_lines[file] = _locate_cases(Path(file))
        typer.echo(
            _annotation(
                "warning",
                _request_change_text(item),
                file=Path(file),
                line=case_lines[file].get(item["id"]),
                title=f"request {item['id']}",
            )
        )
    for owner, names in ((report["impact"] or {}).get("owners") or {}).items():
        typer.echo(_annotation("notice", ", ".join(names), title=f"affected owner {owner}"))


def _print_diff(report: dict) -> None:
    from cosmos_semantic.diff import before_after

    if not report["changed"]:
        typer.secho(_diff_summary(report), fg=typer.colors.GREEN)
        return
    typer.secho(_diff_summary(report), bold=True)
    colors = {"added": typer.colors.GREEN, "removed": typer.colors.RED}
    for item in report["members"]:
        fields = f" ({', '.join(item['fields'])})" if item.get("fields") else ""
        typer.secho(
            f"  {item['change']:9} {item['kind']} {item['name']}{fields}",
            fg=colors.get(item["change"]),
        )
        if "before" in item:
            before, after = before_after(item)
            if item["change"] != "added":
                typer.echo(f"            before: {before}")
            if item["change"] != "removed":
                typer.echo(f"            after:  {after}")
    for item in report["requests"]["changed"]:
        typer.secho(
            f"  request   {item['id']} ({item['file']}): {_request_change_text(item)}",
            fg=typer.colors.YELLOW,
        )
    impact = report["impact"] or {}
    for kind, names in impact.get("affected", {}).items():
        if names:
            typer.echo(f"  affected  {kind}: {', '.join(names)}")
    for owner, names in impact.get("owners", {}).items():
        color = typer.colors.YELLOW if owner == "unowned" else None
        typer.secho(f"  owner     {owner}: {', '.join(names)}", fg=color)


@app.command()
def graph(
    model: ModelOpt = Path("semantic"),
    focus: Annotated[
        str | None,
        typer.Option(help="kind:name; only what it depends on and what depends on it."),
    ] = None,
    fmt: Annotated[str, typer.Option("--format", "-f", help="json, mermaid or dot.")] = "mermaid",
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
) -> None:
    """Exports the business knowledge graph: teams, systems, processes, models, metrics,
    rules and concepts, with ownership and dependencies."""
    from cosmos_semantic.knowledge import build_graph

    try:
        compiled = compile_project(load_project(model))
        kg = build_graph(compiled)
        if focus:
            from cosmos_semantic.impact import DependencyGraph

            target = (
                focus if focus.startswith("team:") else DependencyGraph(compiled).normalize(focus)
            )
            kg = kg.focus(target)
        rendered = kg.render(fmt)
    except errors.CosmosError as exc:
        _fail(exc)
    text = (
        json.dumps(rendered, ensure_ascii=False, indent=2) + "\n"
        if isinstance(rendered, dict)
        else rendered
    )
    if output:
        output.write_text(text, encoding="utf-8")
        typer.secho(
            f"{len(kg.nodes)} nodes, {len(kg.edges)} edges written to {output}",
            fg=typer.colors.GREEN,
        )
    else:
        typer.echo(text, nl=False)


@app.command()
def usage(
    audit: Annotated[
        Path | None, typer.Option("--audit", help="Audit log (.jsonl); default: COSMOS_AUDIT_LOG.")
    ] = None,
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
    since: Annotated[str | None, typer.Option(help="First day YYYY-MM-DD (UTC).")] = None,
    until: Annotated[str | None, typer.Option(help="Last day YYYY-MM-DD (UTC).")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Usage and estimated cost per metric, rule, user, channel and data source, from the
    audit log. Rates come from `cost` in connections.yml."""
    import os

    from cosmos_semantic.usage import usage_report

    if audit is None and os.environ.get("COSMOS_AUDIT_LOG"):
        audit = Path(os.environ["COSMOS_AUDIT_LOG"])
    if audit is None:
        _fail(ValueError("give --audit or set COSMOS_AUDIT_LOG"))
    try:
        graph = compile_project(load_project(model)) if model.exists() else None
        conns = load_connections(connections) if connections.exists() else None
        report = usage_report(
            audit,
            conns,
            graph,
            since=dt.date.fromisoformat(since) if since else None,
            until=dt.date.fromisoformat(until) if until else None,
        )
    except errors.CosmosError as exc:
        _fail(exc)
    if as_json:
        typer.echo(json.dumps(report, default=str, ensure_ascii=False, indent=2))
        return
    currency = report["currency"] or ""
    t = report["total"]
    typer.secho(
        f"{t['queries']} queries  {t['errors']} errors  {t['denied']} denied  "
        f"{t['rows']} rows  {t['duration_ms'] / 1000:.1f}s  cost {t['cost']:.4f} {currency}",
        bold=True,
    )
    sections = [
        ("metric", "by_metric", ("metric",)),
        ("user", "by_principal", ("subject", "channel")),
        ("channel", "by_channel", ("channel",)),
        ("source", "by_data_source", ("data_source",)),
    ]
    for title, key, names in sections:
        for item in report[key]:
            label = " via ".join(str(item[n] or "-") for n in names)
            extra = f"  agents {item['agent_queries']}" if "agent_queries" in item else ""
            typer.echo(
                f"  {title:8} {label:32} {item['queries']:>5} q  avg {item['avg_ms']:>7.1f} ms  "
                f"cost {item['cost']:.4f}{extra}"
            )
    for item in report["by_rule"]:
        typer.echo(f"  rule     {item['rule']:32} {item['queries']:>5} q")
    if report.get("unused_metrics"):
        typer.secho(f"  unused   {', '.join(report['unused_metrics'])}", fg=typer.colors.YELLOW)
    typer.secho(report["note"], fg=typer.colors.BRIGHT_BLACK, err=True)


@app.command()
def suggest(
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
    output: Annotated[
        Path, typer.Option("--output", "-o", help="YAML with the accepted suggestions.")
    ] = Path("suggestions.yml"),
    source: Annotated[
        list[str] | None,
        typer.Option(
            help=(
                "Data source to validate suggestions by running them; repeat it for every "
                "source the model serves (samples come from the first). Default: none."
            )
        ),
    ] = None,
    samples: Annotated[
        bool,
        typer.Option(
            "--samples",
            help="Send up to 10 distinct values of non-sensitive categorical columns to the model.",
        ),
    ] = False,
    llm: Annotated[str, typer.Option("--llm", help="Claude model id.")] = "claude-opus-5-5",
) -> None:
    """Asks Claude for glossary concepts, rules, metrics and descriptions, validates each one
    with the engine and writes the accepted ones for review. Nothing is applied to the model.
    Needs `pip install "cosmos-semantic[ai]"` (or `uv sync --extra ai`) and ANTHROPIC_API_KEY (or an `ant auth login` profile)."""
    from cosmos_semantic.discovery import ClaudeSuggestionModel, discover
    from cosmos_semantic.interchange import dump_project

    if samples and not source:
        _fail(ValueError("--samples needs --source"))
    try:
        compiled = compile_project(load_project(model))
        connectors = []
        if source:
            engine = Engine(compiled, load_connections(connections))
            connectors = [engine.connector(name) for name in source]
        report = discover(compiled, ClaudeSuggestionModel(llm), connectors, samples=samples)
    except errors.CosmosError as exc:
        _fail(exc)
    header = (
        f"# Suggested by {report.model} on {dt.date.today()}, validated by the engine.\n"
        "# Review, set owners and add tests before moving this file into the model directory.\n"
    )
    output.write_text(header + dump_project(report.project()), encoding="utf-8")
    report_path = output.with_suffix(".report.json")
    report_path.write_text(
        json.dumps(report.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    accepted = report.as_dict()["accepted"]
    typer.secho(
        f"accepted: {len(accepted['concepts'])} concepts, {len(accepted['rules'])} rules, "
        f"{len(accepted['metrics'])} metrics, {accepted['descriptions']} descriptions "
        f"-> {output}",
        fg=typer.colors.GREEN,
    )
    for item in report.rejected:
        typer.secho(
            f"  rejected {item['kind']} {item['name']}: {item['reason']}", fg=typer.colors.YELLOW
        )
    typer.echo(f"report (descriptions to apply by hand, rejections) -> {report_path}")


pack_app = typer.Typer(help="Industry semantic packs mapped onto your database.")
app.add_typer(pack_app, name="pack")


@pack_app.command("list")
def pack_list() -> None:
    """Lists the available packs."""
    from cosmos_semantic.packs import available

    for pack in available():
        typer.secho(f"{pack['name']} (v{pack['version']})", bold=True)
        typer.echo(f"  {pack['description']}")


@pack_app.command("apply")
def pack_apply(
    name: Annotated[str, typer.Argument(help="Pack name, such as retail.")],
    connections: ConnOpt = Path("connections.yml"),
    source: Annotated[
        str | None, typer.Option(help="Data source; default: the default one.")
    ] = None,
    schema: Annotated[str, typer.Option(help="Schema with your tables.")] = "public",
    mapping: Annotated[
        list[str] | None,
        typer.Option(
            "--map", help="Override: table=physical_table or table.column=physical_column."
        ),
    ] = None,
    output: Annotated[Path, typer.Option("--output", "-o", help="Draft model (.yml).")] = Path(
        "semantic/pack.yml"
    ),
) -> None:
    """Maps a pack onto your tables by name, drops what your database lacks, runs every
    metric, and writes a draft model plus a report for review."""
    from cosmos_semantic.connectors import connect
    from cosmos_semantic.interchange import dump_project
    from cosmos_semantic.packs import apply_pack

    overrides = {}
    for item in mapping or []:
        key, sep, value = item.partition("=")
        if not sep:
            _fail(ValueError(f"--map expects name=value, got `{item}`"))
        overrides[key] = value
    try:
        conns = load_connections(connections)
        name_ = source or conns.default or next(iter(conns.data_sources))
        connector = connect(conns.data_sources[name_])
        result = apply_pack(name, connector, schema=schema, overrides=overrides)
    except errors.CosmosError as exc:
        _fail(exc)
    output.parent.mkdir(parents=True, exist_ok=True)
    report = result.report
    header = (
        f"# Draft from the `{name}` pack v{report['pack']['version']} on {dt.date.today()}; "
        "review it, then set owners, teams and row filters for your organization.\n"
    )
    output.write_text(header + dump_project(result.project), encoding="utf-8")
    report_path = output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for logical, physical in report["tables"].items():
        renamed = report["columns_renamed"].get(logical, {})
        detail = ", ".join(f"{k}->{v}" for k, v in renamed.items())
        typer.echo(f"  table    {logical} -> {physical}" + (f"  ({detail})" if detail else ""))
    for logical in report["missing_tables"]:
        typer.secho(f"  missing  table {logical}", fg=typer.colors.YELLOW)
    for logical, columns in report["missing_columns"].items():
        typer.secho(f"  missing  {logical}: {', '.join(columns)}", fg=typer.colors.YELLOW)
    for item in report["ambiguous"]:
        typer.secho(f"  ambiguous {item} (use --map)", fg=typer.colors.YELLOW)
    for item in report["removed"]:
        typer.secho(f"  removed  {item['member']}: {item['reason']}", fg=typer.colors.BRIGHT_BLACK)
    tests = report["rule_tests"]
    typer.secho(
        f"{report['metrics_checked']} metrics ran on the data source, rule tests "
        f"{tests['passed']}/{tests['total']} -> {output}",
        fg=typer.colors.GREEN,
    )


export_app = typer.Typer(help="Export the model to other formats.")
app.add_typer(export_app, name="export")


@export_app.command("skos")
def export_skos(
    model: ModelOpt = Path("semantic"),
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    fmt: Annotated[
        str, typer.Option("--format", "-f", help="turtle, jsonld or ntriples.")
    ] = "turtle",
    base: Annotated[
        str, typer.Option(help="Base IRI for concepts, such as https://data.example.com/glossary/.")
    ] = "urn:cosmos-semantic:glossary:",
    title: Annotated[str, typer.Option(help="Title of the concept scheme.")] = "Business glossary",
    definition_lang: Annotated[str, typer.Option(help="Language tag of the definitions.")] = "en",
) -> None:
    """Exports the business glossary as SKOS/RDF for data catalogs (Turtle, JSON-LD or
    N-Triples), with links to the metrics and rules that define each concept."""
    from cosmos_semantic.interchange.skos import export_glossary

    try:
        text = export_glossary(
            compile_project(load_project(model)),
            fmt,
            base=base,
            title=title,
            definition_lang=definition_lang,
        )
    except (errors.CosmosError, ValueError) as exc:
        _fail(exc)
    if output is None:
        typer.echo(text, nl=False)
        return
    output.write_text(text, encoding="utf-8")
    typer.secho(f"glossary written to {output} ({fmt})", fg=typer.colors.GREEN)


@export_app.command("ossie")
def export_ossie_cmd(
    model: ModelOpt = Path("semantic"),
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    fmt: Annotated[str, typer.Option("--format", "-f", help="yaml or json.")] = "yaml",
    name: Annotated[
        str | None, typer.Option(help="Name of the Ossie semantic model (default: the folder).")
    ] = None,
    allow_policy_loss: Annotated[
        bool,
        typer.Option(
            "--allow-policy-loss",
            help="Deprecated: no longer needed; kept for compatibility. Has no effect.",
        ),
    ] = False,
) -> None:
    """Exports models, entities, dimensions, measures, metrics, row filters, sensitivity, the
    glossary, business rules (with their versions), teams, systems and processes as an Apache
    Ossie document. What is not exported, and the metrics only Cosmos reads, are listed as
    warnings on standard error. --allow-policy-loss is no longer needed and has no effect."""
    from cosmos_semantic.interchange.ossie import export_ossie

    if name is None:
        folder = model.resolve()
        name = (folder.parent.name if folder.name == "semantic" else folder.stem) or "semantic"
    try:
        result = export_ossie(
            load_project(model), name=name, fmt=fmt, allow_policy_loss=allow_policy_loss
        )
    except (errors.CosmosError, ValueError) as exc:
        _fail(exc)
    for warning in result.warnings:
        typer.secho(f"warning: {warning}", fg=typer.colors.YELLOW, err=True)
    if output is None:
        typer.echo(result.text, nl=False)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(result.text, encoding="utf-8", newline="\n")
    typer.secho(
        f"Ossie model written to {output} ({fmt}, {len(result.warnings)} warnings)",
        fg=typer.colors.GREEN,
    )


@export_app.command("cube")
def export_cube_cmd(
    model: ModelOpt = Path("semantic"),
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    allow_policy_loss: Annotated[
        bool,
        typer.Option(
            "--allow-policy-loss",
            help=(
                "Export even though row filters Cube's access_policy cannot express (such as "
                "ones that read a business rule) are dropped."
            ),
        ),
    ] = False,
    allow_metric_loss: Annotated[
        bool,
        typer.Option(
            "--allow-metric-loss",
            help=(
                "Export even though metrics Cube cannot carry are dropped: cumulative metrics, "
                "simple metrics filtered by another cube, a time grain, a business rule or "
                "$user, ratio metrics with a filter, derived metrics over bare columns, and "
                "metrics that use one of these."
            ),
        ),
    ] = False,
) -> None:
    """Exports models, joins, dimensions, measures and metrics as Cube static YAML, which
    `cosmos import cube` reads back with the same numbers. Row filters become a Cube
    access_policy for every role, with $user fields read from the security context, and personal
    or sensitive dimensions become member_level excludes. What is not exported is listed as
    warnings on standard error. A model with row filters Cube cannot express exactly is refused
    unless --allow-policy-loss is given, and one with metrics Cube cannot carry unless
    --allow-metric-loss is given."""
    from cosmos_semantic.interchange.cube import export_cube

    try:
        result = export_cube(
            load_project(model),
            allow_policy_loss=allow_policy_loss,
            allow_metric_loss=allow_metric_loss,
        )
    except (errors.CosmosError, ValueError) as exc:
        _fail(exc)
    for warning in result.warnings:
        typer.secho(f"warning: {warning}", fg=typer.colors.YELLOW, err=True)
    if output is None:
        typer.echo(result.text, nl=False)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(result.text, encoding="utf-8", newline="\n")
    typer.secho(
        f"Cube model written to {output} ({len(result.warnings)} warnings)",
        fg=typer.colors.GREEN,
    )


@export_app.command("dbt")
def export_dbt_cmd(
    model: ModelOpt = Path("semantic"),
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    allow_policy_loss: Annotated[
        bool,
        typer.Option(
            "--allow-policy-loss",
            help="Export even though row filters and sensitivity are not exported.",
        ),
    ] = False,
    allow_metric_loss: Annotated[
        bool,
        typer.Option(
            "--allow-metric-loss",
            help=(
                "Export even though metrics dbt cannot carry here are dropped: running "
                "totals other than to-date sums and counts, windows not in days or weeks, "
                "offsets over a model without a time dimension, cumulative metrics inside "
                "other metrics, metrics filtered by a time dimension, a business rule or $user, "
                "derived metrics over bare columns, ratio and derived metrics over a filtered "
                "count, filtered ratios over a count across models or over nested metrics, "
                "and metrics that use one of these."
            ),
        ),
    ] = False,
) -> None:
    """Exports models, entities, dimensions, measures and metrics as dbt Semantic Layer
    (MetricFlow) YAML, which `cosmos import dbt` reads back with the same numbers. What is not
    exported is listed as warnings on standard error. A model with row filters or sensitivity
    is refused unless --allow-policy-loss is given, and one with metrics dbt cannot carry here
    unless --allow-metric-loss is given."""
    from cosmos_semantic.interchange.dbt import export_dbt

    try:
        result = export_dbt(
            load_project(model),
            allow_policy_loss=allow_policy_loss,
            allow_metric_loss=allow_metric_loss,
        )
    except (errors.CosmosError, ValueError) as exc:
        _fail(exc)
    for warning in result.warnings:
        typer.secho(f"warning: {warning}", fg=typer.colors.YELLOW, err=True)
    if output is None:
        typer.echo(result.text, nl=False)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(result.text, encoding="utf-8", newline="\n")
    typer.secho(
        f"dbt model written to {output} ({len(result.warnings)} warnings)",
        fg=typer.colors.GREEN,
    )


@export_app.command("databricks")
def export_databricks_cmd(
    model: ModelOpt = Path("semantic"),
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    catalog: Annotated[
        str | None,
        typer.Option(
            "--catalog",
            help="Unity Catalog catalog written before each schema.table name in `source`.",
        ),
    ] = None,
    allow_policy_loss: Annotated[
        bool,
        typer.Option(
            "--allow-policy-loss",
            help="Export even though row filters and sensitivity are not exported.",
        ),
    ] = False,
    allow_metric_loss: Annotated[
        bool,
        typer.Option(
            "--allow-metric-loss",
            help=(
                "Export even though metrics a metric view cannot carry here are dropped: "
                "cumulative metrics, offsets, metrics spanning models, metrics filtered by "
                "another model, a time grain, a business rule or $user, derived metrics over "
                "bare columns, and metrics that use one of these."
            ),
        ),
    ] = False,
    yaml_version: Annotated[
        str,
        typer.Option(
            "--yaml-version",
            help=(
                "Metric view YAML version: 1.1 (descriptions, labels and glossary synonyms) "
                "or 0.1, for workspaces without 1.1 (no metadata)."
            ),
        ),
    ] = "1.1",
) -> None:
    """Exports the model as Databricks Unity Catalog metric view YAML (version 1.1, or 0.1 with
    --yaml-version 0.1): one view per model with measures, with its one-step joins, its
    dimensions and those of the joined models, its measures, and the simple, ratio and derived
    metrics over its own measures. In 1.1, descriptions are written as `comment`, metric
    labels as `display_name` and the glossary's labels as `synonyms`. The documents are
    separated by `---`, each after a comment naming its model. What is not exported is listed
    as warnings on standard error. A model with row filters or sensitivity is refused unless
    --allow-policy-loss is given, and one with metrics a metric view cannot carry here unless
    --allow-metric-loss is given."""
    from cosmos_semantic.interchange.databricks import export_databricks

    try:
        result = export_databricks(
            load_project(model),
            catalog=catalog,
            allow_policy_loss=allow_policy_loss,
            allow_metric_loss=allow_metric_loss,
            yaml_version=yaml_version,
        )
    except (errors.CosmosError, ValueError) as exc:
        _fail(exc)
    for warning in result.warnings:
        typer.secho(f"warning: {warning}", fg=typer.colors.YELLOW, err=True)
    if output is None:
        typer.echo(result.text, nl=False)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(result.text, encoding="utf-8", newline="\n")
    typer.secho(
        f"Databricks metric views written to {output} ({len(result.warnings)} warnings)",
        fg=typer.colors.GREEN,
    )


@app.command("bootstrap")
def bootstrap_cmd(
    output: Annotated[Path, typer.Option("--output", "-o", help="Draft model file (.yml).")],
    connections: ConnOpt = Path("connections.yml"),
    source: SourceOpt = None,
    schema_name: Annotated[
        str, typer.Option("--schema", help="Logical schema to read.")
    ] = "public",
    tables: Annotated[
        list[str] | None, typer.Option("--table", "-t", help="Only these tables.")
    ] = None,
    report_path: Annotated[
        Path | None, typer.Option("--report", help="Write the inference report as JSON.")
    ] = None,
) -> None:
    """Drafts a semantic model from the database catalog (keys, joins, dimensions, measures
    and suggested LGPD classification), without AI. Review the draft before using it."""
    from cosmos_semantic.bootstrap import bootstrap
    from cosmos_semantic.interchange import dump_project

    try:
        conns = load_connections(connections)
        connector = connect(conns.data_sources[source or conns.default or "local"])
    except (errors.CosmosError, KeyError) as exc:
        _fail(exc)
    try:
        project, report = bootstrap(connector, schema_name, tables)
    except errors.CosmosError as exc:
        _fail(exc)
    finally:
        connector.close()
    output.parent.mkdir(parents=True, exist_ok=True)
    header = "# Draft generated by `cosmos bootstrap`; review every inference before publishing.\n"
    output.write_text(header + dump_project(project), encoding="utf-8", newline="\n")
    if report_path:
        report_path.write_text(
            json.dumps(report, default=str, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    typer.secho(
        f"draft written to {output}: {len(report['tables'])} tables, {len(report['keys'])} keys, "
        f"{len(report['relationships'])} relationships in {report['seconds']}s",
        fg=typer.colors.GREEN,
    )
    for key in report["keys"]:
        typer.echo(
            f"  key        {key['table']}.{key['column']} -> {key['entity']} ({key['source']})"
        )
    for rel in report["relationships"]:
        typer.echo(
            f"  join       {rel['from']} -> {rel['to']} "
            f"({rel['non_null']} rows, {rel['orphans']} without a match)"
        )
    for item in report["sensitivity"]:
        typer.secho(f"  lgpd       {item['column']}: {item['suggested']}", fg=typer.colors.YELLOW)
    for warning in report["warnings"]:
        typer.secho(f"  review     {warning}", fg=typer.colors.YELLOW)
    for issue in report["issues"]:
        typer.secho(f"  issue      {issue}", fg=typer.colors.RED)


def _glossary_resolver(graph):
    from cosmos_semantic.ontology import Glossary

    glossary = Glossary(graph.project)

    def resolve(text: str) -> str | None:
        hits = glossary.search(text, limit=1)
        return hits[0].maps_to if hits else None

    return resolve


@app.command("test")
def test_rules(model: ModelOpt = Path("semantic")) -> None:
    """Runs the business rules' examples on DuckDB, without touching the data sources."""
    from cosmos_semantic.ontology import run_rule_tests

    try:
        project = load_project(model)
        compile_project(project)
    except errors.CosmosError as exc:
        _fail(exc)
    results = run_rule_tests(project)
    for r in results:
        color = typer.colors.GREEN if r.passed else typer.colors.RED
        typer.secho(f"{r.rule}[{r.index}] {'ok' if r.passed else 'failed'} {r.detail}", fg=color)
    if any(not r.passed for r in results):
        raise typer.Exit(1)
    typer.secho(f"{len(results)} rule examples ok", fg=typer.colors.GREEN)


@app.command("import")
def import_cmd(
    kind: Annotated[
        str,
        typer.Argument(
            help="dbt, ossie, cube, powerbi (.bim or TMDL folder) or databricks (metric views)."
        ),
    ],
    source: Annotated[Path, typer.Argument(help="Source file or folder.")],
    output: Annotated[Path, typer.Option("--output", "-o", help="Output .yml file.")],
    schema_name: Annotated[
        str | None,
        typer.Option("--schema", help="Table schema (dbt, Cube, Databricks, Power BI fallback)."),
    ] = None,
    allow_policy_loss: Annotated[
        bool,
        typer.Option(
            "--allow-policy-loss",
            help=(
                "Cube: import even though access_policy entries Cosmos cannot express are "
                "dropped, which grants more access than Cube did."
            ),
        ),
    ] = False,
    rls_claim: Annotated[
        str | None,
        typer.Option(
            "--rls-claim",
            help=(
                "Power BI: the token claim compared with USERPRINCIPALNAME() in the row filters "
                "imported from row-level security (default: email)."
            ),
        ),
    ] = None,
) -> None:
    """Imports a model from dbt (latest and legacy), Apache Ossie, Cube (static YAML), Power BI
    (.bim or TMDL) or Databricks Unity Catalog metric views (YAML, version 0.1 and 1.1).
    A Cube access_policy Cosmos cannot express is refused unless --allow-policy-loss is given.
    Power BI row-level security of the form T[c] = USERPRINCIPALNAME() becomes row filters
    reading the --rls-claim claim; other roles are reported as warnings."""
    from cosmos_semantic.interchange import dump_project, import_model

    options: dict = (
        {"schema": schema_name}
        if kind in ("dbt", "cube", "powerbi", "databricks") and schema_name
        else {}
    )
    if kind == "cube" and allow_policy_loss:
        options["allow_policy_loss"] = True
    if rls_claim is not None:
        if kind != "powerbi":
            _fail(ValueError("--rls-claim applies to the Power BI import only"))
        options["rls_claim"] = rls_claim
    try:
        result = import_model(kind, source, **options)
        graph = compile_project(result.project, strict=False)
    except (errors.CosmosError, ValueError) as exc:
        _fail(exc)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(dump_project(result.project), encoding="utf-8", newline="\n")
    for warning in result.warnings:
        typer.secho(f"warning: {warning}", fg=typer.colors.YELLOW)
    for issue in graph.issues:
        color = typer.colors.RED if issue.severity == "error" else typer.colors.YELLOW
        typer.secho(str(issue), fg=color)
    p = result.project
    typer.secho(
        f"imported into {output}: {len(p.semantic_models)} models, {len(p.metrics)} metrics, "
        f"{len(p.business_rules)} rules, {len(result.warnings)} warnings",
        fg=typer.colors.GREEN,
    )
    if any(i.severity == "error" for i in graph.issues):
        raise typer.Exit(1)


def _identity_warnings() -> list[str]:
    """The identity settings in the environment `cosmos serve` would refuse or warn about
    (DEC-112), as warnings for `cosmos check`. Unreadable settings are `serve`'s to report."""
    from cosmos_semantic.auth import AuthSettings

    try:
        settings = AuthSettings.from_env()
    except Exception:
        return []
    problem = settings.startup_error()
    found = [f"cosmos serve refuses to start: {problem}"] if problem else []
    return found + settings.warnings()


def _service(model: Path, connections: Path):
    import logging

    from cosmos_semantic.auth import Authenticator, AuthSettings
    from cosmos_semantic.service import SemanticService

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    engine = Engine.from_paths(model, load_connections(connections))
    settings = AuthSettings.from_env()
    return SemanticService(engine), Authenticator(settings, engine.graph.project.user_context)


DEMO_FOLDER = Path("cosmos-demo")
# `cosmos serve --demo` accepts calls without credentials, so it never listens beyond this host.
DEMO_HOST = "127.0.0.1"
# The Host headers an anonymous server on DEMO_HOST answers (Starlette ignores the port).
LOOPBACK_HOSTS = ("127.0.0.1", "localhost")


def _demo_files(demo: str) -> list[Path]:
    """The files `cosmos init --demo <demo>` writes (see `starter.write_starter`), relative to
    the project folder."""
    from cosmos_semantic.demos import TPCH_MODEL
    from cosmos_semantic.packs import PACKS_DIR

    if demo == "tpch":
        models = [TPCH_MODEL]
    else:
        models = sorted((PACKS_DIR / "retail" / "semantic").glob("*.yml"))
    return [Path("semantic") / m.name for m in models] + [
        Path("connections.yml"),
        Path("dev-keys.yml"),
    ]


def _prepare_demo(demo: str) -> Path:
    """`cosmos serve --demo`: `cosmos init --demo <demo>` and `cosmos demo-data` into
    ./cosmos-demo. A folder that already holds that demo, with the `connections.yml`
    `cosmos init` generates, is reused: nothing is written if its data file exists, and only
    the data is loaded if it does not. Anything else is refused before any write, and so is a
    symbolic link in the way. Returns the folder."""
    import os

    from cosmos_semantic import demos
    from cosmos_semantic.starter import CONNECTIONS

    if demo not in demos.DEMOS:
        _fail(errors.ModelError(f"unknown demo `{demo}`; choose one of: {', '.join(demos.DEMOS)}"))
    folder = DEMO_FOLDER
    data_dir = folder / "data"
    data_file = data_dir / f"{demo}.duckdb"
    connections = folder / "connections.yml"
    expected = CONNECTIONS.replace("{demo}", demo)

    def refuse(reason: str) -> NoReturn:
        _fail(
            errors.ModelError(f"{reason}; move it or run from another folder (nothing was written)")
        )
        raise AssertionError  # unreachable: _fail exits

    # A link could point the demo's writes (or its anonymous server) at someone else's files.
    for path in [folder, data_dir, data_file] + [folder / p for p in _demo_files(demo)]:
        if path.is_symlink():
            refuse(f"./{path.as_posix()} is a symbolic link; `--demo` does not follow links")
    if folder.exists() and not folder.is_dir():
        refuse(f"./{folder} exists and is not a folder")
    existing = folder.is_dir() and any(folder.iterdir())

    def holds(name: str) -> bool:
        return all((folder / p).is_file() for p in _demo_files(name))

    if existing:
        if not holds(demo):
            others = [d for d in demos.DEMOS if d != demo and holds(d)]
            if others:
                _fail(
                    errors.ModelError(
                        f"./{folder} holds the {others[0]} demo; run `cosmos serve --demo "
                        f"{others[0]}`, or move the folder to start the {demo} demo"
                    )
                )
            refuse(f"./{folder} exists and is not a Cosmos {demo} demo project")
        if connections.read_text(encoding="utf-8") != expected:
            refuse(
                f"./{connections.as_posix()} is not the one `cosmos init --demo {demo}` "
                "generates, and `--demo` serves and loads only the demo's own DuckDB file"
            )
        if data_dir.exists() and not data_dir.is_dir():
            refuse(f"./{data_dir.as_posix()} exists and is not a folder")
        if data_file.exists() and not data_file.is_file():
            refuse(f"./{data_file.as_posix()} exists and is not a file")
    else:
        typer.echo(f"creating the {demo} demo in ./{folder}")
        _write_project(folder, force=False, demo=demo)
    # The demo's data lives in its own folder, whatever COSMOS_DUCKDB_PATH says elsewhere.
    data = data_file.absolute()
    os.environ["COSMOS_DUCKDB_PATH"] = str(data)
    # Never load or serve anything but that file, whatever connections.yml turned out to say.
    parsed = load_connections(connections)
    source = parsed.data_sources.get("local")
    if (
        parsed.default != "local"
        or set(parsed.data_sources) != {"local"}
        or source is None
        or source.type != "duckdb"
        or not source.path
        or Path(source.path).absolute() != data
    ):
        refuse(f"./{connections.as_posix()} does not point at ./{data_file.as_posix()} only")
    if data.exists():
        typer.echo(f"reusing the {demo} demo in ./{folder}")
    else:
        _load_demo_data(demo, "local", connections)
    return folder


def _loopback_hosts_only(api) -> None:
    """Answers 400 to a request whose Host header is not 127.0.0.1 or localhost (any port), so
    a web page cannot reach an anonymous loopback server through DNS rebinding."""
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    api.add_middleware(TrustedHostMiddleware, allowed_hosts=list(LOOPBACK_HOSTS))


@app.command()
def serve(
    ctx: typer.Context,
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
    host: str = "127.0.0.1",
    port: int = 8080,
    allow_anonymous: Annotated[
        bool, typer.Option(help="Accept calls without credentials (development only).")
    ] = False,
    demo: Annotated[
        str | None,
        typer.Option(
            help="ecommerce or tpch: create (or reuse) ./cosmos-demo with that demo and its "
            "data, and serve it in development mode (no credentials) on 127.0.0.1 only.",
        ),
    ] = None,
) -> None:
    """Starts the REST API (/v1) and the MCP server (/mcp) in the same process.

    Identity: COSMOS_OIDC_ISSUER and COSMOS_OIDC_AUDIENCE (provider tokens), or
    COSMOS_DEV_API_KEYS with development keys. COSMOS_PUBLIC_URL is the address clients use
    (for the OAuth protected resource metadata behind a proxy). With console sign-in
    (COSMOS_OIDC_CONSOLE_CLIENT_ID), COSMOS_OIDC_AUDIENCE is required.
    """
    import logging
    import os

    import uvicorn

    from cosmos_semantic.api import create_app
    from cosmos_semantic.mcp_server import build_mcp

    if demo is not None:
        # Development mode accepts calls without credentials: refuse any other address before
        # anything is written, rather than serve the demo to the network.
        if host != DEMO_HOST:
            _fail(
                errors.ModelError(
                    f"--demo accepts calls without credentials and listens on {DEMO_HOST} "
                    f"only; drop --host {host}"
                )
            )
        given = [
            f"--{name}"
            for name in ("model", "connections")
            # By name: Typer may vendor its own copy of click's ParameterSource.
            if getattr(ctx.get_parameter_source(name), "name", None) == "COMMANDLINE"
        ]
        if given:
            _fail(
                errors.ModelError(
                    f"--demo serves ./{DEMO_FOLDER} and takes no {' or '.join(given)}"
                )
            )
        folder = _prepare_demo(demo)
        model, connections = folder / "semantic", folder / "connections.yml"
        host, allow_anonymous = DEMO_HOST, True
        typer.secho(f"console: http://{DEMO_HOST}:{port}/console", fg=typer.colors.GREEN)
        identity = [n for n in ("COSMOS_OIDC_ISSUER", "COSMOS_DEV_API_KEYS") if os.environ.get(n)]
        if identity:
            typer.secho(
                f"warning: {' and '.join(identity)} set: --demo requires credentials, as "
                "`cosmos serve` does; unset them to use the demo without credentials",
                fg=typer.colors.YELLOW,
                err=True,
            )
        else:
            typer.echo("development mode: calls without credentials are accepted")
    try:
        service, authenticator = _service(model, connections)
    except errors.CosmosError as exc:
        _fail(exc)
    # DEC-112: console sign-in without an audience would accept tokens for any other app.
    problem = authenticator.settings.startup_error()
    if problem:
        _fail(errors.ModelError(problem))
    for warning in authenticator.settings.warnings():
        logging.getLogger("cosmos_semantic").warning("warning: %s", warning)
    if not authenticator.settings.enabled and not allow_anonymous:
        _fail(
            errors.ModelError(
                "set COSMOS_OIDC_ISSUER or COSMOS_DEV_API_KEYS, or use --allow-anonymous"
            )
        )
    mcp_app = build_mcp(service, authenticator).streamable_http_app(
        streamable_http_path="/", host=host
    )
    api = create_app(
        service,
        authenticator,
        allow_anonymous=allow_anonymous,
        mcp_app=mcp_app,
        public_url=os.environ.get("COSMOS_PUBLIC_URL"),
    )
    if allow_anonymous and host in LOOPBACK_HOSTS:
        _loopback_hosts_only(api)
    uvicorn.run(api, host=host, port=port)


@app.command()
def mcp(
    model: ModelOpt = Path("semantic"),
    connections: ConnOpt = Path("connections.yml"),
) -> None:
    """MCP server over stdio, for local clients. The user context comes from COSMOS_API_KEY."""
    from cosmos_semantic.mcp_server import build_mcp

    try:
        service, authenticator = _service(model, connections)
    except errors.CosmosError as exc:
        _fail(exc)
    build_mcp(service, authenticator).run("stdio")


if __name__ == "__main__":
    app()
