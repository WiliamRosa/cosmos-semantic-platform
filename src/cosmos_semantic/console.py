"""Read-only views for the console (ADR 0012): what already exists, for people who decide.

Everything here is computed from the semantic model, the audit log (``COSMOS_AUDIT_LOG``) and
the check runs log (``COSMOS_RUNS_LOG``). Nothing is written and no data source is queried,
except by ``replay``, which goes through the service as before.

Health (state and reasons per member, see ``cosmos_semantic.health``) is shared with
``explain``. Its reasons are codes with parameters, never sentences, so the console can show
them in English or Portuguese.

Who sees what: any authenticated user sees the model, the graph and the health. The audit
records (who asked what) and usage per person are shown only to the subjects listed in
``COSMOS_CONSOLE_ADMINS``; everyone else sees only their own answers. A reconciliation's
stored row diff (DEC-65) is shown only to a viewer who could run the case themselves. A
model's freshness from ``cosmos check`` (DEC-90) is metadata measured with no user context;
its ``data_through`` and age are withheld when the model's row filters now need a user
attribute, since one record cannot stand for every user.

"Create my model" (DEC-108, ``cosmos_semantic.drafts``) is the one view that queries the data
source without a governed request: admins only, the catalog and aggregate checks only, and
the draft it returns is written nowhere.

"View as" (DEC-109, ``cosmos_semantic.view_as``) is for admins only: an answer as another
user would get it, with the viewer's own row filters applied too, so it never shows more
than the viewer may see; its evidence and audit record say it was produced under View as.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections import Counter, defaultdict
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cosmos_semantic.checks import run_ok
from cosmos_semantic.errors import CosmosError, NotFoundError, PolicyError, QueryError
from cosmos_semantic.expressions import USER_RE, describe_filter
from cosmos_semantic.health import RANK, Health, _latest_cases, _parse_at, latest_freshness

if TYPE_CHECKING:
    from collections.abc import Collection

    from cosmos_semantic.auth import AuthSettings
    from cosmos_semantic.planner import Principal, QueryRequest
    from cosmos_semantic.service import SemanticService
    from cosmos_semantic.trust import TrustBadges


log = logging.getLogger(__name__)

# The DuckDB files of the demo projects `cosmos init` writes (DEC-111): `ecommerce.duckdb`, which
# the Azure Marketplace image also ships, and `tpch.duckdb` for `cosmos init --demo tpch`.
DEMO_DUCKDB = "ecommerce.duckdb"
DEMO_DUCKDB_FILES = (DEMO_DUCKDB, "tpch.duckdb")


def _worst(*states: str) -> str:
    return max(states, key=RANK.__getitem__) if states else "unchecked"


class Console:
    def __init__(
        self,
        service: SemanticService,
        *,
        runs_path: str | Path | None = None,
        admins: set[str] | None = None,
    ) -> None:
        self.service = service
        self.graph = service.engine.graph
        # The service's health (COSMOS_RUNS_LOG), unless another runs log is given here.
        self.health = (
            service.health if runs_path is None else Health(self.graph, runs_path=runs_path)
        )
        self.runs_path = self.health.runs_path
        # The same admins as the service (COSMOS_CONSOLE_ADMINS), unless given here.
        self.admins = service.admins if admins is None else admins

    # -- access ------------------------------------------------------------------

    def is_admin(self, principal: Principal) -> bool:
        # `--allow-anonymous` is for local development; the person at the keyboard sees all.
        if principal.local_anonymous:
            return True
        return principal.subject is not None and principal.subject in self.admins

    def _require_admin(self, principal: Principal) -> None:
        if not self.is_admin(principal):
            raise PolicyError("only console admins (COSMOS_CONSOLE_ADMINS) see this")

    # -- model facts (fixed for the life of the process) -------------------------

    @cached_property
    def _knowledge(self):
        from cosmos_semantic.knowledge import build_graph

        return build_graph(self.graph)

    @property
    def _rule_tests(self) -> dict[str, dict[str, Any]]:
        return self.health.rule_tests

    @cached_property
    def _owners(self) -> dict[str, str]:
        from cosmos_semantic.knowledge import owned_items

        return dict(owned_items(self.graph))

    # -- logs ----------------------------------------------------------------------

    def _audit(self) -> list[dict[str, Any]]:
        from cosmos_semantic.usage import read_audit

        path = self.service.audit_path
        if path is None or not path.exists():
            return []
        return list(read_audit(path))

    def _runs(self) -> list[dict[str, Any]]:
        return self.health.runs()

    def _readable_runs(self) -> tuple[list[dict[str, Any]], bool]:
        """The check runs and whether the log could not be read (DEC-183): a malformed line
        gives no runs and ``True`` instead of an exception, so a view answers
        ``runs_log_unreadable`` rather than a 500. One bad line makes the whole log unreadable
        (DEC-175): skipping it could present an older check as the latest one."""
        try:
            return self._runs(), False
        except (OSError, ValueError) as exc:  # JSON and shape errors are ValueErrors
            # The type only, as in `explain`: the message of a parse error may quote the file.
            log.warning("cannot read the check runs log: %s", type(exc).__name__)
            return [], True

    def _freshness_withheld(self, time_dimension: str) -> bool:
        """Whether a model's freshness depends on who asks (DEC-90): its freshness query does
        not compile without a user context, because a row filter needs a user attribute. Any
        other failure to compile withholds it too."""
        from cosmos_semantic.planner import Principal

        try:
            self.service.engine.compile_time_range(time_dimension, Principal(channel="api"))
        except (CosmosError, KeyError):
            return True
        return False

    def _scoped_freshness(
        self, entries: list[dict[str, Any]], principal: Principal | None = None
    ) -> list[dict[str, Any]]:
        """Freshness entries without the day and age of a model whose freshness depends on
        the user (``withheld: row_filters``). Only admins see an entry's ``detail``; everyone
        sees its ``status`` and ``reason``."""
        admin = principal is not None and self.is_admin(principal)
        out = []
        cache: dict[str, bool] = {}
        for entry in entries:
            if not admin and "detail" in entry:
                entry = {k: v for k, v in entry.items() if k != "detail"}
            member = entry.get("time_dimension")
            if not isinstance(member, str) or entry.get("data_through") is None:
                out.append(entry)
                continue
            if member not in cache:
                cache[member] = self._freshness_withheld(member)
            if cache[member]:
                entry = {**entry, "data_through": None, "age_days": None, "withheld": "row_filters"}
            out.append(entry)
        return out

    def freshness(
        self, runs: list[dict[str, Any]] | None = None, principal: Principal | None = None
    ) -> list[dict[str, Any]]:
        """The latest freshness of each model that declares it (DEC-90), for the Checks page:
        one row per model, ``not_checked`` when no check run has measured it."""
        latest = latest_freshness(self._runs() if runs is None else runs)
        rows = []
        for name in sorted(self.graph.models):
            dim = self.graph.models[name].spec.freshness_dimension()
            if dim is None or dim.freshness is None:
                continue
            row = {
                "model": name,
                "time_dimension": f"{name}.{dim.name}",
                "max_age": dim.freshness.max_age,
            }
            record = latest.get(name)
            if record is None:
                row["status"] = "not_checked"
            else:
                row |= {
                    k: record.get(k)
                    for k in (
                        "status",
                        "as_of",
                        "data_through",
                        "age_days",
                        "at",
                        "run_id",
                        "freshness_mode",
                    )
                }
                for key in ("reason", "detail"):
                    if key in record:
                        row[key] = record[key]
            rows.append(row)
        return self._scoped_freshness(rows, principal)

    def data_freshness(
        self,
        principal: Principal,
        *,
        today: dt.date | None = None,
        only: Collection[str] | None = None,
    ) -> dict[str, Any]:
        """Whether the data of each model is current, for agents (DEC-129): the ``fresh``
        badge's judgment per model that declares ``freshness``, from the latest ``cosmos
        check`` with a data source (DEC-116); no data source is queried. ``status`` is the
        worst model's (``no``, ``warn``, ``unknown``, ``yes``), and ``unknown`` when no model
        declares freshness or no check has measured one. A model's ``data_through`` and
        ``age_days`` are withheld as on the Checks page when its row filters need a user
        attribute; a failed check's ``detail`` is never shown. ``only`` restricts the answer to
        those models, as the evidence of an answer does for the models it reads (DEC-178):
        the overall ``status`` is then the worst of theirs."""
        from cosmos_semantic.trust import _FRESH_RANK, judge_freshness, local_today

        day = today or local_today(self.graph)
        unreadable = False
        try:
            latest = latest_freshness(self._runs())
        except (OSError, ValueError) as exc:  # unreadable runs log; JSON and shape errors
            # (`checks.RunsLogError`, DEC-175) are ValueErrors. The type only, as in `explain`:
            # the message of a parse error may quote the file.
            log.warning("cannot read the check runs log: %s", type(exc).__name__)
            latest, unreadable = {}, True
        model_hash = self.service.evidence.model_hash
        models: list[dict[str, Any]] = []
        undeclared: list[str] = []
        withheld: dict[str, bool] = {}
        names = self.graph.models if only is None else set(only) & set(self.graph.models)
        for name in sorted(names):
            dim = self.graph.models[name].spec.freshness_dimension()
            if dim is None or dim.freshness is None:
                undeclared.append(name)
                continue
            member = f"{name}.{dim.name}"
            record = latest.get(name)
            status, reason = judge_freshness(name, dim.freshness, record, day, model_hash)
            measured = record is not None and record.get("status") not in (None, "skipped")
            row: dict[str, Any] = {
                "model": name,
                "time_dimension": member,
                "max_age": dim.freshness.max_age,
                "status": status,
                "reason": reason["code"],
                "checked_at": record.get("at") if measured else None,
                "checked_on": reason.get("checked_on"),
                "data_through": reason.get("data_through"),
                "age_days": reason.get("age_days"),
            }
            if row["data_through"] is not None:
                if member not in withheld:
                    withheld[member] = self._freshness_withheld(member)
                if withheld[member]:
                    row |= {"data_through": None, "age_days": None, "withheld": "row_filters"}
            models.append(row)
        ats = [m["checked_at"] for m in models if m["checked_at"]]
        oldest = dt.datetime.min.replace(tzinfo=dt.UTC)
        checked_at = max(ats, key=lambda a: _parse_at(a) or oldest) if ats else None
        if not models:
            status, reason = "unknown", "freshness_not_declared"
        elif unreadable:
            status, reason = "unknown", "runs_log_unreadable"
        elif not ats:
            status, reason = "unknown", "freshness_not_checked"
        else:
            status = max((m["status"] for m in models), key=_FRESH_RANK.__getitem__)
            reason = None
        out: dict[str, Any] = {
            "status": status,
            "today": day.isoformat(),
            "checked_at": checked_at,
            "models": models,
            "undeclared": undeclared,
        }
        if reason:
            out["reason"] = reason
        return out

    # -- health ----------------------------------------------------------------------

    def _health(self) -> dict[str, dict[str, Any]]:
        """State and reasons per knowledge-graph node id (`metric:x`, `rule:y`, ...); every
        member ``runs_log_unreadable`` when the runs log cannot be read (DEC-175)."""
        try:
            return self.health.states()
        except (OSError, ValueError) as exc:  # JSON and shape errors are ValueErrors
            # The type only: the message of a parse error may quote the file.
            log.warning("cannot read the check runs log: %s", type(exc).__name__)
            return self.health.unreadable_states()

    def _trust(self) -> TrustBadges:
        """Trust badges per metric and measure (DEC-105, see ``cosmos_semantic.trust``)."""
        from cosmos_semantic.trust import TrustBadges

        declared: list[tuple[str, list[str]]] | None = None
        unreadable = False
        if self.service.cases_path is not None:
            try:
                declared = [(c.id, list(c.request.metrics)) for c in self.service._cases()]
            except QueryError:
                unreadable = True
        runs, runs_unreadable = self._readable_runs()
        return TrustBadges(
            self.graph,
            self.health.deps,
            model_hash=self.service.evidence.model_hash,
            declared_cases=declared,
            cases_unreadable=unreadable,
            runs=runs,
            runs_unreadable=runs_unreadable,
            latest_cases=_latest_cases(runs),
        )

    # -- views -------------------------------------------------------------------------

    def overview(self, principal: Principal) -> dict[str, Any]:
        g, project = self.graph, self.graph.project
        health = self._health()
        metric_states = Counter(
            v["state"] for k, v in health.items() if k.startswith("metric:") and k[7:] in g.metrics
        )
        rule_tests = self._rule_tests.values()
        runs, unreadable = self._readable_runs()
        # Partial runs (one case through the API or MCP, DEC-45) neither stand for the latest
        # check nor push full runs out of the history.
        full = [r for r in runs if not r.get("partial")]
        latest = full[-1] if full else None
        audit = self._audit()  # query records only: `reconcile` and `dimension_values` are not
        since = dt.datetime.now(dt.UTC) - dt.timedelta(days=30)
        recent = [r for r in audit if dt.datetime.fromisoformat(r["at"]) >= since]
        by_day: dict[str, Counter] = defaultdict(Counter)
        for record in recent:
            day = record["at"][:10]
            by_day[day]["queries"] += 1
            by_day[day]["agent"] += (record.get("principal") or {}).get("channel") == "mcp"
            by_day[day]["errors"] += record.get("outcome") != "ok"
        top = Counter(
            m
            for r in recent
            if r.get("outcome") == "ok"
            for m in (r.get("request") or {}).get("metrics", [])
        )
        durations = sorted(r["duration_ms"] for r in recent if r.get("duration_ms") is not None)
        return {
            "timezone": project.timezone or "UTC",
            "model_hash": self.service.evidence.model_hash,
            "counts": {
                "models": len(g.models),
                "metrics": len(g.metrics),
                "measures": len(g.measure_owner),
                "rules": len(g.rules),
                "concepts": len(project.glossary),
                "processes": len(project.processes),
                "systems": len(project.systems),
                "teams": len(project.teams),
            },
            "governance": {
                "metrics_with_owner": sum(1 for m in g.metrics if f"metric:{m}" in self._owners),
                "metrics_described": sum(1 for m in g.metrics.values() if m.description),
                "rules_with_owner": sum(1 for r in g.rules if f"rule:{r}" in self._owners),
                "rules_with_tests": sum(1 for t in rule_tests if t["total"]),
                "rule_tests_total": sum(t["total"] for t in rule_tests),
                "rule_tests_failed": sum(t["failed"] for t in rule_tests),
                "metric_health": {s: metric_states.get(s, 0) for s in RANK},
            },
            "latest_check": _run_summary(latest) if latest else None,
            "checks": [_run_summary(r) for r in full[-30:]],
            "freshness": self.freshness(runs, principal),
            "runs_log_unreadable": unreadable,
            "usage": {
                "available": self.service.audit_path is not None,
                "queries_30d": len(recent),
                "agent_queries_30d": sum(c["agent"] for c in by_day.values()),
                "errors_30d": sum(c["errors"] for c in by_day.values()),
                "p50_ms": _percentile(durations, 50),
                "p95_ms": _percentile(durations, 95),
                "by_day": [{"day": d, **by_day[d]} for d in sorted(by_day)],
                "top_metrics": [{"metric": m, "queries": n} for m, n in top.most_common(8)],
            },
            "viewer": {"subject": principal.subject, "admin": self.is_admin(principal)},
        }

    def onboarding(
        self,
        *,
        auth: AuthSettings | None,
        allow_anonymous: bool,
        base_url: str,
        mcp: bool = True,
    ) -> dict[str, Any]:
        """The "Get started" checklist: each step's state from what the server knows now.

        Read-only and cheap: no data source is queried (a probe could start a paid warehouse,
        wait for a timeout or lock a DuckDB file that ``cosmos check`` needs). A source counts
        as verified when an audited answer or a check run used it, or, for DuckDB, when its
        file exists. Only booleans and counts are returned, never who asked what, and nothing
        about credentials beyond the identity mode and the OIDC issuer URL, which
        ``/.well-known/oauth-protected-resource`` already publishes.

        Each step is ``{id, state, code, params}``: ``state`` is ``done``, ``todo`` or
        ``unavailable``, and ``code`` with ``params`` let the console word it in en and pt.
        """
        g = self.graph
        audit = self._audit() if self.service.audit_path is not None else None
        runs: list[dict[str, Any]] | None = None
        unreadable = False
        if self.runs_path:
            all_runs, unreadable = self._readable_runs()
            runs = [r for r in all_runs if not r.get("partial")]
        steps = [
            self._step_data_source(audit, runs),
            _step(
                "model",
                "done" if g.metrics else "todo",
                "loaded" if g.metrics else "no_metrics",
                models=len(g.models),
                metrics=len(g.metrics),
                rules=len(g.rules),
            ),
            _step_identity(auth, allow_anonymous),
        ]
        if audit is None:
            steps += [
                _step("first_answer", "unavailable", "no_audit_log"),
                _step("agent_connected", "unavailable", "no_audit_log"),
            ]
        else:
            ok = [r for r in audit if r.get("outcome") == "ok"]
            agent = sum(1 for r in ok if (r.get("principal") or {}).get("channel") == "mcp")
            steps += [
                _step(
                    "first_answer",
                    "done" if ok else "todo",
                    "answered" if ok else "no_answers",
                    answers=len(ok),
                ),
                _step(
                    "agent_connected",
                    "done" if agent else "todo",
                    "agent_answered" if agent else "no_agent_answers",
                    answers=agent,
                ),
            ]
        if runs is None:
            steps.append(_step("checks", "unavailable", "no_runs_log"))
        elif unreadable:
            steps.append(_step("checks", "todo", "runs_log_unreadable"))
        else:
            steps.append(
                _step(
                    "checks",
                    "done" if runs else "todo",
                    "checked" if runs else "no_runs",
                    runs=len(runs),
                    latest_ok=run_ok(runs[-1]) if runs else None,
                )
            )
        total = len(g.metrics)
        owned = {m for m in g.metrics if f"metric:{m}" in self._owners}
        described = {n for n, m in g.metrics.items() if m.description}
        complete = len(owned & described)
        steps.append(
            _step(
                "ownership",
                "done" if total and complete == total else "todo",
                "owned" if total and complete == total else "missing_owners",
                metrics=total,
                with_owner=len(owned),
                described=len(described),
                complete=complete,
            )
        )
        return {
            "steps": steps,
            "api_url": base_url,
            "mcp_url": f"{base_url}/mcp/" if mcp else None,
        }

    def _step_data_source(
        self, audit: list[dict[str, Any]] | None, runs: list[dict[str, Any]] | None
    ) -> dict[str, Any]:
        engine = self.service.engine
        sources = engine.connections.data_sources
        if not sources:
            return _step("data_source", "todo", "no_source", sources=0)
        try:
            name = engine._source_name(None)
        except CosmosError:
            return _step("data_source", "todo", "no_default", sources=len(sources))
        config = sources[name]
        params: dict[str, Any] = {"source": name, "type": config.type, "sources": len(sources)}
        # The Azure Marketplace image and `cosmos demo-data` load the example into this file.
        demo = config.type == "duckdb" and Path(config.path or "").name in DEMO_DUCKDB_FILES
        params["demo"] = demo
        if any(r.get("outcome") == "ok" and r.get("data_source") == name for r in audit or []):
            verified = "answers"
        elif any(r.get("data_source") == name for r in runs or []):
            verified = "checks"
        elif config.type == "duckdb" and config.path and Path(config.path).exists():
            verified = "file"
        else:
            verified = None
        params["verified_by"] = verified
        if config.type == "duckdb" and config.path and not Path(config.path).exists():
            return _step("data_source", "todo", "file_missing", **params)
        if demo:
            return _step("data_source", "todo", "demo_data", **params)
        if verified is None:
            return _step("data_source", "todo", "not_verified", **params)
        return _step("data_source", "done", "connected", **params)

    def processes(self) -> list[dict[str, Any]]:
        health = self._health()
        out = []
        for process in self.graph.project.processes:
            node = f"process:{process.name}"
            sub = self._knowledge.focus(node)
            kinds = Counter(n["kind"] for n in sub.nodes.values())
            states = Counter(health.get(n, {}).get("state", "unchecked") for n in sub.nodes)
            out.append(
                {
                    "name": process.name,
                    "description": process.description,
                    "owner": process.owner,
                    "systems": process.systems,
                    "state": health[node]["state"],
                    "reasons": health[node]["reasons"],
                    "metrics": kinds.get("metric", 0),
                    "rules": kinds.get("rule", 0),
                    "failing": states.get("failing", 0),
                }
            )
        return out

    def graph_view(self, focus: str | None = None) -> dict[str, Any]:
        """The knowledge graph (or the part around ``focus``) with health and usage per node."""
        from cosmos_semantic.knowledge import owner_of

        kg = self._knowledge.focus(focus) if focus else self._knowledge
        health = self._health()
        usage = Counter(
            m for r in self._audit() for m in (r.get("request") or {}).get("metrics", [])
        )
        nodes = []
        for node in kg.as_dict()["nodes"]:
            item = dict(node)
            state = health.get(node["id"])
            if state:
                item["state"], item["reasons"] = state["state"], state["reasons"]
            elif node["kind"] in ("metric", "rule"):
                item["state"], item["reasons"] = "unchecked", []
            if node["kind"] in ("metric", "measure"):
                item["queries"] = usage.get(node["name"], 0)
            if "owner" not in item and (owner := owner_of(self.graph, node["id"])):
                item["owner"] = owner  # measures and dimensions inherit their model's owner
            nodes.append(item)
        return {"focus": focus, "nodes": nodes, "edges": kg.edges}

    def catalog(self) -> dict[str, Any]:
        from cosmos_semantic.knowledge import owner_of

        g = self.graph
        health = self._health()
        trust = self._trust().all()
        usage = Counter(
            m for r in self._audit() for m in (r.get("request") or {}).get("metrics", [])
        )
        concepts_for: dict[str, list[str]] = defaultdict(list)
        for concept in g.project.glossary:
            if concept.maps_to:
                concepts_for[concept.maps_to].append(concept.concept)

        def row(member: str, kind: str, name: str, description: str | None, **extra):
            state = health.get(member, {"state": "unchecked", "reasons": []})
            return {
                "id": member,
                "kind": kind,
                "name": name,
                "description": description,
                "owner": owner_of(g, member),
                "state": state["state"],
                "reasons": state["reasons"],
                "concepts": concepts_for.get(member, []),
                **({"trust": trust[member]} if member in trust else {}),
                **extra,
            }

        items = [
            row(
                f"metric:{n}",
                "metric",
                n,
                m.description,
                type=m.type,
                queries=usage.get(n, 0),
                **({"format": m.format.metadata()} if m.format else {}),
            )
            for n, m in g.metrics.items()
        ]
        items += [
            row(
                f"measure:{n}",
                "measure",
                n,
                g.models[owner].measures[n].description,
                type=g.models[owner].measures[n].agg,
                model=owner,
                queries=usage.get(n, 0),
            )
            for n, owner in g.measure_owner.items()
        ]
        items += [
            row(
                f"rule:{n}",
                "rule",
                n,
                r.description,
                type=r.kind,
                versions=len(r.history) + 1,
                tests=self._rule_tests.get(n, {}).get("total", 0),
            )
            for n, r in g.rules.items()
        ]
        items += [
            {
                "id": f"concept:{c.concept}",
                "kind": "concept",
                "name": c.concept,
                "label": c.pref_label,
                "synonyms": c.alt_labels,
                "description": c.definition,
                "maps_to": c.maps_to,
            }
            for c in g.project.glossary
        ]
        return {"items": items}

    def readiness(self) -> dict[str, Any]:
        """Ready for agents (DEC-104): each metric's readiness checks with how to fix each
        gap, the verified questions with their latest check, and whether the model is
        approved for agents. Computed from the model and the check runs, never set by hand."""
        from cosmos_semantic.readiness import readiness_report

        # Only runs of this version of the model prove its verified questions.
        runs, unreadable = self._readable_runs()
        report = readiness_report(self.graph, runs, model_hash=self.service.evidence.model_hash)
        return {**report, "runs_log_unreadable": unreadable}

    @cached_property
    def _metrics_by_model(self) -> dict[str, list[str]]:
        """The metrics each model feeds: those that read one of its measures, directly or
        through other metrics (ratios, derived, cumulative and offset metrics)."""
        from cosmos_semantic.impact import DependencyGraph

        deps = DependencyGraph(self.graph).dependents
        out: dict[str, list[str]] = {}
        for model in self.graph.models:
            seen: set[str] = set()
            stack = [f"measure:{m}" for m, o in self.graph.measure_owner.items() if o == model]
            while stack:
                for user in deps.get(stack.pop(), ()):
                    if user.startswith("metric:") and user not in seen:
                        seen.add(user)
                        stack.append(user)
            out[model] = [m for m in self.graph.metrics if f"metric:{m}" in seen]
        return out

    def model_map(self, principal: Principal) -> dict[str, Any]:
        """Models as boxes and joins as lines, for the model map (metadata only, no values).

        Each model carries its measures, the metrics it feeds and the business rules bound to
        it, each with its health, plus whether it holds personal or sensitive dimensions and
        whether row filters guard it. The row filter expressions are shown to admins only."""
        from cosmos_semantic.knowledge import owner_of

        g = self.graph
        health = self._health()
        admin = self.is_admin(principal)
        labels: dict[str, dict[str, str]] = {}
        for concept in g.project.glossary:
            if concept.maps_to:
                labels.setdefault(concept.maps_to, dict(concept.pref_label))

        def state(member: str) -> dict[str, Any]:
            item = health.get(member, {"state": "unchecked", "reasons": []})
            return {"state": item["state"], "reasons": item["reasons"]}

        models = []
        for name, node in g.models.items():
            spec = node.spec
            keys = [e.name for e in node.entities.values() if e.type in ("primary", "unique")]
            label = labels.get(f"model:{name}") or next(
                (labels[f"entity:{k}"] for k in keys if f"entity:{k}" in labels), None
            )
            measures = [
                {"name": m, "agg": measure.agg, "description": measure.description}
                | state(f"measure:{m}")
                for m, measure in node.measures.items()
            ]
            metrics = [
                {
                    "name": m,
                    "type": g.metrics[m].type,
                    "description": g.metrics[m].description,
                }
                | state(f"metric:{m}")
                for m in self._metrics_by_model[name]
            ]
            rules = [
                {"name": r, "kind": rule.kind, "description": rule.description} | state(f"rule:{r}")
                for r, rule in g.rules.items()
                if name in g.rule_models.get(r, [])
            ]
            levels = {d.sensitivity for d in node.dimensions.values() if d.sensitivity}
            item: dict[str, Any] = {
                "name": name,
                "label": label,
                "description": spec.description,
                "table": spec.table,
                "data_source": spec.data_source,
                "owner": owner_of(g, f"model:{name}"),
                # Rules bound to the model appear as dimensions too; they are counted as rules.
                "dimensions": sum(1 for d in node.dimensions if d not in g.rules),
                "measures": measures,
                "metrics": metrics,
                "rules": rules,
                "personal_data": "personal" in levels,
                "sensitive_data": "sensitive" in levels,
                "row_filters": bool(spec.row_filters),
                "state": _worst(*(x["state"] for x in metrics + measures + rules)),
            }
            if admin and spec.row_filters:
                item["row_filter_rules"] = [
                    {"name": f.name, "filter": f.filter} for f in spec.row_filters
                ]
            models.append(item)
        joins = [
            {
                "from": e.source,
                "to": e.target,
                # The compiler only infers many-to-one joins: a foreign key to a primary or
                # unique key, so each `from` row matches at most one `to` row.
                "relationship": "many_to_one",
                "entity": e.entity,
                "keys": [{"from": e.source_expr, "to": e.target_expr}],
            }
            for edges in g.edges.values()
            for e in edges
        ]
        return {"models": models, "joins": joins, "viewer": {"admin": admin}}

    def member(self, member_id: str, principal: Principal) -> dict[str, Any]:
        from cosmos_semantic.impact import analyze

        detail = self.service.catalog.explain(member_id)
        kind = detail["kind"]
        key = f"{kind}:{detail['name']}"
        health = self._health().get(key)
        out: dict[str, Any] = {"detail": detail, "health": health}
        if kind in ("metric", "measure"):
            out["formula"] = self.service.evidence.formula(detail["name"])
            out["trust"] = self._trust().badges(key)
        if kind == "rule":
            out["tests"] = self._rule_tests.get(detail["name"])
        if kind in ("metric", "measure", "rule", "model", "system", "dimension"):
            # Consumers (who queried the affected members) come from the audit log: admins only.
            audit = self.service.audit_path if self.is_admin(principal) else None
            if audit is not None and not audit.exists():
                audit = None
            try:
                out["impact"] = analyze(self.graph, [key], audit_path=audit)
            except QueryError:
                out["impact"] = None
        runs, unreadable = self._readable_runs()
        out["runs_log_unreadable"] = unreadable
        if kind in ("metric", "measure"):
            # The latest result of each case: the run history lives on the checks page.
            latest: dict[str, dict[str, Any]] = {}
            for run in runs:
                for case in run["reconciliations"]:
                    if detail["name"] in case["metrics"]:
                        latest[case["id"]] = {"at": run["at"], "run_id": run["run_id"], **case}
            out["reconciliations"] = list(latest.values())
        recent = [
            r
            for r in reversed(self._audit())
            if self._mentions(r, kind, detail["name"])
            and (self.is_admin(principal) or _subject(r) == principal.subject)
        ]
        out["recent_answers"] = [_answer_row(r) for r in recent[:10]]
        return out

    @staticmethod
    def _mentions(record: dict[str, Any], kind: str, name: str) -> bool:
        request = record.get("request") or {}
        if kind in ("metric", "measure"):
            return name in request.get("metrics", [])
        if kind == "rule":
            return name in record.get("rules", [])
        return False

    def answers(
        self,
        principal: Principal,
        *,
        limit: int = 50,
        offset: int = 0,
        metric: str | None = None,
    ) -> dict[str, Any]:
        """Audited answers the principal may see, newest first, one page at a time.

        ``total`` counts every visible answer, so the console can page through all of them.
        """
        admin = self.is_admin(principal)
        visible = [
            record
            for record in reversed(self._audit())
            if (admin or _subject(record) == principal.subject)
            and (not metric or metric in (record.get("request") or {}).get("metrics", []))
        ]
        limit, offset = max(limit, 1), max(offset, 0)
        return {
            "scope": "everyone" if admin else "yours",
            "answers": [_answer_row(r) for r in visible[offset : offset + limit]],
            "total": len(visible),
            "offset": offset,
            "limit": limit,
        }

    def answer(self, query_id: str, principal: Principal) -> dict[str, Any]:
        record = self.service.find_audit(query_id)
        if not self.is_admin(principal) and _subject(record) != principal.subject:
            raise PolicyError("this answer belongs to another user")
        request = record.get("request") or {}
        formulas = {}
        for name in request.get("metrics", []):
            try:
                formulas[name] = self.service.evidence.formula(name)
            except (QueryError, KeyError):
                formulas[name] = None
        rules = []
        for name in record.get("rules", []):
            try:
                rules.append(self.service.catalog.explain(f"rule:{name}"))
            except QueryError:
                rules.append({"name": name, "missing": True})
        return {
            **_answer_row(record),
            "request": request,
            "user_context": (record.get("principal") or {}).get("user_context"),
            "sql": record.get("sql"),
            "hashes": {k: record.get(k) for k in ("model_hash", "sql_hash", "result_hash")},
            "model_changed": record.get("model_hash") != self.service.evidence.model_hash,
            "formulas": formulas,
            "rules": rules,
        }

    def usage(self, principal: Principal) -> dict[str, Any]:
        from cosmos_semantic.usage import usage_report

        self._require_admin(principal)
        if self.service.audit_path is None or not self.service.audit_path.exists():
            return {"available": False}
        report = usage_report(self.service.audit_path, self.service.engine.connections, self.graph)
        return {"available": True, **report}

    def runs(
        self, principal: Principal | None = None, *, limit: int = 30, offset: int = 0
    ) -> dict[str, Any]:
        """Check runs, newest first, one page at a time; ``total`` counts every run. Freshness
        entries are scoped for ``principal`` (``_scoped_freshness``)."""
        all_runs, unreadable = self._readable_runs()
        runs = list(reversed(all_runs))
        limit, offset = max(limit, 1), max(offset, 0)
        page = [
            {**r, "freshness": self._scoped_freshness(r["freshness"], principal)}
            if r.get("freshness")
            else r
            for r in runs[offset : offset + limit]
        ]
        return {
            "available": self.runs_path is not None,
            "runs_log_unreadable": unreadable,
            "runs": page,
            "total": len(runs),
            "offset": offset,
            "limit": limit,
        }

    def reconciliation(self, case_id: str, principal: Principal) -> dict[str, Any]:
        """One declared reconciliation case for the detail panel on the Health page (DEC-65):
        its latest result in the runs log (outcome, causes, tolerance, totals), whether that
        result is stale, and the latest stored report with the rows that do not match (at
        most ``MAX_RECONCILE_DIFF_ROWS``).

        The report is the one the service kept from the case's latest run through the API or
        MCP. It holds data, so it is shown only when this viewer could run the case: the
        governed request compiles under the viewer's policies without row filters, the case's
        SQL reads no table a row filter guards, the case is unchanged since that run, and the runs
        log can be read (DEC-190) and still exists (DEC-198), so the report is known not to be
        superseded. Without a configured runs log the service replaces the kept report on
        every run, so nothing else is needed. Rows
        keyed by personal or sensitive dimensions are shown to admins only. Otherwise
        ``report`` is null and ``report_withheld`` says why. ``can_run`` tells whether the
        console offers "Run now" (admins); the run itself is ``POST /v1/reconcile/{case}``."""
        from cosmos_semantic.service import MAX_RECONCILE_DIFF_ROWS
        from cosmos_semantic.spec import parse_max_age

        cases, cases_hash = self.service._load_cases()
        case = next((c for c in cases if c.id == case_id), None)
        if case is None:
            raise NotFoundError("no reconciliation case with that id is declared")
        latest = None
        runs, unreadable = self._readable_runs()
        for run in reversed(runs):
            item = next((r for r in run.get("reconciliations") or [] if r["id"] == case.id), None)
            if item is not None:
                latest = {
                    **item,
                    "run_id": run["run_id"],
                    "at": run.get("at"),
                    "partial": bool(run.get("partial")),
                }
                break
        settings = self.graph.project.health
        max_age = settings.max_age if settings and settings.max_age else None
        stale = False
        if latest is not None and max_age is not None:
            limit = parse_max_age(max_age)
            when = _parse_at(latest.get("at"))
            stale = limit is not None and (when is None or dt.datetime.now(dt.UTC) - when > limit)

        stored = self.service.reconcile_reports.get(case.id)
        withheld: str | None = None
        if stored is None:
            withheld = "not_kept"
        elif unreadable:
            # Without the runs log the report cannot be checked for `superseded` (DEC-190):
            # the console never shows a reconciliation that may be out of date.
            withheld = "runs_log_unreadable"
        elif self.health.runs_path is not None and not self.health.runs_path.exists():
            # A kept report means its run was appended to the runs log; a log that is gone
            # since (deleted or rotated) cannot say whether a newer run superseded it either
            # (DEC-198). Without a kept report nothing changes: `not_kept`, as on a first run.
            withheld = "runs_log_missing"
        elif latest is not None and stored["run_id"] != latest["run_id"]:
            withheld = "superseded"
        elif stored["cases_hash"] != cases_hash:
            withheld = "case_changed"
        else:
            withheld = self._report_withheld(case, principal, stored["dialect"])
        report = None
        if withheld is None and stored is not None:
            diff = stored["diff"]
            report = {
                key: stored[key]
                for key in ("run_id", "at", "status", "rows", "totals", "tolerance", "causes")
            } | {
                "diff": diff[:MAX_RECONCILE_DIFF_ROWS],
                "diff_truncated": stored["diff_truncated"] or len(diff) > MAX_RECONCILE_DIFF_ROWS,
                "tolerated": stored["tolerated"],
            }
        return {
            "case": {"id": case.id, "title": case.title},
            "available": self.runs_path is not None,
            "runs_log_unreadable": unreadable,
            "latest": latest,
            "stale": stale,
            "max_age": max_age,
            "report": report,
            "report_withheld": withheld,
            "max_rows": MAX_RECONCILE_DIFF_ROWS,
            "can_run": self.is_admin(principal),
        }

    def _report_withheld(self, case: Any, principal: Principal, dialect: str) -> str | None:
        """Why this viewer may not see a stored report's rows, or None when they may."""
        from cosmos_semantic.reconcile import row_filter_conflicts

        if not self.is_admin(principal):
            for name in case.request.dimensions:
                try:
                    level = self.graph.dimension(self.graph.resolve_dimension(name)).sensitivity
                except CosmosError:
                    return "policy"
                if level:
                    return "personal_data"
        try:
            compiled = self.service.engine.compile(case.request, principal)
        except CosmosError:
            return "policy"
        if compiled.trace.row_filters or row_filter_conflicts(case, self.graph, dialect):
            return "row_filters"
        return None

    # -- Create my model (DEC-108): drafts, admins only, never written -------------

    def draft_catalog(
        self, principal: Principal, *, data_source: str | None = None, schema: str | None = None
    ) -> dict[str, Any]:
        """The tables a draft can be made from (``cosmos_semantic.drafts.catalog``)."""
        from cosmos_semantic import drafts

        self._require_admin(principal)
        return drafts.catalog(self.service, data_source=data_source, schema=schema)

    def draft_model(
        self,
        principal: Principal,
        *,
        tables: list[str],
        data_source: str | None = None,
        schema: str | None = None,
    ) -> dict[str, Any]:
        """A draft model to download and publish through review (``cosmos_semantic.drafts``)."""
        from cosmos_semantic import drafts

        self._require_admin(principal)
        return drafts.draft(
            self.service, principal, tables=tables, data_source=data_source, schema=schema
        )

    # -- View as (DEC-109): admins only, never more than the viewer sees ------------

    @cached_property
    def _view_as_service(self) -> SemanticService:
        from cosmos_semantic.view_as import viewer_service

        return viewer_service(self.service)

    @cached_property
    def _view_as_shadow_hash(self) -> str:
        from cosmos_semantic.view_as import shadow_model_hash

        return shadow_model_hash(self._view_as_service)

    def _seen_users(self) -> dict[str, dict[str, Any]]:
        """The latest claims of each subject in the audit log, which admins already see in
        the answers view; records produced under View as are not theirs and are skipped."""
        declared = self.graph.project.user_context
        latest: dict[str, dict[str, Any]] = {}
        for record in self._audit():
            principal = record.get("principal") or {}
            subject = principal.get("subject")
            if record.get("view_as") or not subject:
                continue
            context = principal.get("user_context") or {}
            latest[subject] = {
                "subject": subject,
                "channel": principal.get("channel"),
                "user_context": {k: v for k, v in context.items() if k in declared},
                "last_seen": record.get("at"),
            }
        return latest

    def view_as_options(self, principal: Principal) -> dict[str, Any]:
        """Whom an admin can view as: the users in the audit log, and the declared fields."""
        from cosmos_semantic.view_as import CHANNELS, MAX_USERS

        self._require_admin(principal)
        declared = self.graph.project.user_context
        seen = self._seen_users()
        users = sorted(seen.values(), key=lambda u: u["last_seen"] or "", reverse=True)
        fields = []
        for name, field in declared.items():
            values: dict[str, Any] = {}
            for user in seen.values():
                if user["user_context"].get(name) is not None:
                    value = user["user_context"][name]
                    values.setdefault(f"{type(value).__name__}:{value}", value)
            fields.append(
                {
                    "name": name,
                    "claim": field.claim,
                    "required": field.required,
                    "description": field.description,
                    "values_seen": sorted(values.values(), key=str)[:50],
                }
            )
        return {
            "fields": fields,
            "users": users[:MAX_USERS],
            "channels": list(CHANNELS),
            "viewer": {
                "subject": principal.subject,
                "user_context": {k: v for k, v in principal.user.items() if k in declared},
            },
        }

    def _view_as(
        self, principal: Principal, target: dict[str, Any]
    ) -> tuple[Principal, dict[str, Any]]:
        """The principal and the `view_as` marker of an answer under View as (admins only)."""
        from cosmos_semantic.view_as import claims, principal_as

        self._require_admin(principal)
        declared = self.graph.project.user_context
        subject, user = target.get("subject"), target.get("user")
        channel = target.get("channel") or "api"
        if (subject is None) == (user is None):
            raise QueryError("View as takes either `subject` or `user`, not both")
        if subject is not None:
            seen = self._seen_users().get(subject)
            if seen is None:
                raise NotFoundError(
                    f"`{subject}` has no answer in the audit log; View as picks a user admins "
                    "already see there, or claims you enter"
                )
            # Recorded claims pass the same checks as entered ones: scalars only.
            as_claims = claims(declared, seen["user_context"])
        else:
            as_claims = claims(declared, user)
        as_principal = principal_as(principal, as_claims, channel, declared)
        marker = {
            "viewer": principal.subject,
            "as": {"subject": subject, "user_context": as_claims, "channel": channel},
            "viewer_row_filters_applied": True,
        }
        return as_principal, marker

    def view_as_policies(self, principal: Principal, target: dict[str, Any]) -> dict[str, Any]:
        """What applies to that user: each row filter with their values and yours, and the
        personal data an agent is denied. Read from the model; no data source is queried."""
        _, marker = self._view_as(principal, target)
        as_claims = marker["as"]["user_context"]
        channel = marker["as"]["channel"]
        declared = self.graph.project.user_context
        own = {k: v for k, v in principal.user.items() if k in declared}
        row_filters = []
        for model, node in self.graph.models.items():
            for rf in node.spec.row_filters:
                fields = list(dict.fromkeys(USER_RE.findall(rf.filter)))
                theirs = {f: as_claims.get(f) for f in fields}
                yours = {f: own.get(f) for f in fields}
                if not fields:
                    state = "everyone"
                elif any(v is None for v in theirs.values()):
                    state = "denied"
                elif any(v is None for v in yours.values()):
                    state = "beyond_your_access"
                else:
                    state = "applies"
                row_filters.append(
                    {
                        "model": model,
                        "name": rf.name,
                        "filter": rf.filter,
                        "state": state,
                        "user_fields": theirs,
                        "your_fields": yours,
                        "same_as_yours": theirs == yours,
                    }
                )
        personal = [
            {
                "dimension": f"{model}.{dim.name}",
                "sensitivity": dim.sensitivity,
                "denied": channel == "mcp",
            }
            for model, node in self.graph.models.items()
            for dim in node.spec.dimensions
            if dim.sensitivity
        ]
        self.service._audit(
            {"request": {"view_as": "policies"}, "principal": principal, "view_as": marker},
            event="view_as",
        )
        return {
            **marker,
            "row_filters": row_filters,
            "personal_data": personal,
        }

    def view_as_query(
        self, principal: Principal, target: dict[str, Any], request: QueryRequest
    ) -> dict[str, Any]:
        """The answer that user would get, narrowed by your own row filters, with evidence
        that records it was produced under View as."""
        from cosmos_semantic.view_as import explain_denial

        as_principal, marker = self._view_as(principal, target)
        marker["shadow_model_hash"] = self._view_as_shadow_hash
        # The admin asking is the caller the query rate limit counts (DEC-158).
        self.service.admit_query(principal, request, view_as=marker)
        try:
            return self._view_as_service.query(request, as_principal, view_as=marker)
        except PolicyError as exc:
            raise explain_denial(exc) from None


