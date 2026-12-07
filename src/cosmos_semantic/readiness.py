"""Ready for agents (DEC-104): how well each metric is prepared for AI agents, and verified
questions.

Readiness is computed from the model, never set by hand. Each metric gets five checks:

- ``description``: the metric says what it measures;
- ``owner``: a team answers for it (its own ``owner``);
- ``synonyms``: a glossary concept maps to it with at least one synonym, so agents find it
  from the words people use;
- ``personal_data`` (a heuristic on names): every dimension an agent could group it by whose
  name looks like personal or sensitive data (an e-mail, a tax id, a health plan) is
  classified with ``sensitivity``;
- ``examples``: a verified question an agent can ask asks for it.

A verified question is a question tied to the request that answers it. ``cosmos check``
plans each one as an agent would ask it and, with a data source, runs it and compares the
rows with its ``expect``. The model is "approved for agents" when every metric passes every
check and every verified question has ``expect`` and passed its latest run on the current
model (the same ``model_hash``): planned only, never run, or run on an earlier version of the
model is not proof.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from cosmos_semantic.compiler import Issue, metric_refs, metrics_under
from cosmos_semantic.errors import CosmosError

if TYPE_CHECKING:
    from cosmos_semantic.compiler import SemanticGraph
    from cosmos_semantic.connectors import Connector
    from cosmos_semantic.spec import VerifiedQuestion

CHECKS = ("description", "owner", "synonyms", "personal_data", "examples")

# Verified questions are planned for the dialect of no data source in particular.
_PLAN_DIALECT = "duckdb"


# -- readiness -----------------------------------------------------------------------------


def _models_of(graph: SemanticGraph, metric: str) -> set[str]:
    """The models whose measures the metric reads, directly or through other metrics."""
    models = set()
    for name in metrics_under(graph, metric):
        for ref in metric_refs(graph.metrics[name]):
            if ref in graph.measure_owner:
                models.add(graph.measure_owner[ref])
    return models


def unclassified_dimensions(graph: SemanticGraph, metric: str) -> list[str]:
    """Dimensions an agent could group the metric by (its models and the models they join)
    whose column name looks like personal or sensitive data, without a ``sensitivity``."""
    from cosmos_semantic.bootstrap import _sensitivity

    reach: set[str] = set()
    for model in _models_of(graph, metric):
        reach |= graph.reachable(model)
    out = []
    for model in sorted(reach):
        node = graph.models[model]
        for dim in node.dimensions.values():
            if dim.name in graph.rules or dim.sensitivity:
                continue
            column = (dim.expr or dim.name).lower()
            if _sensitivity(dim.name.lower(), node.spec.table.lower()) or (
                column.isidentifier() and _sensitivity(column, node.spec.table.lower())
            ):
                out.append(f"{model}.{dim.name}")
    return out


def metric_readiness(graph: SemanticGraph, invalid: set[str] | None = None) -> list[dict[str, Any]]:
    """One row per metric: each check with whether it passes and, when not, how to fix it.
    ``invalid`` are the ids of verified questions an agent cannot ask: they do not count as
    examples."""
    if invalid is None:
        invalid = invalid_question_ids(graph)
    with_synonyms = {
        c.maps_to
        for c in graph.project.glossary
        if c.maps_to and any(labels for labels in c.alt_labels.values())
    }
    concepts = {c.maps_to for c in graph.project.glossary if c.maps_to}
    asked: dict[str, list[str]] = {}
    for vq in graph.project.verified_questions:
        if vq.id in invalid:
            continue
        for name in vq.request.get("metrics") or []:
            if isinstance(name, str):
                asked.setdefault(name, []).append(vq.id)
    rows = []
    for name, metric in graph.metrics.items():
        target = f"metric:{name}"
        unclassified = unclassified_dimensions(graph, name)
        checks = [
            _check(
                "description",
                bool((metric.description or "").strip()),
                f"Add a `description` to the metric `{name}`: what it measures, in one sentence.",
            ),
            _check(
                "owner",
                bool(metric.owner),
                f"Set `owner` on the metric `{name}` to the team that answers for it.",
            ),
            _check(
                "synonyms",
                target in with_synonyms,
                (
                    f"Add `alt_labels` to the glossary concept that maps to `{target}`."
                    if target in concepts
                    else f"Add a glossary concept with `maps_to: {target}` and `alt_labels`."
                ),
            ),
            _check(
                "personal_data",
                not unclassified,
                "Set `sensitivity` (`personal` or `sensitive`) on "
                + ", ".join(f"`{d}`" for d in unclassified)
                + ", or rename the dimension if it holds no personal data.",
                dimensions=unclassified,
            ),
            _check(
                "examples",
                name in asked,
                f"Add a verified question whose request asks for `{name}`.",
            ),
        ]
        passed = sum(1 for c in checks if c["ok"])
        rows.append(
            {
                "name": name,
                "type": metric.type,
                "description": metric.description,
                "owner": metric.owner,
                "score": round(100 * passed / len(checks)),
                "ready": passed == len(checks),
                "checks": checks,
                "verified_questions": asked.get(name, []),
            }
        )
    return rows


def _check(check: str, ok: bool, fix: str, **params: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"check": check, "ok": ok}
    if not ok:
        item["fix"] = fix
        item.update(params)
    return item


def readiness_report(
    graph: SemanticGraph,
    runs: list[dict[str, Any]] | None = None,
    *,
    model_hash: str | None = None,
) -> dict[str, Any]:
    """Readiness of every metric, the verified questions with their latest outcome, and
    whether the model is approved for agents. ``runs`` are check runs, oldest first; only the
    runs of the current model (``model_hash``) count, so a pass on an earlier version of the
    model proves nothing about this one."""
    problems = {i.location.split(".", 1)[1]: i.message for i in verified_question_issues(graph)}
    metrics = metric_readiness(graph, set(problems))
    latest: dict[str, dict[str, Any]] = {}
    for run in runs or []:
        if model_hash is None or run.get("model_hash") != model_hash:
            continue
        for item in run.get("verified_questions") or []:
            latest[item["id"]] = {"at": run["at"], "run_id": run["run_id"], **item}
    questions = []
    for vq in graph.project.verified_questions:
        questions.append(
            {
                "id": vq.id,
                "question": vq.question,
                "request": vq.request,
                "has_expect": vq.expect is not None,
                "problem": problems.get(vq.id),
                "latest": latest.get(vq.id),
            }
        )

    def outcome(q: dict[str, Any]) -> str | None:
        return q["latest"]["outcome"] if q["latest"] else None

    reasons = []
    not_ready = [m["name"] for m in metrics if not m["ready"]]
    if not_ready:
        reasons.append({"code": "metrics_not_ready", "count": len(not_ready)})
    if not questions:
        reasons.append({"code": "no_verified_questions"})
    groups = {
        "verified_invalid": [q for q in questions if q["problem"]],
        "verified_failing": [q for q in questions if outcome(q) in ("fail", "error")],
        # Planned only, or no run of this model yet: nothing proves the answer.
        "verified_not_run": [
            q for q in questions if not q["problem"] and outcome(q) in (None, "skipped")
        ],
        # It runs, but without `expect` nothing checks its values.
        "verified_unchecked": [
            q
            for q in questions
            if not q["problem"] and outcome(q) == "pass" and not q["has_expect"]
        ],
    }
    for code, items in groups.items():
        if items:
            reasons.append({"code": code, "count": len(items)})
    return {
        "approved": not reasons,
        "reasons": reasons,
        "checks": list(CHECKS),
        "metrics": metrics,
        "verified_questions": questions,
    }


# -- verified questions ----------------------------------------------------------------------


def verified_question_issues(graph: SemanticGraph) -> list[Issue]:
    """Errors for ``cosmos validate`` and ``cosmos check``: a duplicate id, a request that is
    not a valid request, or one the planner refuses when an agent asks it."""
    from cosmos_semantic.planner import Planner, Principal, QueryRequest

    issues: list[Issue] = []
    seen: set[str] = set()
    planner = Planner(graph, _PLAN_DIALECT)
    for vq in graph.project.verified_questions:
        where = f"verified_questions.{vq.id}"
        if vq.id in seen:
            issues.append(Issue("error", where, "duplicate verified question id"))
            continue
        seen.add(vq.id)
        try:
            request = QueryRequest.model_validate(vq.request)
        except ValidationError as exc:
            message = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'request'}: {e['msg']}"
                for e in exc.errors()
            )
            issues.append(Issue("error", where, f"invalid request: {message}"))
            continue
        try:
            planner.plan(request, Principal(user=vq.user, channel="mcp"))
        except CosmosError as exc:
            issues.append(
                Issue("error", where, f"an agent cannot ask it: {type(exc).__name__}: {exc}")
            )
    return issues


def invalid_question_ids(graph: SemanticGraph) -> set[str]:
    return {i.location.split(".", 1)[1] for i in verified_question_issues(graph)}


def check_verified_question(
    vq: VerifiedQuestion, graph: SemanticGraph, connector: Connector
) -> tuple[dict[str, Any], str]:
    """Runs one verified question as an agent and compares the rows with ``expect``.

    Returns the item for the runs log and the full detail. The item's ``detail`` never holds a
    value: the runs log reaches every console user, and the values were computed under the
    question's own ``user`` context, not theirs. The full detail, with the values that
    differ, is for the terminal and CI annotations of the person who ran the check."""
    from cosmos_semantic.planner import Planner, Principal, QueryRequest
    from cosmos_semantic.reference import _close, _norm, server_today

    item: dict[str, Any] = {
        "id": vq.id,
        "question": vq.question,
        "checked": vq.expect is not None,
    }

    def done(outcome: str, detail: str, full: str | None = None) -> tuple[dict[str, Any], str]:
        item.update(outcome=outcome, detail=detail)
        return item, full or detail

    try:
        request = QueryRequest.model_validate(vq.request)
        if request.as_of is None:
            request = request.model_copy(update={"as_of": server_today(connector)})
        planner = Planner(graph, connector.dialect, connector.config.schema_map)
        compiled = planner.plan(request, Principal(user=vq.user, channel="mcp"))
        rows = connector.execute(compiled.sql).to_pylist()
    except (CosmosError, ValidationError) as exc:
        # A database message may quote values: the log keeps the error type only.
        return done(
            "error", f"{type(exc).__name__}: question could not run", f"{type(exc).__name__}: {exc}"
        )
    item["rows"] = len(rows)
    if vq.expect is None:
        return done("pass", "ran; values not checked (no `expect`)")
    columns = [c.name for c in compiled.columns]
    unknown = sorted({k for row in vq.expect for k in row} - set(columns))
    if unknown:
        return done("fail", f"`expect` names columns the answer lacks: {unknown}")
    keys = [c for c in columns if any(c in row for row in vq.expect)]

    def norm(value: Any) -> Any:
        # Numbers compare as floats: `expect` may write 6000 where the database returns 6000.0.
        value = _norm(value)
        is_int = isinstance(value, int) and not isinstance(value, bool)
        return float(value) if is_int else value

    def key(row: tuple) -> tuple:
        return tuple((v is None, str(type(v)), v if v is not None else 0) for v in row)

    got = sorted((tuple(norm(r.get(c)) for c in keys) for r in rows), key=key)
    want = sorted((tuple(norm(r.get(c)) for c in keys) for r in vq.expect), key=key)
    if len(got) != len(want):
        return done("fail", f"{len(got)} rows, expected {len(want)}")
    for g_row, w_row in zip(got, want, strict=True):
        if not _close(g_row, w_row):
            differ = [
                k for k, g, w in zip(keys, g_row, w_row, strict=True) if not _close((g,), (w,))
            ]
            return done(
                "fail",
                f"values differ in {differ}",
                f"got {dict(zip(keys, g_row, strict=True))}, "
                f"expected {dict(zip(keys, w_row, strict=True))}",
            )
    return done("pass", f"{len(got)} row{'' if len(got) == 1 else 's'} as expected")


def agent_examples(graph: SemanticGraph, metric: str | None = None) -> list[dict[str, Any]]:
    """Verified questions as examples for agents: the question and the request to send.
    Questions an agent cannot ask (``verified_question_issues``) are left out."""
    invalid = invalid_question_ids(graph)
    return [
        {"id": vq.id, "question": vq.question, "request": vq.request}
        for vq in graph.project.verified_questions
        if vq.id not in invalid and (metric is None or metric in (vq.request.get("metrics") or []))
    ]
