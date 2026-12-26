"""Trust badges per metric and measure for the console catalog (DEC-105).

Five badges, each computed from what the server already has, without querying a data source:

- ``verified``: a reconciliation case with hand-written SQL covers the member. The cases are
  the ones the operator declared (``COSMOS_CHECK_CASES``) when that file is set and readable;
  otherwise those recorded in the check runs log (``COSMOS_RUNS_LOG``), for example by
  ``cosmos check --cases``.
- ``reconciled``: the latest result of every case that covers the member matched (see
  ``cosmos_semantic.health``). A covering case skipped in its latest run or declared but never
  run, a match older than ``health.max_age``, or one recorded under another version of the
  model than the one the server runs, needs attention.
- ``fresh``: the models the member reads that declare ``freshness`` (DEC-64), as the latest
  ``cosmos check`` with a data source measured them (DEC-116, ``health.latest_freshness``);
  the catalog itself runs no query. Per model, on today's date in the project's time zone:
  a record is *old* when its ``as_of`` is more than the model's ``max_age`` days ago, and
  then says nothing (unknown). Otherwise its ``data_through`` within ``max_age`` of today is
  a yes (the check saw data through that day), stale at the check is a no, a
  failed check needs attention, and data that was fresh at the check but has aged past
  ``max_age`` since is unknown. No measured record is unknown (``freshness_needs_user`` when
  the check skipped the model because its row filters need a user attribute). The badge is the worst of the declared
  models (no, then needs attention, then unknown, then yes); models without ``freshness``
  are listed and do not count. When the runs log cannot be read, or a line of it is not
  valid JSON or not a check record of the right shape, the badge is unknown with the reason
  ``runs_log_unreadable`` (DEC-175), as are ``reconciled`` and, without a cases file,
  ``verified``; the file's path and contents are never shown.
- ``owned``: the member has an owner (a measure inherits its model's owner).
- ``changed``: a business rule the member reads has a version that took effect within
  ``RECENT_DAYS`` days, or takes effect later. Changes to a member's own YAML are not tracked
  by the server, so without such a rule version the badge is unknown, never "unchanged".

Every badge has a ``status`` (``yes``, ``no``, ``warn`` or ``unknown``) and ``reasons``,
codes with parameters as in health, so the console shows them in English or Portuguese.
Missing data (no cases declared, never reconciled, no freshness declared) is ``unknown``,
never ``yes``.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import TYPE_CHECKING, Any

from cosmos_semantic.health import _parse_at, latest_freshness
from cosmos_semantic.spec import parse_max_age

if TYPE_CHECKING:
    from cosmos_semantic.compiler import SemanticGraph
    from cosmos_semantic.impact import DependencyGraph
    from cosmos_semantic.spec import Freshness

BADGES = ("verified", "reconciled", "fresh", "owned", "changed")
# How far back a rule version counts as a recent change.
RECENT_DAYS = 30
# The order in which a declared model's freshness decides the badge: the worst one wins.
_FRESH_RANK = {"no": 3, "warn": 2, "unknown": 1, "yes": 0}


def _badge(name: str, status: str, *reasons: dict[str, Any]) -> dict[str, Any]:
    return {"badge": name, "status": status, "reasons": list(reasons)}


class TrustBadges:
    """The badges of every metric and measure of ``graph``.

    ``declared_cases``: the cases the operator declared, as ``(id, metrics)`` pairs, or None
    when no cases file is set; ``cases_unreadable`` when it is set but cannot be read.
    ``runs``: the check runs log, oldest first; ``runs_unreadable`` when the log is set but
    cannot be read or has a malformed line (DEC-175), and ``runs`` is then empty. ``latest_cases``: the latest result of each
    case, each with the ``at`` and ``model_hash`` of its run (``health._latest_cases``).
    """

    def __init__(
        self,
        graph: SemanticGraph,
        deps: DependencyGraph,
        *,
        model_hash: str,
        declared_cases: list[tuple[str, list[str]]] | None,
        cases_unreadable: bool = False,
        runs: list[dict[str, Any]],
        runs_unreadable: bool = False,
        latest_cases: list[dict[str, Any]],
        today: dt.date | None = None,
        now: dt.datetime | None = None,
    ) -> None:
        from cosmos_semantic.knowledge import owned_items

        self.graph = graph
        self.model_hash = model_hash
        self.today = today or dt.date.today()
        self.now = now or dt.datetime.now(dt.UTC)
        # Freshness is judged in the business time zone, as an answer's `as_of` (DEC-64).
        self.local_today = today if today is not None else local_today(graph)
        self.freshness = latest_freshness(runs)
        self.cases_unreadable = cases_unreadable
        self.runs_unreadable = runs_unreadable
        self.owners = dict(owned_items(graph))
        self.teams = {t.name for t in graph.project.teams}
        uses: dict[str, set[str]] = defaultdict(set)
        for used, users in deps.dependents.items():
            for user in users:
                uses[user].add(used)
        self._uses = uses
        # Case ids per member name: the declared cases when the file is set and readable,
        # otherwise those recorded in any run.
        self.known_cases: set[str] = set()
        self.covering: dict[str, set[str]] = defaultdict(set)
        self.cases_declared = declared_cases is not None
        if declared_cases is not None:
            for case_id, metrics in declared_cases:
                self._cover(case_id, metrics)
        else:
            for run in runs:
                for case in run.get("reconciliations") or []:
                    self._cover(case["id"], case.get("metrics") or [])
        self.latest: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for case in latest_cases:
            for metric in case.get("metrics") or []:
                self.latest[metric].append(case)

    def _cover(self, case_id: str, metrics: list[str]) -> None:
        self.known_cases.add(case_id)
        for metric in metrics:
            self.covering[metric].add(case_id)

    def _upstream(self, member: str) -> set[str]:
        seen: set[str] = set()
        stack = [member]
        while stack:
            for used in self._uses.get(stack.pop(), ()):
                if used not in seen:
                    seen.add(used)
                    stack.append(used)
        return seen

    # -- the badges ----------------------------------------------------------------

    def badges(self, member: str) -> list[dict[str, Any]]:
        """The five badges of ``metric:x`` or ``measure:x``, in ``BADGES`` order."""
        name = member.partition(":")[2]
        reads = self._upstream(member)
        return [
            self.verified(name),
            self.reconciled(name),
            self.fresh(reads),
            self.owned(member),
            self.changed(reads),
        ]

    def all(self) -> dict[str, list[dict[str, Any]]]:
        members = [f"metric:{n}" for n in self.graph.metrics]
        members += [f"measure:{n}" for n in self.graph.measure_owner]
        return {m: self.badges(m) for m in members}

    def verified(self, name: str) -> dict[str, Any]:
        cases = sorted(self.covering.get(name, ()))
        if cases:
            return _badge("verified", "yes", {"code": "covered_by_cases", "cases": cases})
        extra = [{"code": "cases_unreadable"}] if self.cases_unreadable else []
        if self.known_cases:
            return _badge(
                "verified",
                "no",
                {"code": "no_case_covers", "cases": len(self.known_cases)},
                *extra,
            )
        if self.cases_unreadable:
            return _badge("verified", "unknown", *extra)
        if self.runs_unreadable and not self.cases_declared:
            # Without a cases file the known cases come from the runs log.
            return _badge("verified", "unknown", {"code": "runs_log_unreadable"})
        return _badge("verified", "unknown", {"code": "no_cases_declared"})

    def reconciled(self, name: str) -> dict[str, Any]:
        if self.runs_unreadable:
            return _badge("reconciled", "unknown", {"code": "runs_log_unreadable"})
        cases = self.latest.get(name, [])
        # Declared cases that cover the member but have no latest result.
        ran = {c["id"] for c in cases}
        not_run = sorted(self.covering.get(name, set()) - ran) if self.cases_declared else []
        gaps: list[dict[str, Any]] = [
            {"code": "case_skipped", "case": c["id"], "title": c.get("title"), "at": c.get("at")}
            for c in cases
            if c.get("outcome") not in ("pass", "fail", "error")
        ] + [{"code": "case_not_run", "case": case_id} for case_id in not_run]
        if not cases and not gaps:
            return _badge("reconciled", "unknown", {"code": "never_reconciled"})
        bad = [c for c in cases if c.get("outcome") in ("fail", "error")]
        if bad:
            return _badge(
                "reconciled",
                "no",
                *(
                    {
                        "code": "reconciliation_failed",
                        "case": c["id"],
                        "title": c.get("title"),
                        "outcome": c["outcome"],
                        "at": c.get("at"),
                    }
                    for c in bad
                ),
                *gaps,
            )
        passed = [c for c in cases if c.get("outcome") == "pass"]
        if not passed:
            # Every covering case was skipped (no data source) or never ran: nothing compared.
            return _badge("reconciled", "unknown", *gaps)
        ats = [c["at"] for c in passed if c.get("at")]
        newest = max(ats, key=lambda a: _parse_at(a) or self.now) if ats else None
        reasons: list[dict[str, Any]] = [{"code": "reconciled", "count": len(passed), "at": newest}]
        # "yes" only when the latest result of every covering case matched.
        status = "warn" if gaps else "yes"
        reasons += gaps
        settings = self.graph.project.health
        max_age = parse_max_age(settings.max_age) if settings and settings.max_age else None
        if max_age is not None:
            # A case without a readable time counts as stale, as in health.
            whens = [_parse_at(c.get("at")) for c in passed]
            if any(w is None for w in whens) or self.now - min(whens) > max_age:
                status = "warn"
                reasons.append({"code": "reconciliation_stale", "max_age": settings.max_age})
        older = sorted(
            {c["id"] for c in passed if c.get("model_hash") and c["model_hash"] != self.model_hash}
        )
        if older:
            status = "warn"
            reasons.append({"code": "model_changed_since", "cases": older})
        return _badge("reconciled", status, *reasons)

    def fresh(self, reads: set[str]) -> dict[str, Any]:
        models = sorted(n.partition(":")[2] for n in reads if n.startswith("model:"))
        judged: list[tuple[str, dict[str, Any]]] = []
        undeclared = []
        for model in models:
            node = self.graph.models.get(model)
            dim = node.spec.freshness_dimension() if node else None
            if dim is not None and dim.freshness is not None:
                judged.append(self._fresh_model(model, dim.freshness))
            else:
                undeclared.append(model)
        if not judged:
            return _badge("fresh", "unknown", {"code": "freshness_not_declared", "models": models})
        if self.runs_unreadable:
            # A malformed line (DEC-175): no record can be trusted to be the latest.
            reason: dict[str, Any] = {"code": "runs_log_unreadable"}
            if undeclared:
                reason["undeclared"] = undeclared
            return _badge("fresh", "unknown", reason)
        status = max((s for s, _ in judged), key=_FRESH_RANK.__getitem__)
        reasons = [r for _, r in judged]
        if undeclared:
            reasons[0] = reasons[0] | {"undeclared": undeclared}
        return _badge("fresh", status, *reasons)

    def _fresh_model(self, model: str, freshness: Freshness) -> tuple[str, dict[str, Any]]:
        """One declared model's freshness from its latest check record (DEC-116)."""
        return judge_freshness(
            model, freshness, self.freshness.get(model), self.local_today, self.model_hash
        )

    def owned(self, member: str) -> dict[str, Any]:
        kind, _, name = member.partition(":")
        owner = self.owners.get(member)
        inherited = None
        if owner is None and kind == "measure" and name in self.graph.measure_owner:
            inherited = self.graph.measure_owner[name]
            owner = self.owners.get(f"model:{inherited}")
        if owner is None:
            return _badge("owned", "no", {"code": "no_owner"})
        reason: dict[str, Any] = {"code": "owner", "owner": owner}
        if inherited:
            reason["model"] = inherited
        if self.teams and owner not in self.teams:
            return _badge("owned", "warn", reason, {"code": "owner_not_a_team", "owner": owner})
        return _badge("owned", "yes", reason)

    def changed(self, reads: set[str]) -> dict[str, Any]:
        since = self.today - dt.timedelta(days=RECENT_DAYS)
        rules = sorted(n.partition(":")[2] for n in reads if n.startswith("rule:"))
        reasons = []
        for name in rules:
            rule = self.graph.rules.get(name)
            if rule is None:
                continue
            dates = [v.effective_from for v in rule.history]
            if rule.effective_from is not None:
                dates.append(rule.effective_from)
            for day in sorted(set(dates)):
                if since < day <= self.today:
                    reasons.append(
                        {"code": "rule_version", "rule": name, "effective_from": day.isoformat()}
                    )
                elif day > self.today:
                    reasons.append(
                        {
                            "code": "rule_version_upcoming",
                            "rule": name,
                            "effective_from": day.isoformat(),
                        }
                    )
        if reasons:
            return _badge("changed", "yes", *reasons)
        return _badge(
            "changed",
            "unknown",
            {"code": "no_recent_rule_version", "rules": len(rules), "days": RECENT_DAYS},
        )


