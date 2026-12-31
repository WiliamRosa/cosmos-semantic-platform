"""The live failure summary (DEC-186): which tests failed, on which backend, with no secret."""

from __future__ import annotations

import pytest

from tests import live_summary
from tests.live_summary import LiveSummary, backend_of, first_line, redact

pytest_plugins = ["pytester"]

# Built at run time, so secret scanning does not take the fake for a real token.
TOKEN = "dapi" + "0123456789abcdef" * 2


@pytest.mark.parametrize(
    "text",
    [
        f"HTTP 401 for token {TOKEN}",
        f"Authorization: Bearer {TOKEN}",
        "connect failed: access_token=s3cr3t-value-here host=x",
        "{'password': 'hunter2-hunter2'}",
        "mssql+pymssql://sa:Cosmos!Passw0rd@localhost:14330/master",
        "refresh failed ya29.a0AfH6SMBxyz-123",
        "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANB\n-----END PRIVATE KEY-----",
        "client_secret: abcdefgh12345",
        "pushed with ghp_abcdefghijklmnopqrstuv",
        "PERMISSION_DENIED: User someone.else@example.org does not have USE CATALOG",
        "as svc-runner@sandbox-123.iam.gserviceaccount.com",
        "cannot reach dbc-1a2b3c4d-5e6f.cloud.databricks.com",
        "open /home/someone/.databrickscfg failed",
        r"open C:\\Users\\someone\\.databrickscfg failed",
        "GET https://bucket.s3.amazonaws.com/f?X-Amz-Signature=abc123def456&X-Amz-Date=1",
        "GET https://acct.blob.core.windows.net/c/f?sv=2020&sig=abc123def456",
        "secret dose0123456789abcdef0123 rejected",
        "client GOCSPX-abcdefghijklmnop rejected",
        "refresh 1//0abcdefghijklmnopqrstuvwxyz failed",
        "key AIzaSyA-abcdefghijklmnopqrstuvwxyz12345 invalid",
        "id AKIAABCDEFGHIJKLMNOP denied",
        "jwt eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl expired",
        "postgresql://u:p@ssW0rd@host/db",
        "https://ghp_tokenvalue12345@github.com/x",
        "redis://:pw-value-99@host:6379",
        "password='correct horse battery' rejected",
    ],
)
def test_redact_removes_secret_shapes(text):
    out = redact(text, environ={})
    assert "[REDACTED]" in out or "~" in out
    for secret in (
        TOKEN,
        "s3cr3t-value-here",
        "hunter2-hunter2",
        "Cosmos!Passw0rd",
        "ya29.a0AfH6SMBxyz",
        "MIIEvQIBADANB",
        "abcdefgh12345",
        "ghp_abcdefghijklmnopqrstuv",
        "someone",
        "sandbox-123",
        "dbc-1a2b3c4d",
        "abc123def456",
        "dose0123456789abcdef",
        "GOCSPX-abcdefghijklmnop",
        "1//0abcdefghijklmnop",
        "AIzaSyA-abcdefghij",
        "AKIAABCDEFGHIJKLMNOP",
        "eyJhbGciOi",
        "ssW0rd",
        "ghp_tokenvalue12345",
        "pw-value-99",
        "horse",
        "battery",
    ):
        assert secret not in out


def test_redact_removes_values_of_credential_environment_variables():
    environ = {
        "DATABRICKS_TOKEN": "opaque-value-123",
        "COSMOS_ORACLE_PASSWORD": "cosmos-oracle",
        "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/abc",
        "SHORT_KEY": "abc",
    }
    out = redact("saw opaque-value-123 and cosmos-oracle on /sql/1.0/warehouses/abc", environ)
    assert "opaque-value-123" not in out and "cosmos-oracle" not in out
    # Not credential-like, kept: it tells where the session went.
    assert "/sql/1.0/warehouses/abc" in out


def test_redact_environment_passwords_identities_and_public_values():
    environ = {
        "MYSQL_PWD": "mysql-pass-1",
        "DATABRICKS_PAT": "pat-value-77",
        "COSMOS_PG_URI": "postgresql://cosmos:p%40ss-w0rd@localhost:15432/cosmos",
        "DATABRICKS_SERVER_HOSTNAME": "adb-42.example.net",
        "SNOWFLAKE_USER": "jdoe",
        "COSMOS_ORACLE_PASSWORD": "cosmos",
        "PWD": "/work/tree",
    }
    out = redact(
        "mysql-pass-1 pat-value-77 p@ss-w0rd p%40ss-w0rd adb-42.example.net jdoe "
        "cosmos_demo /work/tree",
        environ,
    )
    for secret in ("mysql-pass-1", "pat-value-77", "p@ss-w0rd", "p%40ss", "adb-42", "jdoe"):
        assert secret not in out
    # The documented local test password and the working directory are not secrets.
    assert "cosmos_demo" in out and "/work/tree" in out


