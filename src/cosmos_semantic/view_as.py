"""View as (DEC-109): an admin sees answers as another user would, never more than either.

The console's admins (``COSMOS_CONSOLE_ADMINS``) pick a user they already see in the audit
log, or enter claims for the declared ``user_context`` fields, and a channel (a person through
the API, or an AI agent through MCP). An answer under View as then runs with:

- the other user's claims, so their row filters apply with their values, and with their
  channel, so the personal-data rules for agents apply when the channel is MCP;
- the viewer's own claims as well, under shadow names (``viewer__<field>``), and a copy of
  every row filter that reads a ``$user`` field rewritten to read the shadow fields. Both
  copies apply, so the rows read are those both the other user and the viewer may see. View
  as can only narrow the viewer's own access: a filter the viewer has no claim for denies the
  request, as it would for the viewer's own queries.

The shadow model is compiled once per process from the served model and answers through its
own ``SemanticService`` that shares the served one's connections, lock, audit log and signer.
Its evidence and audit records carry ``view_as`` (who viewed, as what), and the audit record
cannot be replayed as a plain query.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any

from cosmos_semantic.compiler import SemanticGraph, compile_project
from cosmos_semantic.errors import ModelError, PolicyError, QueryError
from cosmos_semantic.evidence import EvidenceBuilder, model_hash
from cosmos_semantic.expressions import USER_RE
from cosmos_semantic.planner import Principal
from cosmos_semantic.spec import RowFilter

if TYPE_CHECKING:
    from cosmos_semantic.service import SemanticService

# The viewer's own claims and row filters in the shadow model.
PREFIX = "viewer__"
SUFFIX = "__viewer"
CHANNELS = ("api", "mcp")
MAX_VALUE_LENGTH = 256
MAX_USERS = 200
_SHADOW_FIELD = re.compile(rf"`{PREFIX}([a-z0-9_]+)`")


def viewer_graph(graph: SemanticGraph) -> SemanticGraph:
    """The served model with every ``$user`` row filter doubled to read the viewer's claims."""
    project = graph.project
    clash = [name for name in project.user_context if name.startswith(PREFIX)]
    if clash:
        raise ModelError(f"View as is unavailable: user_context declares `{clash[0]}`")
    models = []
    for model in project.semantic_models:
        names = {rf.name for rf in model.row_filters}
        extra = []
        for rf in model.row_filters:
            if not USER_RE.search(rf.filter):
                continue
            name = f"{rf.name}{SUFFIX}"
            if name in names:
                raise ModelError(f"View as is unavailable: row filter `{name}` already exists")
            text = USER_RE.sub(lambda m: f"$user.{PREFIX}{m.group(1)}", rf.filter)
            # Not validated again: the name may pass the 64-character limit of a declared one.
            extra.append(RowFilter.model_construct(name=name, filter=text))
        models.append(
            model.model_copy(update={"row_filters": [*model.row_filters, *extra]})
            if extra
            else model
        )
    context = dict(project.user_context)
    for name, field in project.user_context.items():
        context[f"{PREFIX}{name}"] = field.model_copy(
            update={"description": f"The viewer's own `{name}` (View as, DEC-109)"}
        )
    shadow = project.model_copy(update={"semantic_models": models, "user_context": context})
    return compile_project(shadow)


def viewer_service(service: SemanticService) -> SemanticService:
    """A service over the shadow model that shares the served one's connections and lock."""
    from cosmos_semantic.engine import Engine
    from cosmos_semantic.service import SemanticService

    engine = Engine(viewer_graph(service.engine.graph), service.engine.connections)
    engine._connectors = service.engine._connectors
    shadow = SemanticService(
        engine,
        audit_path=service.audit_path,
        admins=set(),
        cases_path=service.cases_path,
        runs_path=service.health.runs_path,
    )
    shadow._lock = service._lock
    # View as answers count against the viewer's own query rate limit, taken by the console
    # before it asks the shadow (DEC-158), never against the user viewed as.
    shadow.query_limiter = None
    shadow.signer = service.signer
    # The answers name the served model, not its shadow copy; `view_as.shadow_model_hash`
    # names the copy.
    shadow.evidence = EvidenceBuilder(engine.graph, served_model_hash=service.evidence.model_hash)
    return shadow


def shadow_model_hash(service: SemanticService) -> str:
    """The hash of the shadow copy a View as service answers from."""
    return model_hash(service.engine.graph)


def claims(declared: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    """Claims entered by an admin: declared fields only, scalar values only."""
    unknown = sorted(set(user) - set(declared))
    if unknown:
        raise QueryError(
            "View as takes only the fields declared in user_context; not declared: "
            + ", ".join(f"`{name}`" for name in unknown)
        )
    out: dict[str, Any] = {}
    for name, value in user.items():
        ok = isinstance(value, str | int | float | bool) and not (
            (isinstance(value, str) and len(value) > MAX_VALUE_LENGTH)
            or (isinstance(value, float) and not math.isfinite(value))
        )
        if not ok:
            raise QueryError(f"`{name}` must be text, a number or a boolean")
        out[name] = value
    return out


def principal_as(
    viewer: Principal, as_claims: dict[str, Any], channel: str, declared: dict[str, Any]
) -> Principal:
    """The principal of an answer under View as: the other user's claims and channel, the
    viewer's own claims under shadow names, and the viewer's subject (the audit names who
    asked). Never ``local_anonymous``."""
    if channel not in CHANNELS:
        raise QueryError(f"`channel` must be one of {', '.join(CHANNELS)}")
    own = {f"{PREFIX}{k}": v for k, v in viewer.user.items() if k in declared}
    return Principal(user={**as_claims, **own}, channel=channel, subject=viewer.subject)


def explain_denial(exc: PolicyError) -> PolicyError:
    """A denial that names a shadow field speaks of the viewer's own claim instead."""
    text = str(exc)
    if PREFIX not in text:
        return exc
    return PolicyError(
        "View as never shows more than you may see yourself: "
        + _SHADOW_FIELD.sub(r"your own `\1`", text)
    )
