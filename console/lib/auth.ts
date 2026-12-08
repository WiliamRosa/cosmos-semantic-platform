// Sign-in through the identity provider (DEC-99, first slice): the OAuth 2.0 authorization code
// flow with PKCE (RFC 7636, S256), run in the browser with a public client ID
// (`COSMOS_OIDC_CONSOLE_CLIENT_ID`). Cosmos never issues tokens (ADR 0007): the provider does,
// and the server validates them as for any API client.
//
// - The access token, its expiry and the refresh token (when the provider returns one) are kept
//   in sessionStorage, never localStorage: they last for this tab and are gone when it closes.
// - On expiry the refresh token is used at the token endpoint; without one the token is dropped
//   and the console asks to sign in again. Silent renewal in an iframe and sign-out at the
//   provider are the second slice.
// - The redirect URI is the console's root (`<origin>/console/`); the page the user was on is
//   kept with the pending request and restored after the callback.
//
// This file imports nothing and uses only erasable TypeScript, so `tests/test_console_auth.py`
// runs it with Node's type stripping, without a JavaScript test runner.

/** `GET /v1/console/auth-config`: public values only. */
export interface AuthConfig {
  oidc: boolean;
  issuer?: string;
  client_id?: string;
  scopes?: string[];
}

/** The parts of the provider's `/.well-known/openid-configuration` the flow uses. */
export interface ProviderEndpoints {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
}

export interface TokenSet {
  access_token: string;
  /** Milliseconds since the epoch. */
  expires_at: number;
  refresh_token?: string;
  token_endpoint: string;
  client_id: string;
}

interface Pending {
  state: string;
  verifier: string;
  redirect_uri: string;
  return_to: string;
  token_endpoint: string;
  client_id: string;
  at: number;
}

/** The subset of the Web Storage API used here; tests pass an in-memory one. */
export type KeyValue = Pick<Storage, "getItem" | "setItem" | "removeItem">;
type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export interface Env {
  storage?: KeyValue | null;
  fetch?: Fetch;
  now?: () => number;
}

const TOKEN_KEY = "cosmos.oidc.token";
const PENDING_KEY = "cosmos.oidc.pending";
/** A sign-in not completed within this time is refused at the callback. */
const PENDING_TTL_MS = 10 * 60 * 1000;
/** Refresh this long before the token expires, so a request never leaves with a stale one. */
const SKEW_MS = 30 * 1000;
/** When the token response has no `expires_in`: assume a short life and refresh early. */
const DEFAULT_LIFETIME_S = 300;

function storageOf(env: Env): KeyValue | null {
  if (env.storage !== undefined) return env.storage;
  try {
    return globalThis.sessionStorage ?? null;
  } catch {
    return null; // storage blocked: sign-in through the provider is unavailable
  }
}