def test_redact_is_fast_on_hostile_input_and_keeps_test_ids():
    import time

    started = time.monotonic()
    redact("token-" * 5000, environ={})
    assert time.monotonic() - started < 2
    nodeid = "tests/t.py::TestAuth::test_token[databricks]"
    assert redact(nodeid, environ={}) == nodeid


def test_redact_is_idempotent():
    once = redact(f"HTTP 401 Unauthorized: invalid token {TOKEN} password=abc12345", environ={})
    assert redact(once, environ={}) == once


def test_redact_keeps_ordinary_errors():
    text = "AssertionError: assert 10 == 12 (revenue, 2026-01)"
    assert redact(text, environ={}) == text


def test_first_line_skips_blanks_and_shortens():
    assert first_line("\n\n  boom  \nsecond") == "boom"
    long = first_line("x" * 1000)
    assert len(long) == live_summary.MAX_LINE and long.endswith("...")


def test_backend_from_markers_fixtures_params_and_id():
    assert backend_of("tests/t.py::test_a", {"databricks"}, set()) == "databricks"
    assert backend_of("tests/t.py::test_a", set(), {"bigquery_connector"}) == "bigquery"
    # The parameter wins over the module name.
    assert backend_of("tests/test_databricks_x.py::t[bigquery_connector]", set(), set()) == (
        "bigquery"
    )
    assert backend_of("tests/test_databricks_x.py::t", set(), set()) == "databricks"
    assert backend_of("tests/t.py::test_a[duckdb]", set(), set()) == "other"


def test_render_counts_and_limits(tmp_path):
    summary = LiveSummary(tmp_path / "s.md")
    for i in range(12):
        summary.add(f"tests/t.py::test_{i}[databricks]", "call", "databricks", "assert 1 == 2")
    summary.add("tests/t.py::test_q[bigquery]", "setup", "bigquery", f"token {TOKEN} expired")
    summary.write(1)
    text = (tmp_path / "s.md").read_text(encoding="utf-8")
    assert "- databricks: 12 failed, 0 errors" in text
    assert "- bigquery: 0 failed, 1 errors" in text
    assert "First 10 of 13:" in text
    assert text.count("FAILED ") == 10
    assert TOKEN not in text
    assert text.rstrip().endswith("```")


def test_render_neutralises_markdown(tmp_path):
    summary = LiveSummary(tmp_path / "s.md")
    summary.add("tests/t.py::test_a", "call", "other", "```\n@maintainer <img src=x>")
    text = summary.render(1)
    assert text.count("```") == 2  # only the fence the summary opens and closes


def test_render_failure_outside_tests(tmp_path):
    assert "failed outside any test" in LiveSummary(tmp_path / "s.md").render(2)


def test_start_removes_a_stale_summary_and_write_survives_a_bad_path(tmp_path, capsys):
    stale = tmp_path / "s.md"
    stale.write_text("old", encoding="utf-8")
    LiveSummary(stale).start()
    assert not stale.exists()
    LiveSummary(tmp_path).write(1)  # a directory: warns, does not raise
    assert "could not write" in capsys.readouterr().err


def test_render_without_failures(tmp_path):
    summary = LiveSummary(tmp_path / "nested" / "s.md")
    summary.write(0)
    assert "No failures or errors." in (tmp_path / "nested" / "s.md").read_text("utf-8")


def test_session_writes_summary_only_when_asked(pytester, monkeypatch, tmp_path):
    """End to end through the repository's own hooks: a failing call, an erroring fixture and a
    pass; the secret in the environment never reaches the file."""
    monkeypatch.setenv("DATABRICKS_TOKEN", "env-secret-value-42")
    pytester.makeconftest(
        "from tests.conftest import pytest_configure, pytest_runtest_makereport, "
        "pytest_collectreport, pytest_sessionfinish\n"
        "import pytest\n"
        "@pytest.fixture\n"
        "def databricks_connector():\n"
        "    raise RuntimeError('cannot reach warehouse with env-secret-value-42')\n"
    )
    pytester.makepyfile(
        test_live="""
        import pytest

        def test_ok():
            pass

        @pytest.mark.bigquery
        def test_numbers():
            assert 10 == 12

        def test_reach(databricks_connector):
            pass
        """
    )
    pytester.syspathinsert(str(live_summary.Path(__file__).resolve().parents[1]))
    target = tmp_path / "summary.md"
    monkeypatch.delenv(live_summary.ENV_VAR, raising=False)
    pytester.runpytest_inprocess("-p", "no:cacheprovider").assert_outcomes(
        passed=1, failed=1, errors=1
    )
    assert not target.exists()

    monkeypatch.setenv(live_summary.ENV_VAR, str(target))
    pytester.runpytest_inprocess("-p", "no:cacheprovider").assert_outcomes(
        passed=1, failed=1, errors=1
    )
    text = target.read_text(encoding="utf-8")
    assert "- bigquery: 1 failed, 0 errors" in text
    assert "- databricks: 0 failed, 1 errors" in text
    assert "[bigquery] FAILED test_live.py::test_numbers" in text
    assert "[databricks] ERROR at setup test_live.py::test_reach" in text
    assert "cannot reach warehouse" in text
    assert "env-secret-value-42" not in text

    # A module that cannot be imported is an error in the summary, never an all clear.
    pytester.makepyfile(test_broken="import module_that_does_not_exist\n")
    pytester.runpytest_inprocess("-p", "no:cacheprovider")
    text = target.read_text(encoding="utf-8")
    assert "ERROR at collect test_broken.py" in text


