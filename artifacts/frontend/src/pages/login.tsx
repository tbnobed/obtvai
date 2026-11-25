import { useState } from "react";
import { Link } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import { useLogin, getGetCurrentUserQueryKey } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ThemeToggle } from "@/components/theme-toggle";
import logoUrl from "@assets/obtv.ai_1783921425806.png";

export default function Login() {
  const queryClient = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);

  const login = useLogin({
    mutation: {
      onSuccess: (user) => {
        // Drop caches from a previous user, but NEVER via queryClient.clear():
        // clear() destroys the active current-user query entry (and the
        // in-flight login mutation), orphaning the auth gate's subscription —
        // in production builds the gate then never re-renders and the login
        // button appears to do nothing. Remove everything else, then update
        // the live current-user entry so its subscribers are notified.
        const userKey = getGetCurrentUserQueryKey();
        queryClient.removeQueries({
          predicate: (q) => q.queryKey[0] !== userKey[0],
        });
        queryClient.setQueryData(userKey, user);
      },
      onError: (err: unknown) => {
        const status = (err as { status?: number })?.status;
        setError(status === 401 ? "Invalid username or password" : "Login failed — try again");
      },
    },
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    login.mutate({ data: { username: username.trim(), password } });
  };

  return (
    <div className="relative min-h-[100dvh] flex flex-col items-center justify-center gap-10 bg-background text-foreground app-ambient">
      <div className="absolute top-4 right-4">
        <ThemeToggle showLabels />
      </div>
      <span className="logo-plate logo-plate-lg" data-theme-exception="brand-logo"><img src={logoUrl} alt="OBTV.AI" className="h-36 w-auto logo-alive" /></span>
      <div className="w-full max-w-sm p-8 rounded-lg border border-border bg-card space-y-6">
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="username">Username</Label>
            <Input
              id="username"
              autoFocus
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              data-testid="input-username"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              data-testid="input-password"
            />
          </div>
          {error && (
            <p className="text-sm text-destructive" data-testid="text-login-error">{error}</p>
          )}
          <Button
            type="submit"
            className="w-full"
            disabled={login.isPending || !username.trim() || !password}
            data-testid="button-login"
          >
            {login.isPending ? "Signing in..." : "Sign in"}
          </Button>
        </form>
        <div className="text-center">
          <Link href="/forgot-password" className="text-sm text-muted-foreground underline-offset-4 hover:underline hover:text-foreground" data-testid="link-forgot-password">
            Forgot password?
          </Link>
        </div>
        <div className="flex justify-center gap-4 text-xs text-muted-foreground">
          <Link href="/privacy" className="underline-offset-4 hover:underline hover:text-foreground">Privacy Policy</Link>
          <Link href="/sms-terms" className="underline-offset-4 hover:underline hover:text-foreground">SMS Terms</Link>
        </div>
      </div>
    </div>
  );
}