function read<T>(storage: KeyValue | null, key: string): T | null {
  try {
    const raw = storage?.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

function write(storage: KeyValue | null, key: string, value: unknown): void {
  try {
    storage?.setItem(key, JSON.stringify(value));
  } catch {
    /* storage full or blocked */
  }
}

function remove(storage: KeyValue | null, key: string): void {
  try {
    storage?.removeItem(key);
  } catch {
    /* storage blocked */
  }
}

function base64url(bytes: Uint8Array): string {
  let text = "";
  for (const b of bytes) text += String.fromCharCode(b);
  return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** A cryptographically random URL-safe string: 32 bytes give a 43-character PKCE verifier. */
export function randomString(bytes: number = 32): string {
  const buffer = new Uint8Array(bytes);
  crypto.getRandomValues(buffer);
  return base64url(buffer);
}

/** The S256 code challenge of a verifier: base64url(SHA-256(verifier)), RFC 7636 §4.2. */
export async function codeChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64url(new Uint8Array(digest));
}

/** HTTPS, or HTTP on this machine only (a provider in development). */
export function isSecureUrl(url: string): boolean {
  try {
    const u = new URL(url);
    if (u.protocol === "https:") return true;
    return u.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(u.hostname);
  } catch {
    return false;
  }
}

function trimSlash(url: string): string {
  return url.replace(/\/+$/, "");
}

/** Reads the provider's discovery document and checks that it belongs to `issuer`. */
export async function discover(issuer: string, env: Env = {}): Promise<ProviderEndpoints> {
  const fetchFn = env.fetch ?? fetch;
  if (!isSecureUrl(issuer)) throw new Error("the issuer must be an HTTPS URL");
  const response = await fetchFn(`${trimSlash(issuer)}/.well-known/openid-configuration`);
  if (!response.ok) throw new Error(`the provider's discovery document failed (${response.status})`);
  const doc = (await response.json()) as Record<string, unknown>;
  // OpenID Connect Discovery 1.0, section 4.3: the document must name the issuer asked for.
  if (typeof doc.issuer !== "string" || trimSlash(doc.issuer) !== trimSlash(issuer)) {
    throw new Error("the discovery document names another issuer");
  }
  const authorization = doc.authorization_endpoint;
  const token = doc.token_endpoint;
  if (typeof authorization !== "string" || !isSecureUrl(authorization)) {
    throw new Error("the provider has no HTTPS authorization endpoint");
  }
  if (typeof token !== "string" || !isSecureUrl(token)) {
    throw new Error("the provider has no HTTPS token endpoint");
  }
  return { issuer: doc.issuer, authorization_endpoint: authorization, token_endpoint: token };
}

/**
 * Starts a sign-in: keeps a fresh state and PKCE verifier for the callback and returns the URL
 * of the provider's authorization endpoint to send the browser to.
 */
export async function authorizationUrl(
  options: {
    clientId: string;
    scopes: string[];
    endpoints: ProviderEndpoints;
    redirectUri: string;
    returnTo: string;
  },
  env: Env = {},
): Promise<string> {
  const storage = storageOf(env);
  if (!storage) throw new Error("session storage is not available in this browser");
  const state = randomString(16);
  const verifier = randomString(32);
  const pending: Pending = {
    state,
    verifier,
    redirect_uri: options.redirectUri,
    return_to: options.returnTo,
    token_endpoint: options.endpoints.token_endpoint,
    client_id: options.clientId,
    at: (env.now ?? Date.now)(),
  };
  write(storage, PENDING_KEY, pending);
  const url = new URL(options.endpoints.authorization_endpoint);
  url.searchParams.set("response_type", "code");
  url.searchParams.set("client_id", options.clientId);
  url.searchParams.set("redirect_uri", options.redirectUri);
  url.searchParams.set("scope", options.scopes.join(" "));
  url.searchParams.set("state", state);
  url.searchParams.set("code_challenge", await codeChallenge(verifier));
  url.searchParams.set("code_challenge_method", "S256");
  return url.toString();
}

/** True when the query string is an authorization response (`code` or `error`, with `state`). */
export function isCallback(search: string): boolean {
  const params = new URLSearchParams(search);
  return params.has("state") && (params.has("code") || params.has("error"));
}

export type CallbackResult =
  | { kind: "signed_in"; returnTo: string }
  | { kind: "error"; message: string };

/**
 * Completes a sign-in from the provider's redirect: checks `state` against the pending request
 * (used once, whatever the outcome), then exchanges the code and the verifier for tokens.
 * The caller removes `code` and `state` from the address bar.
 */
export async function completeSignIn(
  search: string,
  options: { basePath: string },
  env: Env = {},
): Promise<CallbackResult> {
  const storage = storageOf(env);
  const now = env.now ?? Date.now;
  const params = new URLSearchParams(search);
  const pending = read<Pending>(storage, PENDING_KEY);
  remove(storage, PENDING_KEY);
  if (!pending) return { kind: "error", message: "no sign-in was in progress in this tab" };
  if (params.get("state") !== pending.state) {
    return { kind: "error", message: "the sign-in response does not match the request (state)" };
  }
  if (now() - pending.at > PENDING_TTL_MS) {
    return { kind: "error", message: "the sign-in took too long; try again" };
  }
  const error = params.get("error");
  if (error) {
    return { kind: "error", message: params.get("error_description") || error };
  }
  const code = params.get("code");
  if (!code) return { kind: "error", message: "the provider returned no code" };
  const body = new URLSearchParams({
    grant_type: "authorization_code",
    code,
    redirect_uri: pending.redirect_uri,
    client_id: pending.client_id,
    code_verifier: pending.verifier,
  });
  try {
    const tokens = await tokenRequest(pending.token_endpoint, body, env);
    write(storage, TOKEN_KEY, {
      ...tokens,
      token_endpoint: pending.token_endpoint,
      client_id: pending.client_id,
    } satisfies TokenSet);
  } catch (err) {
    return { kind: "error", message: (err as Error).message };
  }
  return { kind: "signed_in", returnTo: safeReturn(pending.return_to, options.basePath) };
}

/** Only a path inside the console: never another origin (`//host`, `https:`), never `..`. */
export function safeReturn(path: string, basePath: string): string {
  const root = `${trimSlash(basePath)}/`;
  if (typeof path !== "string" || !path.startsWith(root) || path.startsWith("//")) return root;
  if (path.includes("\\") || /(^|\/)\.\.(\/|$)/.test(path.split(/[?#]/)[0])) return root;
  return path;
}

async function tokenRequest(
  endpoint: string,
  body: URLSearchParams,
  env: Env,
): Promise<Pick<TokenSet, "access_token" | "expires_at" | "refresh_token">> {
  const fetchFn = env.fetch ?? fetch;
  const now = env.now ?? Date.now;
  const response = await fetchFn(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
    body: body.toString(),
  });
  let payload: Record<string, unknown> = {};
  try {
    payload = (await response.json()) as Record<string, unknown>;
  } catch {
    /* not JSON */
  }
  if (!response.ok) {
    const reason = payload.error_description || payload.error || response.status;
    throw new Error(`the provider refused the token request: ${String(reason)}`);
  }
  const access = payload.access_token;
  if (typeof access !== "string" || !access) throw new Error("the provider returned no access token");
  const type = payload.token_type;
  if (typeof type === "string" && type.toLowerCase() !== "bearer") {
    throw new Error(`unsupported token type ${type}`);
  }
  const seconds = Number(payload.expires_in); // some providers send it as a string
  const lifetime = seconds > 0 ? seconds : DEFAULT_LIFETIME_S;
  const refresh = typeof payload.refresh_token === "string" ? payload.refresh_token : undefined;
  return { access_token: access, expires_at: now() + lifetime * 1000, refresh_token: refresh };
}

/** A signed-in token set in this tab, expired or not. */
export function hasToken(env: Env = {}): boolean {
  return read<TokenSet>(storageOf(env), TOKEN_KEY) !== null;
}

export function clearTokens(env: Env = {}): void {
  const storage = storageOf(env);
  remove(storage, TOKEN_KEY);
  remove(storage, PENDING_KEY);
}

let refreshing: Promise<string> | null = null;

/**
 * The access token to send, refreshed when it is about to expire. Empty when there is none or
 * it expired without a way to refresh it; the token set is then dropped, the request goes
 * without it, and the 401 opens the sign-in again.
 */
export async function accessToken(env: Env = {}): Promise<string> {
  const storage = storageOf(env);
  const now = env.now ?? Date.now;
  const tokens = read<TokenSet>(storage, TOKEN_KEY);
  if (!tokens || typeof tokens.access_token !== "string") return "";
  if (now() < tokens.expires_at - SKEW_MS) return tokens.access_token;
  if (!tokens.refresh_token) {
    clearTokens(env);
    return "";
  }
  // One refresh at a time: the views load in parallel, and a rotated refresh token is single-use.
  if (!refreshing) {
    refreshing = refresh(tokens, storage, env).finally(() => {
      refreshing = null;
    });
  }
  return refreshing;
}

async function refresh(tokens: TokenSet, storage: KeyValue | null, env: Env): Promise<string> {
  const body = new URLSearchParams({
    grant_type: "refresh_token",
    refresh_token: tokens.refresh_token ?? "",
    client_id: tokens.client_id,
  });
  try {
    const fresh = await tokenRequest(tokens.token_endpoint, body, env);
    write(storage, TOKEN_KEY, {
      ...fresh,
      // A provider that does not rotate refresh tokens returns none: keep the one we have.
      refresh_token: fresh.refresh_token ?? tokens.refresh_token,
      token_endpoint: tokens.token_endpoint,
      client_id: tokens.client_id,
    } satisfies TokenSet);
    return fresh.access_token;
  } catch {
    clearTokens(env);
    return "";
  }
}
