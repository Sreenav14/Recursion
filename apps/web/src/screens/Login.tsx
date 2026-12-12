import { useRef, useState } from "react";
import { ArrowRight, FlaskConical, KeyRound } from "lucide-react";
import { DiscoveryArt } from "./DiscoveryArt";
import "./dashboard.css";
import { useHealth } from "../api/queries";
import { useSession } from "../api/session";
import { Button } from "../components/ui/Button";
import { Field, Input } from "../components/ui/Input";
import { Notice, ProblemNotice } from "../components/ui/Notice";
import { Link } from "../lib/router";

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
  const submitting = useRef(false);

  const submit = async () => {
    const candidate = token.trim();
    if (!candidate || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError(null);
    clearNotice();
    try {
      await signIn(candidate);
    } catch (err) {
      setError(err);
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };

  return (
    <main className="mx-auto grid min-h-dvh w-full max-w-5xl grid-cols-1 content-center px-4 py-10">
      <div className="sign-in-panel surface-card">
      <header className="sign-in-art">
        <p className="eyebrow">Local workspace</p>
        <h1 className="text-4xl font-bold tracking-tight">Recursion</h1>
        <p className="max-w-sm text-muted">
          Plan research, review evidence, and compare experiments in your workspace.
        </p>
        <DiscoveryArt />
      </header>
      <section className="grid min-w-0 content-center gap-5 p-5 sm:p-10">
      <div className="flex items-center gap-3">
        <span className="icon-tile"><KeyRound size={19} aria-hidden /></span>
        <h2 className="text-xl font-semibold tracking-tight">Access your workspace</h2>
      </div>
      {health.data === false || health.isError ? (
        <Notice tone="warning">
          <p className="font-medium">The local API is not ready</p>
          <p className="text-muted">Check that Recursion is running, then check the connection again.</p>
          <Button
            className="mt-2"
            disabled={health.isFetching}
            onClick={() => void health.refetch()}
          >
            {health.isFetching ? "Checking connection" : "Check connection"}
          </Button>
        </Notice>
      ) : null}
      {notice ? <Notice tone="warning">{notice}</Notice> : null}
      {error ? <ProblemNotice error={error} /> : null}

      <form
        className="grid gap-4"
        aria-busy={busy}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <Field
          label="Development bearer token"
          htmlFor="token"
          hint="Held in memory only. Reloading this page signs you out."
        >
          <Input
            id="token"
            value={token}
            onChange={(event) => {
              setToken(event.target.value);
              setError(null);
            }}
            type="password"
            readOnly={busy}
            autoComplete="off"
            spellCheck={false}
            placeholder="Paste your token"
            className="min-h-11"
          />
        </Field>
        <div className="grid gap-4">
          <Button type="submit" variant="primary" className="min-h-11" disabled={busy || token.trim() === ""}>
            Sign in <ArrowRight aria-hidden size={16} />
          </Button>
          <Link to="/sample" className="flex items-center justify-center gap-2 text-sm font-medium text-brand hover:underline">
            <FlaskConical size={16} aria-hidden /> View sample workspace
          </Link>
        </div>
      </form>
      {busy ? <p className="text-sm text-muted" role="status">Verifying your token</p> : null}

      <details className="min-w-0 break-words border-t border-line pt-4">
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
      </section>
      </div>
    </main>
  );
}