# -- A backend that cannot authenticate stops at once (DEC-199) -------------------------


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("HTTP 401 Unauthorized"),
        RuntimeError("Error during request to server: Invalid access token"),
        PermissionError("403 Forbidden: PERMISSION_DENIED on project"),
        RuntimeError("google.auth.exceptions.RefreshError: invalid_grant"),
        RuntimeError("DefaultCredentialsError: Your default credentials were not found"),
        RuntimeError("Login failed for user 'sa'"),
    ],
)
def test_stop_reason_recognises_authentication_failures(error):
    assert live_summary.stop_reason(error, environ={}).startswith("authentication failed: ")


def test_stop_reason_other_failures_redaction_and_cause():
    reason = live_summary.stop_reason(ConnectionError("cannot reach host\nmore"), environ={})
    assert reason == "setup failed: ConnectionError: cannot reach host"
    secret = live_summary.stop_reason(
        RuntimeError(f"bad token {TOKEN} for opaque-env-77"),
        environ={"DATABRICKS_TOKEN": "opaque-env-77"},
    )
    assert TOKEN not in secret and "opaque-env-77" not in secret
    try:
        try:
            raise RuntimeError("401 Unauthorized")
        except RuntimeError as inner:
            raise ValueError("connector failed") from inner
    except ValueError as outer:
        assert live_summary.stop_reason(outer, environ={}).startswith("authentication failed:")


def test_render_puts_stopped_backends_first(tmp_path):
    summary = LiveSummary(tmp_path / "s.md")
    summary.add("tests/t.py::test_a[databricks]", "setup", "databricks", "databricks: boom")
    summary.stop("databricks", f"authentication failed: token {TOKEN} expired `x`")
    text = summary.render(1)
    stopped = text.index("databricks: authentication failed")
    assert stopped < text.index("- databricks: 0 failed, 1 errors")
    assert TOKEN not in text and "`x`" not in text


def test_auth_failure_is_one_error_and_the_session_fails(pytester, monkeypatch, tmp_path):
    """The real `databricks_connector` fixture with a login that fails: the first test errors
    with one line naming the backend and reason, every other test of the backend (fixture
    argument or `getfixturevalue` in the body) is skipped, the session fails, and the summary
    leads with the reason. No secret reaches the output or the file."""
    from tests import conftest

    def refuse(config):
        raise RuntimeError(f"HTTP 401 Unauthorized: invalid token {TOKEN} env-secret-value-42")

    monkeypatch.setattr(conftest, "connect", refuse)
    # The inner session resets the session state; the outer live session keeps its own.
    monkeypatch.setattr(conftest, "_LIVE_SUMMARY", list(conftest._LIVE_SUMMARY))
    monkeypatch.setattr(conftest, "_REPORTED_STOPS", set(conftest._REPORTED_STOPS))
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setenv("DATABRICKS_TOKEN", "env-secret-value-42")
    target = tmp_path / "summary.md"
    monkeypatch.setenv(live_summary.ENV_VAR, str(target))
    pytester.makeconftest(
        "from tests.conftest import pytest_configure, pytest_runtest_makereport, "
        "pytest_collectreport, pytest_sessionfinish, databricks_connector\n"
        "import pytest\n"
        "@pytest.fixture(scope='session')\n"
        "def tables():\n"
        "    return {}\n"
    )
    pytester.makepyfile(
        test_live="""
        import pytest

        def test_ok():
            pass

        @pytest.mark.parametrize("n", range(5))
        def test_reach(databricks_connector, n):
            pass

        def test_in_body(request):
            request.getfixturevalue("databricks_connector")
        """
    )
    pytester.syspathinsert(str(live_summary.Path(__file__).resolve().parents[1]))
    result = pytester.runpytest_inprocess("-p", "no:cacheprovider", "-rs")
    result.assert_outcomes(passed=1, skipped=5, errors=1)
    assert result.ret != 0
    out = result.stdout.str()
    assert "databricks: authentication failed: RuntimeError: HTTP 401 Unauthorized" in out
    assert TOKEN not in out and "env-secret-value-42" not in out
    text = target.read_text(encoding="utf-8")
    first = text.index("databricks: authentication failed")
    assert first < text.index("- databricks: 0 failed, 1 errors")
    assert TOKEN not in text and "env-secret-value-42" not in text
    assert "LiveBackendStopped" not in text and "[REDACTED]]" not in text
