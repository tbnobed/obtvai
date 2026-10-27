import { useCallback, useRef } from "react";
import { useLocation } from "wouter";
import { useLogoutAndReset } from "@/lib/auth";

/**
 * After an account-link success: end any current session (the existing helper
 * clears caches on settle, so an anonymous/invalid-session 401 is fine), then
 * show the sign-in screen. Never uses queryClient.clear().
 */
export function useSignOutThenLogin() {
  const logout = useLogoutAndReset();
  const [, navigate] = useLocation();
  const mutateRef = useRef(logout.mutateAsync);
  mutateRef.current = logout.mutateAsync;
  return useCallback(async () => {
    try { await mutateRef.current(); } catch { /* 401 when anonymous — settled handler already cleared */ }
    navigate("/", { replace: true });
  }, [navigate]);
}
