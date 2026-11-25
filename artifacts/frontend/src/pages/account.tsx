import { useEffect, useState } from "react";
import { Link } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import { MessageSquareText } from "lucide-react";
import { getGetSmsConsentQueryKey, useGetSmsConsent, useSetSmsConsent } from "@workspace/api-client-react";
import { useAuth } from "@/lib/auth";
import { apiError } from "@/lib/account-links";
import { useToast } from "@/hooks/use-toast";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

function displayPhone(e164: string | null | undefined): string {
  const d = (e164 ?? "").replace(/\D/g, "").replace(/^1(?=\d{10}$)/, "");
  return d.length === 10 ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : e164 ?? "";
}

function SmsSection() {
  const { toast } = useToast();
  const qc = useQueryClient();
  const { data, isLoading } = useGetSmsConsent();
  const [phone, setPhone] = useState("");
  const [agree, setAgree] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (data) { setPhone(displayPhone(data.phone)); setAgree(data.opted_in); }
  }, [data]);

  const save = useSetSmsConsent({
    mutation: {
      onSuccess: (res) => {
        qc.setQueryData(getGetSmsConsentQueryKey(), res);
        setError(null);
        toast({ title: res.opted_in ? "Text messages turned on" : "Text messages turned off" });
      },
      onError: (err) => setError(apiError(err, "Couldn't save — try again")),
    },
  });

  const optedIn = !!data?.opted_in;
  const dirty = !!data && (agree !== optedIn || phone.replace(/\D/g, "").slice(-10) !== (data.phone ?? "").replace(/\D/g, "").slice(-10));

  return (
    <section className="rounded-xl border border-border bg-card p-6 shadow-sm space-y-5">
      <div className="flex items-start gap-3">
        <MessageSquareText className="h-5 w-5 text-primary mt-0.5" />
        <div className="space-y-1">
          <h2 className="font-semibold">Text message alerts</h2>
          <p className="text-sm text-muted-foreground">
            Get one-time passcodes, service updates and downtime notices by text.
          </p>
        </div>
        <span className={`ml-auto shrink-0 rounded-full px-2.5 py-0.5 text-xs font-semibold ${optedIn ? "bg-emerald-500/15 text-emerald-500" : "bg-muted text-muted-foreground"}`}
              data-testid="text-sms-status">
          {isLoading ? "…" : optedIn ? "On" : "Off"}
        </span>
      </div>

      <form className="space-y-4" onSubmit={(e) => {
        e.preventDefault(); setError(null);
        save.mutate({ data: { phone, opted_in: agree } });
      }}>
        <div className="space-y-2 max-w-xs">
          <Label htmlFor="sms-phone">Mobile number</Label>
          <Input id="sms-phone" type="tel" inputMode="tel" autoComplete="tel" placeholder="(555) 555-5555"
                 value={phone} onChange={(e) => setPhone(e.target.value)} data-testid="input-sms-phone" />
        </div>

        <div className="flex items-start gap-3 rounded-lg border border-border bg-background/50 p-4">
          <Checkbox id="sms-consent" checked={agree} onCheckedChange={(v) => setAgree(v === true)} className="mt-0.5"
                    data-testid="checkbox-sms-consent" />
          <Label htmlFor="sms-consent" className="text-sm font-normal leading-relaxed text-muted-foreground cursor-pointer">
            {data?.consent_text ?? "…"}{" "}
            See our <Link href="/sms-terms" className="text-primary underline-offset-4 hover:underline">SMS Terms</Link> and{" "}
            <Link href="/privacy" className="text-primary underline-offset-4 hover:underline">Privacy Policy</Link>.
          </Label>
        </div>

        {error && <p className="text-sm text-destructive" data-testid="text-sms-error">{error}</p>}

        <div className="flex items-center gap-3">
          <Button type="submit" disabled={save.isPending || !dirty || phone.replace(/\D/g, "").length < 10}
                  data-testid="button-sms-save">
            {save.isPending ? "Saving..." : "Save"}
          </Button>
          {optedIn && data?.consented_at && (
            <span className="text-xs text-muted-foreground">
              Agreed {new Date(data.consented_at).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}
            </span>
          )}
        </div>
      </form>
    </section>
  );
}

export default function AccountPage() {
  const { user } = useAuth();
  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-3xl px-6 py-8 space-y-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Account</h1>
          <p className="text-sm text-muted-foreground">{user?.display_name || user?.username}</p>
        </div>
        <SmsSection />
      </div>
    </div>
  );
}
