import { useState } from "react";
import { Link } from "wouter";
import { useResetPassword } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useToast } from "@/hooks/use-toast";
import { useFragmentToken } from "@/hooks/use-fragment-token";
import { useSignOutThenLogin } from "@/hooks/use-sign-out-then-login";
import { AuthShell, FieldError, FormAlert } from "@/components/account/auth-shell";
import { PASSWORD_MIN, apiError, passwordError } from "@/lib/account-links";

export default function ResetPasswordPage() {
  const token = useFragmentToken();
  const signOutThenLogin = useSignOutThenLogin();
  const { toast } = useToast();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reset = useResetPassword({
    mutation: {
      retry: false,
      onSuccess: () => {
        toast({ title: "Password updated", description: "Sign in with your new password." });
        void signOutThenLogin();
      },
      onError: (err) => setError(apiError(err, "This reset link is invalid, expired or already used.")),
    },
  });

  const pwErr = passwordError(password, confirm);
  const footer = <Link href="/forgot-password" className="underline-offset-4 hover:underline hover:text-foreground" data-testid="link-request-new">Request a new link</Link>;

  if (!token) {
    return (
      <AuthShell title="Reset link missing" footer={footer}>
        <FormAlert testId="text-reset-missing">This page needs the full link from your email. Open the link again, or request a new one.</FormAlert>
      </AuthShell>
    );
  }

  return (
    <AuthShell title="Choose a new password" subtitle={`At least ${PASSWORD_MIN} characters. Signing in elsewhere will end other sessions.`} footer={footer}>
      <form className="space-y-4" onSubmit={(e) => {
        e.preventDefault(); setTouched(true); setError(null);
        if (!pwErr) reset.mutate({ data: { token, password } });
      }}>
        <div className="space-y-2">
          <Label htmlFor="reset-new">New password</Label>
          <Input id="reset-new" type="password" autoComplete="new-password" autoFocus value={password}
            onChange={(e) => setPassword(e.target.value)} data-testid="input-reset-new" />
        </div>
        <div className="space-y-2">
          <Label htmlFor="reset-confirm">Confirm password</Label>
          <Input id="reset-confirm" type="password" autoComplete="new-password" value={confirm}
            onChange={(e) => setConfirm(e.target.value)} onBlur={() => setTouched(true)} data-testid="input-reset-confirm" />
          <FieldError id="reset-password">{touched && pwErr}</FieldError>
        </div>
        {error && <FormAlert testId="text-reset-error">{error}</FormAlert>}
        <Button type="submit" className="w-full" disabled={reset.isPending} data-testid="button-reset-submit">
          {reset.isPending ? "Saving…" : "Set new password"}
        </Button>
      </form>
    </AuthShell>
  );
}
