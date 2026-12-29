"""DEC-189: a test that compares a fixed timestamp with the wall clock uses `frozen_today`.

On 2026-12-26 `test` went red on every pull request: a test wrote a check run at the fixed
timestamp `2026-12-24T09:00:00+00:00` and also read "today" from the real clock, so the two
disagreed two days later (#302). `frozen_today` (tests/conftest.py) stops the clock for the
code that judges recorded timestamps; this module checks that the fixture works and that no
test mixes the two without it.

The guard is a static check over the test modules, one test function at a time. A test is
flagged when both hold:

* it reads the wall clock: it calls `date.today()`, `datetime.now()`, `datetime.today()`,
  `datetime.utcnow()`, `time.time()` or `local_today(...)`;
* it uses a fixed timestamp: a string literal with a date and a time of day
  (`"2026-12-24T09:00:00+00:00"`, `"2026-03-01 00:00:00"`) or `datetime(...)` built from
  integer literals.

Both are looked for in the test's own body and in the module-level names it reaches: helpers,
constants and fixtures defined in the module (a fixture counts through the test's parameter of
the same name), names imported from another test module, and the names those reach in turn.
Fixtures from `conftest.py` are not followed: the session's demo data is built around the real
today on purpose. A test is fine when it requests `frozen_today`, directly, with
`@pytest.mark.usefixtures("frozen_today")` on it or its class, or through the module's
`pytestmark`.

Out of reach of a static check: a test with a fixed timestamp that only production code
compares with the clock. Prefer timestamps relative to `frozen_today` or to the clock there.
Plain dates such as a rule's `effective_from` are not timestamps and are not flagged."""

from __future__ import annotations

import ast
import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from tests.conftest import CLOCK_MODULES, FROZEN_NOW, FROZEN_TODAY

TESTS = Path(__file__).resolve().parent
FIXTURE = "frozen_today"

# A date with a time of day: the shape of a recorded timestamp.
TIMESTAMP = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
CLOCK_METHODS = {"today", "now", "utcnow"}


