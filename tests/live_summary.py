"""A short, redacted failure summary for live test sessions (DEC-186).

The local runner runs the live suites (Databricks, BigQuery) and reports only counts, so a
failing run says nothing about *which* tests fail. With ``COSMOS_LIVE_SUMMARY`` set to a file
path, the session writes that file at the end: the failure and error counts per backend, then
the first ten failing or erroring test ids with the phase that failed (``setup`` means the test
never ran, often because the connector could not reach the warehouse) and the first line of the
error. Secrets are removed from every line before it is written: the values of credential-like
environment variables, tokens, keys, passwords and the user information in URIs.

Without the variable nothing is collected and nothing is written.

A live backend whose connector cannot be set up (DEC-199), most often because authentication
fails, is stopped once: the first test that needs it errors with one line such as
``databricks: authentication failed: <reason>``, and every later test of that backend is skipped
with the same reason instead of repeating the error. The session still fails. With the summary
on, the reasons of the stopped backends come first.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

ENV_VAR = "COSMOS_LIVE_SUMMARY"
LIMIT = 10
MAX_LINE = 300
BACKENDS = ("databricks", "bigquery", "snowflake")

_SECRET_NAME = re.compile(
    r"TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|KEY|CREDENTIAL|.+_PWD$|_PAT$|_URI$|_DSN$", re.I
)
# Not secret, but they identify an account or workspace, and the summary may become public.
_IDENTITY_NAMES = frozenset(
    {
        "DATABRICKS_SERVER_HOSTNAME",
        "DATABRICKS_HOST",
        "SNOWFLAKE_ACCOUNT",
        "SNOWFLAKE_USER",
        "COSMOS_BIGQUERY_PROJECT",
    }
)
# The documented password of the local test containers: public, and so short that removing it
# would hide every "cosmos" in test ids and errors.
_PUBLIC_VALUES = frozenset({"cosmos"})
_R = "[REDACTED]"
_PATTERNS = (
    # PEM blocks (private keys, certificates).
    (re.compile(r"-----BEGIN [A-Z ]+-----.*?(-----END [A-Z ]+-----|$)", re.S), _R),
    # The query string of any URL: signed URLs (S3, GCS, Azure SAS) carry their signature there.
    (re.compile(r"(https?://[^\s?'\"]+)\?[^\s'\"]+", re.I), r"\1?" + _R),
    # User information in URIs, with or without a password.
    (re.compile(r"(://)[^/\s'\"]+@"), r"\1" + _R + "@"),
    # Token shapes that need no keyword before them.
    (re.compile(r"\bdapi[0-9a-f]{16,}(-\d+)?\b", re.I), _R),  # Databricks PAT
    (re.compile(r"\bdose[0-9a-f]{16,}\b", re.I), _R),  # Databricks OAuth secret
    (re.compile(r"\bya29\.[\w.\-]+"), _R),  # Google access token
    (re.compile(r"\b1//0[\w\-]{20,}"), _R),  # Google refresh token
    (re.compile(r"\bGOCSPX-[\w\-]+"), _R),  # Google client secret
    (re.compile(r"\bAIza[\w\-]{30,}"), _R),  # Google API key
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), _R),  # AWS access key id
    (re.compile(r"\beyJ[\w\-]+\.[\w\-]+\.[\w\-]+"), _R),  # JWT
    (re.compile(r"\b(gh[pousr]|github_pat)_\w{10,}"), _R),  # GitHub
    # Authorization headers.
    (re.compile(r"\b(Bearer|Basic|token)\s+[\w.\-+/=~]{8,}", re.I), r"\1 " + _R),
    # key=value and key: value pairs for credential-like keys; a quoted value is removed whole.
    (
        re.compile(
            r"((?:token|secret|password|passwd|pwd|passphrase|api[_\-]?key|"
            r"private[_\-]?key|credentials?|auth|sig|signature)[\w\-]{0,64}[\"']?\s*"
            r"(?:=|:(?!:))\s*)"
            r"(?!\[REDACTED\])(\"[^\"]*\"|'[^']*'|[^\s\"',;&)}\]]+)",
            re.I,
        ),
        r"\1" + _R,
    ),
    # Email addresses, service accounts included.
    (re.compile(r"\b[\w.+\-]{1,64}@[\w\-]{1,63}(\.[\w\-]{1,63}){1,6}\b"), _R),
    # Workspace and account hosts.
    (
        re.compile(
            r"\b[\w\-]{1,63}(\.[\w\-]{1,63}){0,6}\.(databricks\.com|azuredatabricks\.net|"
            r"snowflakecomputing\.com)\b",
            re.I,
        ),
        _R,
    ),
    # Home directories name the user.
    (re.compile(r"(/home|/Users)/[^/\s'\"]+"), "~"),
    (re.compile(r"\b[A-Za-z]:\\+Users\\+[^\\\s'\"]+"), "~"),
)


def _secret_values(environ: dict[str, str]) -> list[str]:
    """The values to remove: credential-like environment variables (and the password inside a
    URI variable, raw and decoded) and account identifiers, longest first, so a value that
    contains another is removed whole."""
    values: set[str] = set()
    for name, value in environ.items():
        if not value or value in _PUBLIC_VALUES:
            continue
        if name.upper() in _IDENTITY_NAMES and len(value) >= 3:
            values.add(value)
        elif _SECRET_NAME.search(name) and name.upper() not in {"PWD", "OLDPWD"}:
            if len(value) >= 6:
                values.add(value)
            if "://" in value:
                try:
                    password = urlsplit(value).password
                except ValueError:
                    password = None
                if password and password not in _PUBLIC_VALUES:
                    values.update(v for v in (password, unquote(password)) if len(v) >= 4)
    return sorted(values, key=len, reverse=True)


def redact(text: str, environ: dict[str, str] | None = None) -> str:
    """``text`` with secrets and account identifiers replaced by ``[REDACTED]``. Best effort:
    patterns cannot recognise every secret."""
    for value in _secret_values(dict(os.environ) if environ is None else environ):
        text = text.replace(value, _R)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def first_line(text: str) -> str:
    """The first non-empty line of an error, shortened to ``MAX_LINE`` characters."""
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= MAX_LINE else line[: MAX_LINE - 3] + "..."
    return ""


# Messages of the drivers (Databricks SQL and SDK, google-auth, Snowflake, ODBC, DB-API) when the
# credentials are missing, wrong or expired.
_AUTH_ERROR = re.compile(
    r"\b40[13]\b|unauthori[sz]ed|unauthenticated|authenticat|credential|forbidden|"
    r"permission[_ ]denied|access[_ ]denied|invalid[_ ]grant|invalid[_ ]token|token.{0,20}expired|"
    r"expired.{0,20}token|login failed|invalid (?:access token|username or password)|"
    r"refresherror|not authorized",
    re.I,
)


class LiveBackendStopped(pytest.fail.Exception):
    """A live backend that could not be set up (DEC-199). Raised once, by the connector fixture;
    the session-scoped fixture then hands the same exception to every later test of the backend,
    and ``tests/conftest.py`` turns those repeats into skips."""

    def __init__(self, backend: str, reason: str) -> None:
        self.backend = backend
        self.reason = reason
        super().__init__(f"{backend}: {reason}", pytrace=False)


def stop_reason(exc: BaseException, environ: dict[str, str] | None = None) -> str:
    """The redacted one-line reason a backend could not be set up: ``authentication failed: ...``
    when the error reads as a credential problem, ``setup failed: ...`` otherwise."""
    texts = [f"{type(exc).__name__}: {exc}"]
    cause = exc.__cause__ or exc.__context__
    if cause is not None:
        texts.append(f"{type(cause).__name__}: {cause}")
    kind = "authentication failed" if any(_AUTH_ERROR.search(t) for t in texts) else "setup failed"
    detail = first_line(redact(texts[0], environ)) or type(exc).__name__
    return f"{kind}: {detail}"


def backend_of(nodeid: str, markers: set[str], fixtures: set[str]) -> str:
    """The live backend a test ran against, from its markers, fixtures or id."""
    lowered = nodeid.lower()
    params = lowered[lowered.find("[") :] if "[" in lowered else ""
    for found in (
        lambda name: name in markers,
        lambda name: f"{name}_connector" in fixtures,
        lambda name: name in params,
        lambda name: name in lowered,
    ):
        for name in BACKENDS:
            if found(name):
                return name
    return "other"


@dataclass
class Failure:
    nodeid: str
    phase: str
    backend: str
    error: str


@dataclass
class LiveSummary:
    """Collects failures and errors during a session and writes the summary at the end."""

    path: Path
    failures: list[Failure] = field(default_factory=list)
    stopped: dict[str, str] = field(default_factory=dict)

    def stop(self, backend: str, reason: str) -> None:
        """Records a backend stopped at setup (DEC-199); its reason leads the summary."""
        self.stopped.setdefault(backend, first_line(redact(reason)))

    def add(self, nodeid: str, phase: str, backend: str, error: str) -> None:
        self.failures.append(Failure(nodeid, phase, backend, first_line(redact(error))))

    def start(self) -> None:
        """Removes a summary left by an earlier session, so a crash never leaves a stale one."""
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            sys.stderr.write(f"live summary: could not remove {self.path}: {exc}\n")

    def render(self, exitstatus: int) -> str:
        lines = [f"Live test failures (exit status {exitstatus})", ""]
        if self.stopped:
            lines += ["Stopped at setup (the remaining tests of the backend were skipped):", ""]
            lines += ["```text"]
            lines += [_plain(f"{b}: {r}") for b, r in sorted(self.stopped.items())]
            lines += ["```", ""]
        if not self.failures:
            if exitstatus == 0:
                lines.append("No failures or errors.")
            else:
                lines.append("The session failed outside any test (no test failure recorded).")
            return "\n".join(lines) + "\n"
        counts: dict[str, list[int]] = {}
        for item in self.failures:
            failed, errors = counts.setdefault(item.backend, [0, 0])
            counts[item.backend] = [
                failed + (item.phase == "call"),
                errors + (item.phase != "call"),
            ]
        for backend, (failed, errors) in sorted(counts.items()):
            lines.append(f"- {backend}: {failed} failed, {errors} errors")
        shown = self.failures[:LIMIT]
        # Error text comes from the warehouse: kept in a code block, so no mention, link or
        # HTML renders when the summary is posted as Markdown.
        lines += ["", f"First {len(shown)} of {len(self.failures)}:", "", "```text"]
        for item in shown:
            kind = "FAILED" if item.phase == "call" else f"ERROR at {item.phase}"
            lines.append(_plain(f"[{item.backend}] {kind} {redact(item.nodeid)}"))
            if item.error:
                lines.append(_plain(f"    {item.error}"))
        lines.append("```")
        return "\n".join(lines) + "\n"

    def write(self, exitstatus: int) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(self.render(exitstatus), encoding="utf-8")
        except OSError as exc:
            sys.stderr.write(f"live summary: could not write {self.path}: {exc}\n")


def _plain(line: str) -> str:
    return line.replace("`", "'")


def from_environment() -> LiveSummary | None:
    target = os.environ.get(ENV_VAR)
    if not target:
        return None
    summary = LiveSummary(Path(target))
    summary.start()
    return summary


def error_text(report) -> str:
    """The most specific error message of a failed test report."""
    crash = getattr(getattr(report, "longrepr", None), "reprcrash", None)
    if crash is not None and getattr(crash, "message", None):
        return crash.message
    return str(getattr(report, "longreprtext", "") or report.longrepr or "")