def _step(step_id: str, state: str, code: str, **params: Any) -> dict[str, Any]:
    return {"id": step_id, "state": state, "code": code, "params": params}


def _step_identity(auth: AuthSettings | None, allow_anonymous: bool) -> dict[str, Any]:
    """The identity mode only: never keys, subjects, audiences or tokens."""
    issuer = auth.issuer if auth else None
    api_keys = bool(auth and auth.dev_keys)
    if issuer:
        return _step("identity", "done", "oidc", issuer=issuer, api_keys=api_keys)
    if api_keys:
        return _step("identity", "todo", "api_keys")
    if allow_anonymous:
        return _step("identity", "todo", "anonymous")
    return _step("identity", "todo", "not_configured")


def _subject(record: dict[str, Any]) -> str | None:
    return (record.get("principal") or {}).get("subject")


def _answer_row(record: dict[str, Any]) -> dict[str, Any]:
    request = record.get("request") or {}
    principal = record.get("principal") or {}
    return {
        "query_id": record.get("query_id"),
        "at": record.get("at"),
        "subject": principal.get("subject"),
        "channel": principal.get("channel"),
        "metrics": request.get("metrics", []),
        "dimensions": request.get("dimensions", []),
        "filters": [describe_filter(f) for f in request.get("filters", [])],
        "as_of": request.get("as_of"),
        "data_source": record.get("data_source"),
        "rules": record.get("rules", []),
        "outcome": record.get("outcome"),
        "error": record.get("error"),
        "duration_ms": record.get("duration_ms"),
        "row_count": record.get("row_count"),
        # DEC-109: produced under View as (who viewed, as what), never an ordinary answer.
        "view_as": record.get("view_as"),
    }


def _run_summary(run: dict[str, Any]) -> dict[str, Any]:
    outcomes = Counter(r["outcome"] for r in run["reconciliations"])
    fresh = Counter(f.get("status") for f in run.get("freshness") or [])
    return {
        "run_id": run["run_id"],
        "at": run["at"],
        "ok": run_ok(run),
        "partial": bool(run.get("partial")),
        "data_source": run.get("data_source"),
        "rule_tests": {k: run["rule_tests"][k] for k in ("total", "passed", "failed")},
        "reconciliations": {k: outcomes.get(k, 0) for k in ("pass", "fail", "error", "skipped")},
        # DEC-90: models checked for freshness, by status; `mode` says whether stale fails.
        "freshness": {k: fresh.get(k, 0) for k in ("ok", "stale", "error", "skipped")}
        | {"mode": run.get("freshness_mode")},
        "duration_ms": run.get("duration_ms"),
    }


def _percentile(values: list[float], pct: int) -> float | None:
    if not values:
        return None
    index = min(len(values) - 1, round(pct / 100 * (len(values) - 1)))
    return values[index]