def _dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def _reads_clock(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    name = _dotted(node.func)
    parts = name.split(".")
    if parts[-1] == "local_today":
        return True
    if name == "time.time":
        return True
    return len(parts) >= 2 and parts[-1] in CLOCK_METHODS and parts[-2] in {"date", "datetime"}


def _is_fixed_timestamp(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(TIMESTAMP.search(node.value))
    if isinstance(node, ast.Call) and _dotted(node.func).split(".")[-1] == "datetime":
        args = node.args
        return len(args) >= 3 and all(
            isinstance(a, ast.Constant) and type(a.value) is int for a in args
        )
    return False


@dataclass
class _Facts:
    clock: bool = False
    fixed: bool = False
    refs: set[str] = field(default_factory=set)


def _facts(node: ast.AST, *, params: bool = False) -> _Facts:
    facts = _Facts()
    for sub in ast.walk(node):
        facts.clock |= _reads_clock(sub)
        facts.fixed |= _is_fixed_timestamp(sub)
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
            facts.refs.add(sub.id)
    if params and isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        facts.refs |= {a.arg for a in node.args.args + node.args.kwonlyargs}
    return facts


def _uses_fixture(decorators: list[ast.expr]) -> bool:
    return any(
        isinstance(d, ast.Call)
        and _dotted(d.func).endswith("usefixtures")
        and any(isinstance(a, ast.Constant) and a.value == FIXTURE for a in d.args)
        for d in decorators
    )


class _Module:
    def __init__(self, path: Path):
        self.path = path
        self.tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        self.names: dict[str, _Facts] = {}
        self.imports: dict[str, tuple[str, str]] = {}  # local name -> (test module, name)
        self.frozen_module = False
        for node in self.tree.body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                self.names[node.name] = _facts(node, params=True)
            elif isinstance(node, ast.Assign | ast.AnnAssign):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        self.names[target.id] = _facts(node)
                        if target.id == "pytestmark" and node.value is not None:
                            self.frozen_module |= _mentions_fixture(node.value)
            elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("tests."):
                module = node.module.removeprefix("tests.")
                if module == "conftest":  # session fixtures use the real today on purpose
                    continue
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = (module, alias.name)


def _mentions_fixture(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Constant) and n.value == FIXTURE for n in ast.walk(node))


class _Index:
    """Clock reads and fixed timestamps reachable from each module-level name."""

    def __init__(self, root: Path):
        self.root = root
        self.modules: dict[str, _Module] = {}
        self.memo: dict[tuple[str, str], tuple[bool, bool]] = {}

    def module(self, name: str) -> _Module | None:
        if name not in self.modules:
            path = self.root / f"{name.replace('.', '/')}.py"
            self.modules[name] = _Module(path) if path.is_file() else None
        return self.modules[name]

    def reach(self, module: str, facts: _Facts, seen: set[tuple[str, str]]) -> tuple[bool, bool]:
        clock, fixed = facts.clock, facts.fixed
        mod = self.module(module)
        for ref in facts.refs:
            if clock and fixed:
                break
            if mod is None:
                continue
            if ref in mod.names:
                key = (module, ref)
            elif ref in mod.imports:
                key = mod.imports[ref]
            else:
                continue
            c, f = self.name(key, seen)
            clock, fixed = clock or c, fixed or f
        return clock, fixed

    def name(self, key: tuple[str, str], seen: set[tuple[str, str]]) -> tuple[bool, bool]:
        if key in self.memo:
            return self.memo[key]
        if key in seen:
            return False, False
        mod = self.module(key[0])
        if mod is None or key[1] not in mod.names:
            return False, False
        result = self.reach(key[0], mod.names[key[1]], seen | {key})
        self.memo[key] = result
        return result


def offenders(root: Path = TESTS) -> list[str]:
    """`file::test` for each test that compares a fixed timestamp with the clock unfrozen."""
    index = _Index(root)
    found = []
    for path in sorted(root.rglob("test_*.py")):
        name = path.relative_to(root).with_suffix("").as_posix().replace("/", ".")
        module = index.module(name)
        if module is None or module.frozen_module:
            continue
        tests: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, bool]] = []
        for node in module.tree.body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                tests.append((node, False))
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                frozen = _uses_fixture(node.decorator_list)
                for item in node.body:
                    if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                        tests.append((item, frozen))
        for func, frozen in tests:
            if not func.name.startswith("test"):
                continue
            arguments = {a.arg for a in func.args.args + func.args.kwonlyargs}
            if frozen or FIXTURE in arguments or _uses_fixture(func.decorator_list):
                continue
            clock, fixed = index.reach(name, _facts(func, params=True), {(name, func.name)})
            if clock and fixed:
                found.append(f"{path.relative_to(root).as_posix()}::{func.name}")
    return found


def test_no_test_compares_a_fixed_timestamp_with_the_wall_clock():
    found = offenders()
    assert not found, (
        "These tests use a fixed timestamp and read the wall clock: they will fail on some "
        "later day. Request the `frozen_today` fixture (tests/conftest.py), e.g. with "
        '`pytestmark = pytest.mark.usefixtures("frozen_today")`:\n  ' + "\n  ".join(found)
    )


# -- The guard itself -----------------------------------------------------------------


def _write(root: Path, name: str, source: str) -> None:
    (root / name).write_text(source, encoding="utf-8")


@pytest.mark.parametrize(
    "source",
    [
        # The 2026-12-26 shape: a helper's fixed default and the clock in the test.
        "from cosmos_semantic.trust import local_today\n"
        'def _runs(at="2026-12-24T09:00:00+00:00"):\n    return at\n'
        "def test_x(graph):\n    assert _runs() and local_today(graph)\n",
        # A constant and `date.today()`.
        'import datetime as dt\nAT = "2026-12-24 09:00"\n'
        "def test_x():\n    assert (AT, dt.date.today())\n",
        # `datetime(...)` from literals and a helper that reads the clock.
        "import datetime as dt\ndef _now():\n    return dt.datetime.now(dt.UTC)\n"
        "def test_x():\n    assert dt.datetime(2026, 12, 24, 9) < _now()\n",
        # Through a module fixture.
        "import datetime as dt, pytest\n"
        '@pytest.fixture\ndef run():\n    return {"at": "2026-12-24T09:00:00Z"}\n'
        "def test_x(run):\n    assert run and dt.datetime.now()\n",
    ],
)
def test_the_guard_flags_a_fixed_timestamp_against_the_clock(tmp_path, source):
    _write(tmp_path, "test_sample.py", source)
    assert offenders(tmp_path) == ["test_sample.py::test_x"]


