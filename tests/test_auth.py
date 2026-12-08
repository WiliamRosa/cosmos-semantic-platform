"""Identity settings (DEC-112): console sign-in requires an audience, and OIDC without one is a
warning. Token verification itself is unchanged."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from typer.testing import CliRunner

from cosmos_semantic.auth import Authenticator, AuthError, AuthSettings
from cosmos_semantic.cli import app

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "ecommerce" / "semantic"
CONNECTIONS = ROOT / "examples" / "ecommerce" / "connections.yml"
ISSUER = "https://login.microsoftonline.com/tenant-test/v2.0"
AUDIENCE = "api://cosmos-semantic"
IDENTITY_ENV = (
    "COSMOS_OIDC_ISSUER",
    "COSMOS_OIDC_AUDIENCE",
    "COSMOS_OIDC_JWKS_URL",
    "COSMOS_OIDC_CONSOLE_CLIENT_ID",
    "COSMOS_OIDC_CONSOLE_SCOPES",
    "COSMOS_DEV_API_KEYS",
)

runner = CliRunner()


@pytest.fixture
def env(monkeypatch):
    """A clean identity environment; returns a setter."""
    for name in IDENTITY_ENV + ("COSMOS_RUNS_LOG",):
        monkeypatch.delenv(name, raising=False)

    def set_env(**values: str) -> None:
        for name, value in values.items():
            monkeypatch.setenv(name, value)

    return set_env


@pytest.fixture
def no_uvicorn(monkeypatch):
    """Records whether `cosmos serve` got as far as starting the server."""
    import uvicorn

    started: list[bool] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: started.append(True))
    return started


# -- settings --------------------------------------------------------------------------------


def test_console_sign_in_without_an_audience_is_a_startup_error():
    settings = AuthSettings(issuer=ISSUER, console_client_id="console-spa")
    problem = settings.startup_error()
    assert problem and "COSMOS_OIDC_AUDIENCE" in problem
    assert "COSMOS_OIDC_CONSOLE_CLIENT_ID" in problem
    # An empty audience (as main.bicep passes when the field is left empty) is no audience.
    assert AuthSettings(issuer=ISSUER, audience="", console_client_id="c").startup_error()
    assert settings.warnings() == []  # the error says it all


@pytest.mark.parametrize(
    "settings",
    [
        AuthSettings(issuer=ISSUER, audience=AUDIENCE, console_client_id="console-spa"),
        AuthSettings(issuer=ISSUER, audience=AUDIENCE),
        AuthSettings(issuer=ISSUER),
        AuthSettings(),
    ],
)
def test_settings_that_start(settings):
    assert settings.startup_error() is None


def test_oidc_without_an_audience_warns():
    [warning] = AuthSettings(issuer=ISSUER).warnings()
    assert "COSMOS_OIDC_AUDIENCE" in warning and "any token" in warning
    assert AuthSettings(issuer=ISSUER, audience=AUDIENCE).warnings() == []
    assert AuthSettings().warnings() == []


# -- verification is unchanged ----------------------------------------------------------------


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _claims(settings: AuthSettings, key, aud: str) -> dict:
    authenticator = Authenticator(settings, {})

    class FakeJWKS:
        def get_signing_key_from_jwt(self, _token):
            return type("Key", (), {"key": key.public_key()})()

    authenticator.__dict__["_jwks"] = FakeJWKS()
    now = int(time.time())
    payload = {"iss": ISSUER, "aud": aud, "sub": "u1", "iat": now, "exp": now + 600}
    return authenticator.claims(jwt.encode(payload, key, algorithm="RS256"))


def test_verification_with_and_without_an_audience(signing_key):
    with_audience = AuthSettings(issuer=ISSUER, audience=AUDIENCE)
    assert _claims(with_audience, signing_key, AUDIENCE)["sub"] == "u1"
    with pytest.raises(AuthError):
        _claims(with_audience, signing_key, "api://another-app")
    # Without an audience (and without console sign-in) any audience is still accepted: the
    # warning says so, the behaviour stays as it was.
    assert _claims(AuthSettings(issuer=ISSUER), signing_key, "api://another-app")["sub"] == "u1"


# -- cosmos serve -----------------------------------------------------------------------------


def _serve() -> list[str]:
    return ["serve", "-m", str(EXAMPLE), "-c", str(CONNECTIONS)]


def test_serve_refuses_console_sign_in_without_an_audience(env, no_uvicorn):
    env(COSMOS_OIDC_ISSUER=ISSUER, COSMOS_OIDC_CONSOLE_CLIENT_ID="console-spa")
    result = runner.invoke(app, _serve())
    assert result.exit_code == 1
    assert "COSMOS_OIDC_AUDIENCE" in result.output
    assert no_uvicorn == []


def test_serve_starts_with_console_sign_in_and_an_audience(env, no_uvicorn):
    env(
        COSMOS_OIDC_ISSUER=ISSUER,
        COSMOS_OIDC_AUDIENCE=AUDIENCE,
        COSMOS_OIDC_CONSOLE_CLIENT_ID="console-spa",
    )
    result = runner.invoke(app, _serve())
    assert result.exit_code == 0, result.output
    assert no_uvicorn == [True]


def test_serve_logs_a_warning_for_oidc_without_an_audience(env, no_uvicorn, caplog):
    env(COSMOS_OIDC_ISSUER=ISSUER)
    with caplog.at_level(logging.WARNING, logger="cosmos_semantic"):
        result = runner.invoke(app, _serve())
    assert result.exit_code == 0, result.output
    assert no_uvicorn == [True]
    assert any("any token the issuer signs" in r.getMessage() for r in caplog.records)


# -- cosmos check -----------------------------------------------------------------------------


def test_check_warns_about_oidc_without_an_audience(env):
    env(COSMOS_OIDC_ISSUER=ISSUER)
    result = runner.invoke(app, ["check", "-m", str(EXAMPLE)])
    assert result.exit_code == 0, result.output
    assert "warning: COSMOS_OIDC_ISSUER is set without COSMOS_OIDC_AUDIENCE" in result.output

    result = runner.invoke(app, ["check", "-m", str(EXAMPLE), "--github"])
    assert "::warning::COSMOS_OIDC_ISSUER is set without COSMOS_OIDC_AUDIENCE" in result.output


def test_check_warns_that_serve_would_refuse(env):
    env(COSMOS_OIDC_ISSUER=ISSUER, COSMOS_OIDC_CONSOLE_CLIENT_ID="console-spa")
    result = runner.invoke(app, ["check", "-m", str(EXAMPLE)])
    assert result.exit_code == 0, result.output
    assert "warning: cosmos serve refuses to start" in result.output


def test_check_is_quiet_with_an_audience(env):
    env(
        COSMOS_OIDC_ISSUER=ISSUER,
        COSMOS_OIDC_AUDIENCE=AUDIENCE,
        COSMOS_OIDC_CONSOLE_CLIENT_ID="console-spa",
    )
    result = runner.invoke(app, ["check", "-m", str(EXAMPLE)])
    assert result.exit_code == 0, result.output
    assert "COSMOS_OIDC" not in result.output
