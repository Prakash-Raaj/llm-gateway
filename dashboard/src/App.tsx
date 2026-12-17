import { useState } from "react";
import { clearKey, getKey } from "./api";
import { Dashboard } from "./Dashboard";
import { Login } from "./Login";

// Logged in = an admin key in sessionStorage; any 401 from the gateway clears it
export default function App() {
  const [loggedIn, setLoggedIn] = useState(() => getKey() !== null);
  const logout = () => {
    clearKey();
    setLoggedIn(false);
  };
  return loggedIn ? <Dashboard onLogout={logout} /> : <Login onLogin={() => setLoggedIn(true)} />;
}
