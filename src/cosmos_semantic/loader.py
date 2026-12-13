"""Loading a semantic model from YAML files."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from cosmos_semantic.errors import ModelError
from cosmos_semantic.spec import Project

_LIST_KEYS = (
    "semantic_models",
    "metrics",
    "glossary",
    "business_rules",
    "teams",
    "systems",
    "processes",
    "verified_questions",
    "alerts",
)


# The key that names an item of each top-level list (``glossary`` items are concepts,
# verified questions have an ``id``).
_NAME_KEYS = {"glossary": "concept", "verified_questions": "id"}


class ModelFileError(ModelError):
    """A model file cannot be read as a project; ``file`` is the file at fault."""

    def __init__(self, message: str, file: Path) -> None:
        super().__init__(message)
        self.file = file


def load_file(path: Path) -> Project:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ModelFileError(f"{path}: the file must contain a YAML mapping", path)
    try:
        return Project.model_validate(data)
    except ValidationError as exc:
        raise ModelFileError(f"{path}: {exc}", path) from exc


def model_files(path: str | Path) -> list[Path]:
    """The files ``load_project`` reads for ``path``: the file itself, or every ``*.yml`` and
    ``*.yaml`` file under the folder, sorted."""
    root = Path(path)
    if root.is_file():
        return [root]
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*") if p.suffix in (".yml", ".yaml"))


def _named(node: yaml.Node, key: str) -> yaml.ScalarNode | None:
    if isinstance(node, yaml.MappingNode):
        for k, v in node.value:
            if isinstance(k, yaml.ScalarNode) and k.value == key and isinstance(v, yaml.ScalarNode):
                return v
    return None


def _locate_items(
    seq: yaml.Node, prefix: str, name_key: str, file: Path, found: dict[str, tuple[Path, int]]
) -> None:
    if not isinstance(seq, yaml.SequenceNode):
        return
    for item in seq.value:
        name = _named(item, name_key)
        if name is None:
            continue
        location = f"{prefix}.{name.value}"
        found.setdefault(location, (file, item.start_mark.line + 1))
        # Nested named lists, such as a model's dimensions or row filters.
        for k, v in item.value:
            if isinstance(k, yaml.ScalarNode) and isinstance(v, yaml.SequenceNode):
                _locate_items(v, f"{location}.{k.value}", "name", file, found)


def locate_members(path: str | Path) -> dict[str, tuple[Path, int]]:
    """Where each member is declared: ``semantic_models.orders`` (and nested items such as
    ``semantic_models.orders.row_filters.region``) to its file and 1-based line. The first
    declaration wins; a file that is not valid YAML is skipped. Only for reporting: loading
    a project does not need it."""
    found: dict[str, tuple[Path, int]] = {}
    for file in model_files(path):
        try:
            with file.open(encoding="utf-8") as fh:
                root = yaml.compose(fh, Loader=yaml.SafeLoader)
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        if not isinstance(root, yaml.MappingNode):
            continue
        for key, value in root.value:
            if isinstance(key, yaml.ScalarNode) and key.value in _LIST_KEYS:
                _locate_items(value, key.value, _NAME_KEYS.get(key.value, "name"), file, found)
    return found


def member_source(location: str, members: dict[str, tuple[Path, int]]) -> tuple[Path, int] | None:
    """The file and line of the member an issue location names, such as
    ``business_rules.active@2024-01-01`` or ``semantic_models.orders.row_filters.region``: the
    longest declared prefix of the location. None when no file declares it."""
    location = location.split("@", 1)[0]
    parts = location.split(".")
    for end in range(len(parts), 1, -1):
        hit = members.get(".".join(parts[:end]))
        if hit is not None:
            return hit
    return None


def merge(projects: list[Project]) -> Project:
    """Merges several files into one project; duplicate names are checked by the compiler."""
    merged: dict = {"version": 1, "user_context": {}, "custom_extensions": {}, "timezone": None}
    merged["health"] = None
    for key in _LIST_KEYS:
        merged[key] = []
    for project in projects:
        for key in _LIST_KEYS:
            merged[key].extend(getattr(project, key))
        for name, field in project.user_context.items():
            if name in merged["user_context"] and merged["user_context"][name] != field:
                raise ModelError(f"user_context.{name} is declared in conflicting ways")
            merged["user_context"][name] = field
        merged["custom_extensions"].update(project.custom_extensions)
        if project.timezone:
            if merged["timezone"] and merged["timezone"] != project.timezone:
                raise ModelError("model files declare different `timezone` values")
            merged["timezone"] = project.timezone
        if project.health is not None:
            if merged["health"] is not None and merged["health"] != project.health:
                raise ModelError("model files declare different `health` settings")
            merged["health"] = project.health
    return Project.model_construct(**merged)


def load_project(path: str | Path) -> Project:
    """Loads one file, or every ``*.yml``/``*.yaml`` file under a directory, recursively."""
    root = Path(path)
    if root.is_file():
        return load_file(root)
    if not root.is_dir():
        raise ModelError(f"{root}: path not found")
    files = sorted(p for p in root.rglob("*") if p.suffix in (".yml", ".yaml"))
    if not files:
        raise ModelError(f"{root}: no .yml files found")
    return merge([load_file(f) for f in files])
