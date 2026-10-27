import { useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { useInspectInvite, useAcceptInvite } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/hooks/use-toast";
import { useFragmentToken } from "@/hooks/use-fragment-token";
import { useSignOutThenLogin } from "@/hooks/use-sign-out-then-login";
import { AuthShell, FieldError, FormAlert } from "@/components/account/auth-shell";
import { PASSWORD_MIN, apiError, passwordError, usernameError } from "@/lib/account-links";

const ROLE_LABEL: Record<string, string> = { admin: "Admin", user: "User", viewer: "View only" };

export default function AcceptInvitePage() {
  const token = useFragmentToken();
  const signOutThenLogin = useSignOutThenLogin();
  const { toast } = useToast();
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const inspect = useInspectInvite({ mutation: { retry: false } });
  const inspectRef = useRef(inspect.mutate);
  inspectRef.current = inspect.mutate;
  const inspectedFor = useRef<string | null>(null);
  useEffect(() => {
    if (token && inspectedFor.current !== token) {
      inspectedFor.current = token;
      inspectRef.current({ data: { token } });
    }
  }, [token]);

  const accept = useAcceptInvite({
    mutation: {
      retry: false,
      onSuccess: () => {
        toast({ title: "Account created", description: "Sign in with your new username and password." });
        void signOutThenLogin();
      },
      onError: (err) => setError(apiError(err, "Couldn't create the account — the invitation may have expired.")),
    },
  });

  const footer = <Link href="/" className="underline-offset-4 hover:underline hover:text-foreground" data-testid="link-back-login">Back to sign in</Link>;

  if (!token) {
    return <AuthShell title="Invitation link missing" footer={footer}>
      <FormAlert testId="text-invite-missing">Open the full link from your invitation email, or ask your admin to resend it.</FormAlert>
    </AuthShell>;
  }
  if (inspect.isPending || inspect.isIdle) {
    return <AuthShell title="Checking your invitation…" footer={footer}>
      <div className="space-y-3" data-testid="status-invite-loading">
        <Skeleton className="h-4 w-2/3" /><Skeleton className="h-9 w-full" /><Skeleton className="h-9 w-full" />
      </div>
    </AuthShell>;
  }
  if (inspect.isError || !inspect.data) {
    return <AuthShell title="This invitation can't be used" footer={footer}>
      <FormAlert testId="text-invite-invalid">{apiError(inspect.error, "This invitation is invalid, expired or already used. Ask your admin to resend it.")}</FormAlert>
    </AuthShell>;
  }

  const info = inspect.data;
  const uErr = usernameError(username.trim());
  const pErr = passwordError(password, confirm);

  return (
    <AuthShell
      title="Set up your OBTV account"
      subtitle={<>Invited as <span className="font-medium text-foreground" data-testid="text-invite-email">{info.email}</span> · <span data-testid="text-invite-role">{ROLE_LABEL[info.role] ?? info.role}</span> · expires {new Date(info.expires_at).toLocaleString()}</>}
      footer={footer}
    >
      <form className="space-y-4" onSubmit={(e) => {
        e.preventDefault(); setTouched(true); setError(null);
        if (uErr || pErr) return;
        accept.mutate({ data: { token, username: username.trim(), password, display_name: displayName.trim() || null } });
      }}>
        <div className="space-y-2">
          <Label htmlFor="invite-username">Username</Label>
          <Input id="invite-username" autoComplete="username" autoFocus value={username}
            onChange={(e) => setUsername(e.target.value)} data-testid="input-invite-username" />
          <FieldError id="invite-username">{touched && uErr}</FieldError>
        </div>
        <div className="space-y-2">
          <Label htmlFor="invite-display">Display name <span className="text-muted-foreground">(optional)</span></Label>
          <Input id="invite-display" autoComplete="name" value={displayName}
            onChange={(e) => setDisplayName(e.target.value)} data-testid="input-invite-display-name" />
        </div>
        <div className="space-y-2">
          <Label htmlFor="invite-password">Password</Label>
          <Input id="invite-password" type="password" autoComplete="new-password" value={password} placeholder={`At least ${PASSWORD_MIN} characters`}
            onChange={(e) => setPassword(e.target.value)} data-testid="input-invite-password" />
        </div>
        <div className="space-y-2">
          <Label htmlFor="invite-confirm">Confirm password</Label>
          <Input id="invite-confirm" type="password" autoComplete="new-password" value={confirm}
            onChange={(e) => setConfirm(e.target.value)} data-testid="input-invite-confirm" />
          <FieldError id="invite-password">{touched && pErr}</FieldError>
        </div>
        {error && <FormAlert testId="text-invite-error">{error}</FormAlert>}
        <Button type="submit" className="w-full" disabled={accept.isPending} data-testid="button-invite-submit">
          {accept.isPending ? "Creating account…" : "Create account"}
        </Button>
      </form>
    </AuthShell>
  );
}
