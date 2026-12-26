import { FormEvent, useState } from "react";
import { getApiBase, login, setApiBase } from "./api";
import ambulanceArt from "./assets/ambulance.svg";

export function Login({ onSignedIn }: { onSignedIn: () => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setBusy(true);
    setError("");
    try {
      setApiBase(String(form.get("server")));
      await login(String(form.get("username")), String(form.get("password")));
      onSignedIn();
    } catch (err) {
      console.error(err);
      setError(err instanceof Error ? err.message : "Could not sign in");
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <section className="brand">
        <img src={ambulanceArt} alt="" />
        <h2>Every call, every ambulance, on one screen.</h2>
      </section>
      <form onSubmit={submit}>
        <h1>Emergency desk</h1>
        <label>
          Name
          <input name="username" autoComplete="username" autoFocus required />
        </label>
        <label>
          Password
          <input name="password" type="password" autoComplete="current-password" required />
        </label>
        <label>
          Server address
          <input name="server" type="url" defaultValue={getApiBase()} required />
        </label>
        {error && <p className="login-error" role="alert">{error}</p>}
        <button type="submit" disabled={busy}>{busy ? "Signing in" : "Sign in"}</button>
        <p>Accounts are created by your dispatch administrator.</p>
      </form>
    </main>
  );
}