def local_today(graph: SemanticGraph) -> dt.date:
    """Today in the project's business time zone, as an answer's ``as_of`` (DEC-64)."""
    from zoneinfo import ZoneInfo

    return dt.datetime.now(ZoneInfo(graph.project.timezone or "UTC")).date()


def judge_freshness(
    model: str,
    freshness: Freshness,
    record: dict[str, Any] | None,
    today: dt.date,
    model_hash: str,
) -> tuple[str, dict[str, Any]]:
    """One declared model's freshness from its latest check record (DEC-116): the ``fresh``
    badge's status and reason for the model, on ``today`` in the project's time zone. The
    badge and the ``data_freshness`` tool (DEC-129) both read it."""
    max_age = freshness.max_age
    days = freshness.max_age_days()
    if record is None or record.get("status") in (None, "skipped"):
        # Never measured; `latest_freshness` then gives the newest skipped entry, which
        # says why (DEC-90), or none.
        needs_user = record is not None and record.get("reason") == "row_filters_need_user"
        code = "freshness_needs_user" if needs_user else "freshness_not_checked"
        return "unknown", {"code": code, "model": model, "max_age": max_age}
    try:
        checked = dt.date.fromisoformat(str(record.get("as_of")))
    except ValueError:
        return "unknown", {"code": "freshness_not_checked", "model": model, "max_age": max_age}
    base = {"model": model, "max_age": max_age, "checked_on": checked.isoformat()}
    if (today - checked).days > days:
        return "unknown", {"code": "freshness_record_old", **base}
    if record.get("status") == "error":
        return "warn", {"code": "freshness_check_failed", **base}
    try:
        through = dt.date.fromisoformat(str(record.get("data_through")))
    except ValueError:
        return "warn", {"code": "freshness_check_failed", **base}
    age = (today - through).days
    base |= {"data_through": through.isoformat(), "age_days": age}
    if age < 0:
        # A day after today: the record cannot be read as a freshness.
        return "warn", {"code": "freshness_check_failed", **base}
    if age <= days:
        status, reason = "yes", {"code": "fresh_through", **base}
    elif record.get("status") == "stale":
        return "no", {"code": "stale_at_check", **base}
    else:
        return "unknown", {"code": "freshness_aged_since_check", **base}
    if record.get("model_hash") and record["model_hash"] != model_hash:
        # Checked under another version of the model: its row filters may differ.
        return "warn", reason | {"code": "fresh_through_model_changed"}
    return status, reason
