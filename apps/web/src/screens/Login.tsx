import { useState } from "react";
import { useHealth } from "../api/queries";
import { useSession } from "../api/session";
import { navigate } from "../lib/router";
import { Button } from "../components/ui/Button";
import { Field, Textarea } from "../components/ui/Input";
import { Notice, ProblemNotice } from "../components/ui/Notice";

const MINT_SNIPPET = `$env:PYTHONPATH = 'src'
@'
import os
import time
from research.api.auth import sign_hs256_token

print(sign_hs256_token(
    os.environ["RECURSION_API_JWT_SECRET"],
    {
        "iss": os.environ.get("RECURSION_API_JWT_ISSUER") or "https://idp.local/realms/recursion",
        "aud": os.environ.get("RECURSION_API_JWT_AUDIENCE") or "recursion-api",
        "sub": "dev-user",
        "name": "Dev User",
        "exp": int(time.time()) + 3600,
        "workspaces": [],
    },
))
'@ | uv run --locked python -`;

/**
 * Session gate. Production sign-in is a redirect through the local IdP
 * with a BFF session cookie (handoff §5, spec §5) — that flow is a named
 * integration gate. This dev build takes a bearer token minted for the
 * API's HS256 verifier, validates it against /api/v1/users/me, and
 * holds it in memory only: it is never written to web storage, and a
 * page reload signs you out.
 */
export function Login() {
  const { signIn, notice, clearNotice } = useSession();
  const health = useHealth();
  const [token, setToken] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    setError(null);
    clearNotice();
    try {
      await signIn(token);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="mx-auto grid min-h-dvh w-full max-w-xl content-center gap-6 px-4 py-10">
      <div>
        <h1 className="text-[29px] font-semibold tracking-tight">Recursion</h1>
        <p className="mt-1 text-muted">
          Compare retrieval configurations and inspect their evidence in a local development workspace.
        </p>
      </div>

      {health.data === false ? (
        <Notice tone="warning">
          The API server is unreachable. Start the API worker and check the development proxy port.
        </Notice>
      ) : null}
      {notice ? <Notice tone="warning">{notice}</Notice> : null}
      {error ? <ProblemNotice error={error} /> : null}

      <form
        className="grid gap-4 rounded-lg border border-line bg-panel p-5"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <Field
          label="Development bearer token"
          htmlFor="token"
          hint="Held in memory only — never stored in the browser. A reload signs you out."
        >
          <Textarea
            id="token"
            value={token}
            onChange={(event) => setToken(event.target.value)}
            placeholder="eyJhbGciOiJIUzI1NiIs…"
            rows={3}
            autoComplete="off"
            spellCheck={false}
            className="font-mono text-xs"
          />
        </Field>
        <Button type="submit" variant="primary" disabled={busy || token.trim() === ""}>
          {busy ? "Verifying…" : "Sign in"}
        </Button>
      </form>

      <details className="rounded-lg border border-line bg-panel p-5">
        <summary className="cursor-pointer text-sm font-medium">
          Mint a local development token
        </summary>
        <p className="mt-2 text-sm text-muted">
          The API verifies HS256 tokens with issuer{" "}
          <code className="font-mono text-xs">https://idp.local/realms/recursion</code>{" "}
          and audience <code className="font-mono text-xs">recursion-api</code>.
          Run this from the repository root with the same secret the API
          process was started with. Workspaces you create are granted to
          your token's subject automatically, so an empty{" "}
          <code className="font-mono text-xs">workspaces</code> claim is fine
          for local work.
        </p>
        <pre className="mt-3 overflow-x-auto rounded-md bg-raised p-3 font-mono text-[11px] leading-relaxed">
          {MINT_SNIPPET}
        </pre>
      </details>
    </main>
  );
}
