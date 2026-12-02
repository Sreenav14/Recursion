import { useQueryClient } from "@tanstack/react-query";
import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
} from "react";
import type { UserView } from "../lib/types";
import { clearIdempotencyKeys } from "../lib/idempotency";
import { ApiClient } from "./client";

/**
 * Session gate (handoff §6, spec §5): the dev build authenticates with a
 * bearer token against the API's HS256 verifier contract. The token is
 * held in memory only — never localStorage, never a URL. Production
 * replaces this with the BFF's opaque HttpOnly session cookie; the
 * client interface does not change.
 *
 * On sign-out or a 401, all cached scoped resources are cleared so no
 * data can leak across sessions or workspaces.
 */
interface Session {
  token: string | null;
  client: ApiClient;
  /** Validate a candidate token against /api/v1/users/me, then adopt it. */
  signIn: (token: string) => Promise<UserView>;
  signOut: () => void;
  expire: (rejectedToken: string | null) => void;
  /** One-shot message for the login screen, e.g. "session expired". */
  notice: string | null;
  clearNotice: () => void;
}

const SessionContext = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [token, setToken] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const tokenRef = useRef<string | null>(null);

  const signOut = useCallback(() => {
    tokenRef.current = null;
    setToken(null);
    queryClient.clear();
    clearIdempotencyKeys();
  }, [queryClient]);

  const expire = useCallback((rejectedToken: string | null) => {
    if (rejectedToken !== null && tokenRef.current === rejectedToken) {
      setNotice("Your session expired or the token was rejected. Sign in again.");
      signOut();
    }
  }, [signOut]);

  const client = useMemo(
    () => new ApiClient(token, () => expire(token)),
    [token, expire],
  );

  const signIn = useCallback(async (candidate: string) => {
    const probe = new ApiClient(candidate.trim());
    const user = await probe.me();
    tokenRef.current = candidate.trim();
    setToken(candidate.trim());
    setNotice(null);
    return user;
  }, []);

  const value = useMemo<Session>(
    () => ({
      token,
      client,
      signIn,
      signOut,
      expire,
      notice,
      clearNotice: () => setNotice(null),
    }),
    [token, client, signIn, signOut, expire, notice],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession must be used inside SessionProvider");
  return session;
}
