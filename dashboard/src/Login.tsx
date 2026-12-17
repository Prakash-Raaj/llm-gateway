import { useState, type FormEvent } from "react";
import { checkKey, setKey } from "./api";

// Paste the gateway's ADMIN_API_KEY; it is checked against /admin/me before it is stored
export function Login({ onLogin }: { onLogin: () => void }) {
  const [key, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (await checkKey(key)) {
        setKey(key);
        onLogin();
      } else {
        setError("That key was rejected. Use ADMIN_API_KEY from the gateway's .env.");
      }
    } catch {
      setError("Can't reach the gateway. Is it running on localhost:8000?");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <form onSubmit={submit}>
        <h1>LLM Gateway</h1>
        <p className="muted">Admin dashboard</p>
        <label htmlFor="key">Admin key</label>
        <input id="key" type="password" value={key} autoFocus autoComplete="current-password"
               onChange={(e) => setValue(e.target.value)} />
        {error && <p className="error" role="alert">{error}</p>}
        <button type="submit" disabled={busy || !key}>{busy ? "Checking…" : "Sign in"}</button>
      </form>
    </main>
  );
}
