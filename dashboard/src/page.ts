import { useEffect, useState } from "react";

// Pages live in the URL hash (#/keys), so reload and the back button keep you where you were
export type Page = "stats" | "keys";

export const pageFromHash = (hash: string): Page => (hash === "#/keys" ? "keys" : "stats");

export function usePage(): Page {
  const [page, setPage] = useState(() => pageFromHash(location.hash));
  useEffect(() => {
    const onChange = () => setPage(pageFromHash(location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return page;
}