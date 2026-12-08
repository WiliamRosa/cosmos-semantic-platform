"""Console sign-in through the identity provider (DEC-99).

The server side: `GET /v1/console/auth-config` is unauthenticated and returns public values
only. The browser side: `console/lib/auth.ts` (PKCE, state, token storage and refresh) runs in
Node, which strips its types (Node 22.18 or later), against a mock OIDC provider served here.
The repository has no JavaScript test runner, and adding one is not allowed; without a recent
enough Node these tests are skipped. The React wiring (lib/session.tsx, the sign-in dialog) is
checked by `npm run typecheck` and `npm run build` only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from fastapi.testclient import TestClient

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.service import SemanticService

ROOT = Path(__file__).resolve().parents[1]
AUTH_TS = ROOT / "console" / "lib" / "auth.ts"
ISSUER = "https://login.example.com/tenant/v2.0"


# -- server: the setting and the endpoint ------------------------------------------------------


def _client(graph, settings: AuthSettings | None) -> TestClient:
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    service = SemanticService(engine)
    auth = Authenticator(settings, graph.project.user_context) if settings else None
    return TestClient(create_app(service, auth))


def test_auth_config_is_public_and_carries_only_public_values(graph):
    settings = AuthSettings(
        issuer=ISSUER,
        audience="api://cosmos",
        jwks_url="https://login.example.com/keys",
        console_client_id="11111111-2222-3333-4444-555555555555",
        dev_keys={"secret-dev-key": DevKey(subject="dev@example.com")},
    )
    response = _client(graph, settings).get("/v1/console/auth-config")  # no credential
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "oidc": True,
        "issuer": ISSUER,
        "client_id": "11111111-2222-3333-4444-555555555555",
        "scopes": ["openid", "profile", "offline_access"],
    }
    assert "secret-dev-key" not in response.text
    assert "api://cosmos" not in response.text  # the audience is not needed to sign in


def test_auth_config_names_the_issuer_of_the_protected_resource_metadata(graph):
    client = _client(graph, AuthSettings(issuer=ISSUER, console_client_id="console"))
    metadata = client.get("/.well-known/oauth-protected-resource").json()
    assert metadata["authorization_servers"] == [
        client.get("/v1/console/auth-config").json()["issuer"]
    ]


def test_auth_config_without_oidc(graph):
    keys_only = AuthSettings(dev_keys={"k": DevKey(subject="s")}, console_client_id="console")
    assert _client(graph, keys_only).get("/v1/console/auth-config").json() == {"oidc": False}
    assert _client(graph, None).get("/v1/console/auth-config").json() == {"oidc": False}


def test_auth_config_without_a_console_client(graph):
    body = _client(graph, AuthSettings(issuer=ISSUER)).get("/v1/console/auth-config").json()
    assert body == {"oidc": True, "issuer": ISSUER}


def test_settings_from_env(monkeypatch):
    for name in ("COSMOS_DEV_API_KEYS", "COSMOS_OIDC_AUDIENCE", "COSMOS_OIDC_JWKS_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("COSMOS_OIDC_ISSUER", ISSUER)
    monkeypatch.delenv("COSMOS_OIDC_CONSOLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("COSMOS_OIDC_CONSOLE_SCOPES", raising=False)
    settings = AuthSettings.from_env()
    assert settings.console_client_id is None
    assert "client_id" not in settings.console_sign_in()

    monkeypatch.setenv("COSMOS_OIDC_CONSOLE_CLIENT_ID", "console-spa")
    monkeypatch.setenv("COSMOS_OIDC_CONSOLE_SCOPES", "openid offline_access api://cosmos/read")
    assert AuthSettings.from_env().console_sign_in() == {
        "oidc": True,
        "issuer": ISSUER,
        "client_id": "console-spa",
        "scopes": ["openid", "offline_access", "api://cosmos/read"],
    }


# -- browser: console/lib/auth.ts in Node, against a mock provider ------------------------------


def _node() -> str | None:
    node = shutil.which("node")
    if not node:
        return None
    version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    match = re.match(r"v(\d+)\.(\d+)", version)
    if not match:
        return None
    major, minor = int(match[1]), int(match[2])
    # Type stripping is on by default from Node 22.18 (and 23.6).
    return node if (major, minor) >= (22, 18) and (major, minor) != (23, 0) else None


NODE = _node()
needs_node = pytest.mark.skipif(NODE is None, reason="needs Node 22.18+ to run console/lib/auth.ts")


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class Provider:
    """A minimal OIDC provider on 127.0.0.1: discovery, authorize (redirects with a code) and
    token (checks the PKCE verifier against the challenge; issues and refreshes tokens)."""

    def __init__(self) -> None:
        self.codes: dict[str, dict[str, str]] = {}
        self.token_requests: list[dict[str, str]] = []
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlparse(self.path)
                if url.path == "/.well-known/openid-configuration":
                    return self._json(
                        200,
                        {
                            "issuer": provider.issuer,
                            "authorization_endpoint": f"{provider.issuer}/authorize",
                            "token_endpoint": f"{provider.issuer}/token",
                        },
                    )
                if url.path == "/authorize":
                    q = {k: v[0] for k, v in parse_qs(url.query).items()}
                    code = f"code-{len(provider.codes)}"
                    provider.codes[code] = q
                    self.send_response(302)
                    location = (
                        f"{q['redirect_uri']}?{urlencode({'code': code, 'state': q['state']})}"
                    )
                    self.send_header("Location", location)
                    self.end_headers()
                    return None
                return self._json(404, {})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
                provider.token_requests.append(form)
                if form.get("grant_type") == "authorization_code":
                    asked = provider.codes.pop(form.get("code", ""), None)
                    if (
                        asked is None
                        or asked["code_challenge_method"] != "S256"
                        or _challenge(form.get("code_verifier", "")) != asked["code_challenge"]
                        or form.get("redirect_uri") != asked["redirect_uri"]
                        or form.get("client_id") != asked["client_id"]
                    ):
                        return self._json(400, {"error": "invalid_grant"})
                    return self._json(
                        200,
                        {
                            "access_token": "access-1",
                            "token_type": "Bearer",
                            "expires_in": 3600,
                            "refresh_token": "refresh-1",
                        },
                    )
                if (
                    form.get("grant_type") == "refresh_token"
                    and form.get("refresh_token") == "refresh-1"
                ):
                    return self._json(
                        200, {"access_token": "access-2", "token_type": "Bearer", "expires_in": 60}
                    )
                return self._json(400, {"error": "invalid_grant"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.issuer = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def provider():
    p = Provider()
    yield p
    p.close()


HARNESS = r"""
import assert from "node:assert/strict";
const auth = await import(process.argv[2]);
const issuer = process.argv[3];
const scenario = process.argv[4];

