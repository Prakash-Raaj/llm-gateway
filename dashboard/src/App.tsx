import { useState } from "react";
import { clearKey, getKey } from "./api";
import { Dashboard } from "./Dashboard";
import { Keys } from "./Keys";
import { Login } from "./Login";
import { usePage } from "./page";

// Logged in = an admin key in sessionStorage; any 401 from the gateway clears it
export default function App() {
  const [loggedIn, setLoggedIn] = useState(() => getKey() !== null);
  const page = usePage();
  const logout = () => {
    clearKey();
    setLoggedIn(false);
  };
  if (!loggedIn) return <Login onLogin={() => setLoggedIn(true)} />;
  return (
    <main className="dashboard">
      <header>
        <h1>LLM Gateway</h1>
        <nav aria-label="Pages">
          <a href="#/" aria-current={page === "stats" ? "page" : undefined}>Stats</a>
          <a href="#/keys" aria-current={page === "keys" ? "page" : undefined}>API keys</a>
        </nav>
        <button className="secondary" onClick={logout}>Sign out</button>
      </header>
      {page === "keys" ? <Keys onLogout={logout} /> : <Dashboard onLogout={logout} />}
    </main>
  );
}