"use client";

// The credential and data loading. A 401 from any view opens the sign-in form; saving a
// credential bumps `version`, and every view reloads.
//
// Two ways to sign in: through the identity provider (DEC-99, lib/auth.ts), offered when the
// server publishes a console client ID, or by pasting an API key or token, as before.

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { ApiError, BASE_PATH, DEMO, getCredential, setCredential, signInOptions } from "./api";
import { authorizationUrl, clearTokens, completeSignIn, discover, hasToken, isCallback } from "./auth";

interface Session {
  version: number;
  needsAuth: boolean;
  hasCredential: boolean;
  requireAuth: () => void;
  dismissAuth: () => void;
  signIn: (credential: string) => void;
  signOut: () => void;
  /** The server offers sign-in through its identity provider. */
  canSignInWithProvider: boolean;
  /** Sends the browser to the provider; comes back to the console root. */
  signInWithProvider: () => Promise<void>;
  /** Why the last sign-in through the provider failed, if it did. */
  providerError: string | null;
  /** A callback from the provider is being completed. */
  completing: boolean;
}

const Context = createContext<Session | null>(null);

/** The redirect URI to register at the provider: the console's root, on this origin. */
export function redirectUri(): string {
  return `${window.location.origin}${BASE_PATH.replace(/\/+$/, "")}/`;
}

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [version, setVersion] = useState(0);
  const [needsAuth, setNeedsAuth] = useState(false);
  const [hasCredential, setHasCredential] = useState(false);
  const [provider, setProvider] = useState<Awaited<ReturnType<typeof signInOptions>>>(null);
  const [providerError, setProviderError] = useState<string | null>(null);
  const [completing, setCompleting] = useState(false);

  useEffect(() => setHasCredential(Boolean(getCredential()) || hasToken()), [version]);

  // Whether the server offers sign-in through its provider; a failure just hides the button.
  useEffect(() => {
    if (DEMO) return;
    signInOptions()
      .then(setProvider)
      .catch(() => setProvider(null));
  }, []);

  // Back from the provider: complete the sign-in once, then take `code` and `state` out of the
  // address bar so they are neither bookmarked nor sent in a Referer.
  useEffect(() => {
    const atRedirect = `${window.location.origin}${window.location.pathname}` === redirectUri();
    if (DEMO || !atRedirect || !isCallback(window.location.search)) return;
    const search = window.location.search;
    window.history.replaceState(window.history.state, "", window.location.pathname);
    setCompleting(true);
    completeSignIn(search, { basePath: BASE_PATH })
      .then((result) => {
        if (result.kind === "error") {
          setProviderError(result.message);
          setNeedsAuth(true);
          return;
        }
        setCredential(""); // the provider's token replaces a pasted credential
        setProviderError(null);
        setNeedsAuth(false);
        if (result.returnTo !== window.location.pathname) window.location.replace(result.returnTo);
        else setVersion((v) => v + 1);
      })
      .finally(() => setCompleting(false));
  }, []);

  const requireAuth = useCallback(() => setNeedsAuth(true), []);
  const dismissAuth = useCallback(() => setNeedsAuth(false), []);
  const signIn = useCallback((credential: string) => {
    clearTokens(); // a pasted credential replaces a sign-in through the provider
    setCredential(credential.trim());
    setNeedsAuth(false);
    setVersion((v) => v + 1);
  }, []);
  const signOut = useCallback(() => {
    // This tab forgets the token; the session at the provider stays (second slice of DEC-99).
    clearTokens();
    setCredential("");
    setVersion((v) => v + 1);
    setNeedsAuth(true);
  }, []);
  const signInWithProvider = useCallback(async () => {
    if (!provider) return;
    setProviderError(null);
    try {
      const endpoints = await discover(provider.issuer);
      const url = await authorizationUrl({
        clientId: provider.clientId,
        scopes: provider.scopes,
        endpoints,
        redirectUri: redirectUri(),
        returnTo: window.location.pathname + window.location.search,
      });
      window.location.assign(url);
    } catch (err) {
      setProviderError((err as Error).message);
    }
  }, [provider]);

  return (
    <Context.Provider
      value={{
        version,
        needsAuth,
        hasCredential,
        requireAuth,
        dismissAuth,
        signIn,
        signOut,
        canSignInWithProvider: provider !== null,
        signInWithProvider,
        providerError,
        completing,
      }}
    >
      {children}
    </Context.Provider>
  );
}

export function useSession(): Session {
  const value = useContext(Context);
  if (!value) throw new Error("useSession outside SessionProvider");
  return value;
}

export interface Loaded<T> {
  data: T | null;
  error: ApiError | Error | null;
  loading: boolean;
  reload: () => void;
}

export function useLoad<T>(load: () => Promise<T>, key: string = ""): Loaded<T> {
  const { version, requireAuth } = useSession();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    load()
      .then((value) => alive && setData(value))
      .catch((err: Error) => {
        if (!alive) return;
        if (err instanceof ApiError && err.status === 401) requireAuth();
        setError(err);
      })
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
    // `load` changes identity on every render; `key` names what it loads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, version, tick, requireAuth]);

  return { data, error, loading, reload: () => setTick((t) => t + 1) };
}