function memory() {
  const m = new Map();
  return {
    map: m,
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
  };
}
const REDIRECT = "https://cosmos.example.com/console/";
const base = { clientId: "console-spa", scopes: ["openid", "offline_access"], redirectUri: REDIRECT };

async function start(storage, returnTo = "/console/catalog/?id=metric:revenue") {
  const endpoints = await auth.discover(issuer, {});
  const url = await auth.authorizationUrl({ ...base, endpoints, returnTo }, { storage });
  // The browser visits the provider, which redirects back to the console with code and state.
  const response = await fetch(url, { redirect: "manual" });
  return { url: new URL(url), back: new URL(response.headers.get("location")) };
}

const scenarios = {
  async pkce() {
    // RFC 7636, appendix B.
    assert.equal(
      await auth.codeChallenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
      "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
    );
    const seen = new Set();
    for (let i = 0; i < 50; i++) {
      const v = auth.randomString();
      assert.match(v, /^[A-Za-z0-9_-]{43}$/);
      seen.add(v);
    }
    assert.equal(seen.size, 50);
  },

  async flow() {
    const storage = memory();
    const { url, back } = await start(storage);
    assert.equal(url.searchParams.get("response_type"), "code");
    assert.equal(url.searchParams.get("code_challenge_method"), "S256");
    assert.equal(url.searchParams.get("client_id"), "console-spa");
    assert.equal(url.searchParams.get("scope"), "openid offline_access");
    assert.equal(url.searchParams.get("redirect_uri"), REDIRECT);
    assert.ok(!url.searchParams.has("code_verifier"));
    assert.ok(auth.isCallback(back.search));
    const result = await auth.completeSignIn(back.search, { basePath: "/console" }, { storage });
    assert.deepEqual(result, { kind: "signed_in", returnTo: "/console/catalog/?id=metric:revenue" });
    assert.equal(storage.getItem("cosmos.oidc.pending"), null);
    assert.ok(auth.hasToken({ storage }));
    assert.equal(await auth.accessToken({ storage }), "access-1");
    // The same response replayed: the pending request was used once.
    const again = await auth.completeSignIn(back.search, { basePath: "/console" }, { storage });
    assert.equal(again.kind, "error");
    // Near expiry, the refresh token gets a new access token and is kept (not rotated).
    const later = { storage, now: () => Date.now() + 3600 * 1000 };
    assert.equal(await auth.accessToken(later), "access-2");
    const kept = JSON.parse(storage.getItem("cosmos.oidc.token"));
    assert.equal(kept.refresh_token, "refresh-1");
    assert.equal(kept.access_token, "access-2");
  },

  async state_mismatch() {
    const storage = memory();
    const { back } = await start(storage);
    back.searchParams.set("state", "forged");
    const result = await auth.completeSignIn(back.search, { basePath: "/console" }, { storage });
    assert.equal(result.kind, "error");
    assert.match(result.message, /state/);
    assert.equal(auth.hasToken({ storage }), false);
    assert.equal(storage.getItem("cosmos.oidc.pending"), null);
  },

  async provider_error() {
    const storage = memory();
    const { url } = await start(storage);
    const search = `?error=access_denied&error_description=denied&state=${url.searchParams.get("state")}`;
    const result = await auth.completeSignIn(search, { basePath: "/console" }, { storage });
    assert.deepEqual(result, { kind: "error", message: "denied" });
    assert.equal(auth.hasToken({ storage }), false);
  },

  async stale_request() {
    const storage = memory();
    const { back } = await start(storage);
    const late = { storage, now: () => Date.now() + 11 * 60 * 1000 };
    const result = await auth.completeSignIn(back.search, { basePath: "/console" }, late);
    assert.equal(result.kind, "error");
    assert.equal(auth.hasToken({ storage }), false);
  },

  async expired_without_refresh() {
    const storage = memory();
    storage.setItem("cosmos.oidc.token", JSON.stringify({
      access_token: "old", expires_at: Date.now() - 1000, token_endpoint: `${issuer}/token`, client_id: "c",
    }));
    assert.equal(await auth.accessToken({ storage }), "");
    assert.equal(auth.hasToken({ storage }), false);
  },

  async refused_refresh() {
    const storage = memory();
    storage.setItem("cosmos.oidc.token", JSON.stringify({
      access_token: "old", expires_at: Date.now() - 1000, refresh_token: "revoked",
      token_endpoint: `${issuer}/token`, client_id: "c",
    }));
    assert.equal(await auth.accessToken({ storage }), "");
    assert.equal(auth.hasToken({ storage }), false);
  },

  async discovery_checks() {
    const doc = (body) => async () => new Response(JSON.stringify(body), { status: 200 });
    const good = { issuer: "https://idp.example.com", authorization_endpoint: "https://idp.example.com/a", token_endpoint: "https://idp.example.com/t" };
    assert.equal((await auth.discover("https://idp.example.com/", { fetch: doc(good) })).token_endpoint, good.token_endpoint);
    await assert.rejects(auth.discover("https://idp.example.com", { fetch: doc({ ...good, issuer: "https://evil.example.com" }) }), /issuer/);
    await assert.rejects(auth.discover("https://idp.example.com", { fetch: doc({ ...good, token_endpoint: "http://idp.example.com/t" }) }), /token endpoint/);
    await assert.rejects(auth.discover("http://idp.example.com", { fetch: doc(good) }), /HTTPS/);
  },

  async return_paths() {
    assert.equal(auth.safeReturn("/console/answers/?metric=x", "/console"), "/console/answers/?metric=x");
    for (const bad of ["https://evil.example.com/console/", "//evil.example.com/console/", "/other/", "/console/../admin", "/console\\..\\x"]) {
      assert.equal(auth.safeReturn(bad, "/console"), "/console/", bad);
    }
  },
};

await scenarios[scenario]();
console.log("ok");
"""

SCENARIOS = [
    "pkce",
    "flow",
    "state_mismatch",
    "provider_error",
    "stale_request",
    "expired_without_refresh",
    "refused_refresh",
    "discovery_checks",
    "return_paths",
]


@needs_node
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_console_auth_module(scenario, provider, tmp_path):
    harness = tmp_path / "harness.mjs"
    harness.write_text(HARNESS, encoding="utf-8")
    result = subprocess.run(
        [NODE, "--no-warnings", str(harness), AUTH_TS.as_uri(), provider.issuer, scenario],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
    if scenario == "flow":
        grants = [r["grant_type"] for r in provider.token_requests]
        assert grants == ["authorization_code", "refresh_token"]
        exchange = provider.token_requests[0]
        assert "client_secret" not in exchange  # a public client
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", exchange["code_verifier"])
