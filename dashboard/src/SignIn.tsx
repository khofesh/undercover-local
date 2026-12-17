import { useState, type SyntheticEvent } from "react";
import { api, type SignedInHandler } from "./api";

export function SignIn({
  onSignedIn,
}: Readonly<{ onSignedIn: (handler: SignedInHandler) => void }>) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(undefined);
    setBusy(true);
    api
      .signIn(email, password)
      .then(onSignedIn)
      .catch((reason: unknown) => {
        setError(String(reason).replace(/^Error:\s*/, ""));
      })
      .finally(() => {
        setBusy(false);
      });
  };

  return (
    <main className="signin-shell">
      <section className="signin-panel panel">
        <p className="brand">UnderCover</p>
        <p className="tagline">Claims desk</p>
        <h1>Sign in</h1>
        <p className="muted">
          Use your UnderCover email address and the shared handler password.
          There is no sign-up.
        </p>
        <form onSubmit={submit} className="signin-form">
          <label>
            Email
            <input
              type="email"
              name="email"
              autoComplete="username"
              required
              value={email}
              onChange={(event) => {
                setEmail(event.target.value);
              }}
            />
          </label>
          <label>
            Password
            <input
              type="password"
              name="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(event) => {
                setPassword(event.target.value);
              }}
            />
          </label>
          <button type="submit" disabled={busy}>
            {busy ? "Signing in" : "Sign in"}
          </button>
          {error && <p className="alert">{error}</p>}
        </form>
      </section>
    </main>
  );
}
