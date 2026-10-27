import { useEffect, useState } from "react";
import { stripHash, tokenFromHash } from "@/lib/account-links";

/**
 * Captures `#token=...` into React state exactly once (lazy initializer, so
 * StrictMode double-render and rerenders keep it), then removes the fragment
 * from the address bar with history.replaceState. Never persisted.
 */
export function useFragmentToken(): string | null {
  const [token] = useState<string | null>(() =>
    typeof window === "undefined" ? null : tokenFromHash(window.location.hash),
  );
  useEffect(() => {
    if (window.location.hash) {
      window.history.replaceState(window.history.state, "", stripHash(window.location.href));
    }
  }, []);
  return token;
}