def test_the_guard_follows_imports_from_other_test_modules(tmp_path):
    _write(tmp_path, "test_a.py", 'AT = "2026-12-24T09:00:00+00:00"\ndef _runs():\n    return AT\n')
    _write(
        tmp_path,
        "test_b.py",
        "import datetime as dt\nfrom tests.test_a import _runs\n"
        "def test_x():\n    assert _runs() and dt.date.today()\n",
    )
    assert offenders(tmp_path) == ["test_b.py::test_x"]


@pytest.mark.parametrize(
    "source",
    [
        # Frozen, three ways.
        'import datetime as dt, pytest\npytestmark = pytest.mark.usefixtures("frozen_today")\n'
        'def test_x():\n    assert ("2026-12-24T09:00", dt.date.today())\n',
        "import datetime as dt\n"
        'def test_x(frozen_today):\n    assert ("2026-12-24T09:00", dt.date.today())\n',
        "import datetime as dt, pytest\n"
        '@pytest.mark.usefixtures("frozen_today")\nclass TestX:\n'
        '    def test_x(self):\n        assert ("2026-12-24T09:00", dt.date.today())\n',
        # Relative to the clock, or fixed without the clock: nothing to freeze.
        "import datetime as dt\n"
        "def test_x():\n    assert dt.datetime.now(dt.UTC) - dt.timedelta(days=30)\n",
        'def test_x():\n    assert "2026-11-15T12:00:00+00:00"\n',
        # A plain date is not a timestamp.
        'import datetime as dt\ndef test_x():\n    assert ("2026-07-01", dt.date.today())\n',
        # The clock and the timestamp in different tests.
        'import datetime as dt\nAT = "2026-12-24T09:00"\n'
        "def test_x():\n    assert dt.date.today()\ndef test_y():\n    assert AT\n",
    ],
)
def test_the_guard_passes_what_is_frozen_or_does_not_mix(tmp_path, source):
    _write(tmp_path, "test_sample.py", source)
    assert offenders(tmp_path) == []


# -- The fixture ----------------------------------------------------------------------


def test_frozen_today_stops_the_clock_the_judgments_read(frozen_today, graph):
    import importlib

    from cosmos_semantic.trust import local_today

    assert frozen_today == FROZEN_TODAY
    # The business zone (America/New_York) is still on the same day at FROZEN_NOW.
    assert local_today(graph) == FROZEN_TODAY
    for name in CLOCK_MODULES:
        clock = importlib.import_module(name).dt
        assert clock.date.today() == FROZEN_TODAY
        assert clock.datetime.now(dt.UTC) == FROZEN_NOW
        assert clock.datetime.now() == FROZEN_NOW.replace(tzinfo=None)
        assert clock.datetime.utcnow() == FROZEN_NOW.replace(tzinfo=None)
        # Real values still are dates and datetimes; built and parsed values are the real types.
        assert isinstance(dt.date(2026, 1, 1), clock.date)
        assert isinstance(dt.datetime(2026, 1, 1), clock.datetime)
        assert isinstance(dt.datetime(2026, 1, 1), clock.date)
        assert not isinstance(dt.date(2026, 1, 1), clock.datetime)
        assert type(clock.date(2026, 1, 1)) is dt.date
        assert type(clock.datetime.fromisoformat("2026-12-24T09:00:00+00:00")) is dt.datetime
        assert type(clock.date.fromisoformat("2026-12-24")) is dt.date
        assert clock.timedelta is dt.timedelta and clock.UTC is dt.UTC


def test_without_the_fixture_the_clock_runs():
    import importlib

    for name in CLOCK_MODULES:
        assert importlib.import_module(name).dt is dt
