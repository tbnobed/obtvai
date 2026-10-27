import { useState } from "react";
import { Link } from "wouter";
import { useForgotPassword } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { AuthShell, FormAlert } from "@/components/account/auth-shell";
import { apiError, isValidEmail } from "@/lib/account-links";

const GENERIC = "If an account uses that email, a reset link is on its way. Check your inbox (and spam) — the link expires soon.";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const forgot = useForgotPassword({
    mutation: {
      retry: false,
      // Always the same message regardless of the server's wording — no account enumeration.
      onSuccess: () => setSent(true),
      onError: (err) => setError(apiError(err, "Couldn't send the request — try again")),
    },
  });

  return (
    <AuthShell
      title="Forgot your password?"
      subtitle="Enter the email on your account and we'll send a link to choose a new password."
      footer={<Link href="/" className="underline-offset-4 hover:underline hover:text-foreground" data-testid="link-back-login">Back to sign in</Link>}
    >
      {sent ? (
        <FormAlert tone="info" testId="text-forgot-sent">{GENERIC}</FormAlert>
      ) : (
        <form
          className="space-y-4"
          onSubmit={(e) => { e.preventDefault(); setError(null); forgot.mutate({ data: { email: email.trim() } }); }}
        >
          <div className="space-y-2">
            <Label htmlFor="forgot-email">Email</Label>
            <Input id="forgot-email" type="email" autoComplete="email" autoFocus value={email}
              onChange={(e) => setEmail(e.target.value)} data-testid="input-forgot-email" />
          </div>
          {error && <FormAlert testId="text-forgot-error">{error}</FormAlert>}
          <Button type="submit" className="w-full" disabled={forgot.isPending || !isValidEmail(email)} data-testid="button-forgot-submit">
            {forgot.isPending ? "Sending…" : "Send reset link"}
          </Button>
        </form>
      )}
    </AuthShell>
  );
}
