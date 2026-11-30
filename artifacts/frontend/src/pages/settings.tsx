import { useEffect, useMemo, useState, type KeyboardEvent, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { BellRing, Mail, Newspaper, Send, TrendingUp, X } from "lucide-react";
import {
  getGetMonitorStatusQueryKey, getGetNotificationSettingsQueryKey, useForgetMonitorCheck, useGetMonitorStatus,
  useGetNotificationSettings, useSendTestNotification, useUpdateNotificationSettings,
  type NotificationSettings, type NotificationSettingsInput, type NotificationTestInputKind,
} from "@workspace/api-client-react";
import { apiError } from "@/lib/account-links";
import { useToast } from "@/hooks/use-toast";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

const EMAIL_RE = /^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$/;
const HOURS = Array.from({ length: 24 }, (_, h) => h);

function hourLabel(h: number) {
  const suffix = h < 12 ? "AM" : "PM";
  return `${h % 12 === 0 ? 12 : h % 12}:00 ${suffix}`;
}

function when(iso: string | null | undefined) {
  if (!iso) return "—";
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z");
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function EmailList({ value, onChange, id }: { value: string[]; onChange: (v: string[]) => void; id: string }) {
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const add = () => {
    const parts = draft.split(/[\s,;]+/).map((p) => p.trim().toLowerCase()).filter(Boolean);
    if (!parts.length) return;
    const bad = parts.find((p) => !EMAIL_RE.test(p));
    if (bad) { setError(`"${bad}" is not a valid email address`); return; }
    onChange([...value, ...parts.filter((p) => !value.includes(p))]);
    setDraft(""); setError(null);
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); }
    if (e.key === "Backspace" && !draft && value.length) onChange(value.slice(0, -1));
  };
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {value.map((email) => (
          <span key={email} className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-3 py-1 text-sm text-foreground"
                data-testid={`chip-${id}-${email}`}>
            {email}
            <button type="button" aria-label={`Remove ${email}`} onClick={() => onChange(value.filter((v) => v !== email))}
                    className="rounded-full p-0.5 text-muted-foreground hover:text-foreground">
              <X className="h-3.5 w-3.5" />
            </button>
          </span>
        ))}
        {!value.length && <span className="text-sm text-muted-foreground">No recipients yet.</span>}
      </div>
      <div className="flex gap-2 max-w-md">
        <Input id={id} type="email" placeholder="name@example.com" value={draft} onChange={(e) => setDraft(e.target.value)}
               onKeyDown={onKey} onBlur={() => draft.trim() && add()} data-testid={`input-${id}`} />
        <Button type="button" variant="secondary" onClick={add} data-testid={`button-add-${id}`}>Add</Button>
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
    </div>
  );
}

function Section({ icon, title, description, enabled, onEnabled, children, testKind, onTest, testing, savedEmpty, dirty }: {
  icon: ReactNode; title: string; description: string; enabled: boolean; onEnabled: (v: boolean) => void;
  children: ReactNode; testKind: NotificationTestInputKind; onTest: (k: NotificationTestInputKind) => void;
  testing: boolean; savedEmpty: boolean; dirty: boolean;
}) {
  return (
    <section className="rounded-xl border border-border bg-card p-6 shadow-sm space-y-5">
      <div className="flex items-start gap-3">
        <div className="mt-0.5 text-primary">{icon}</div>
        <div className="space-y-1 flex-1">
          <h2 className="font-semibold">{title}</h2>
          <p className="text-sm text-muted-foreground">{description}</p>
        </div>
        <div className="flex items-center gap-2">
          <Label htmlFor={`switch-${testKind}`} className="text-sm text-muted-foreground">{enabled ? "On" : "Off"}</Label>
          <Switch id={`switch-${testKind}`} checked={enabled} onCheckedChange={onEnabled} data-testid={`switch-${testKind}`} />
        </div>
      </div>
      {children}
      <div>
        <Button type="button" variant="outline" size="sm" disabled={testing || savedEmpty} onClick={() => onTest(testKind)}
                data-testid={`button-test-${testKind}`}>
          <Send className="h-3.5 w-3.5 mr-2" />{testing ? "Sending..." : dirty ? "Save and send a test" : "Send a test now"}
        </Button>
        {savedEmpty && <span className="ml-3 text-xs text-muted-foreground">Add at least one address to send a test.</span>}
      </div>
    </section>
  );
}

function HourPicker({ value, onChange, id }: { value: number; onChange: (h: number) => void; id: string }) {
  return (
    <div className="flex items-center gap-3">
      <Label htmlFor={id} className="text-sm">Send daily at</Label>
      <Select value={String(value)} onValueChange={(v) => onChange(Number(v))}>
        <SelectTrigger id={id} className="w-36" data-testid={id}><SelectValue /></SelectTrigger>
        <SelectContent>{HOURS.map((h) => <SelectItem key={h} value={String(h)}>{hourLabel(h)}</SelectItem>)}</SelectContent>
      </Select>
      <span className="text-sm text-muted-foreground">Pacific time</span>
    </div>
  );
}

function toInput(s: NotificationSettings): NotificationSettingsInput {
  const { alert_emails, ingest_emails, trends_emails, alerts_enabled, ingest_enabled, trends_enabled, ingest_hour, trends_hour } = s;
  return { alert_emails, ingest_emails, trends_emails, alerts_enabled, ingest_enabled, trends_enabled, ingest_hour, trends_hour };
}

function StatusPanel() {
  const qc = useQueryClient();
  const { toast } = useToast();
  const { data } = useGetMonitorStatus({ query: { queryKey: getGetMonitorStatusQueryKey(), refetchInterval: 30_000 } });
  const forget = useForgetMonitorCheck({
    mutation: {
      onSuccess: () => { qc.invalidateQueries({ queryKey: getGetMonitorStatusQueryKey() }); toast({ title: "Check removed" }); },
      onError: (err) => toast({ title: apiError(err, "Couldn't remove the check"), variant: "destructive" }),
    },
  });
  const checks = data?.checks ?? [];
  const down = checks.filter((c) => c.status === "down");
  return (
    <section className="rounded-xl border border-border bg-card p-6 shadow-sm space-y-4">
      <div className="flex items-baseline justify-between gap-4">
        <h2 className="font-semibold">What is being watched</h2>
        <span className={`text-sm ${down.length ? "text-destructive font-semibold" : "text-muted-foreground"}`} data-testid="text-monitor-summary">
          {!checks.length ? "Waiting for the first check…" : down.length ? `${down.length} down` : `All ${checks.length} up`}
        </span>
      </div>
      <p className="text-sm text-muted-foreground">
        Checked every minute. An alert goes out after 3 failed checks in a row, and again when it recovers.
      </p>
      <div className="divide-y divide-border rounded-lg border border-border">
        {checks.map((c) => (
          <div key={c.name} className="flex items-center gap-3 px-4 py-2.5 text-sm" data-testid={`row-check-${c.name}`}>
            <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${c.status === "up" ? "bg-emerald-500" : c.status === "down" ? "bg-destructive" : "bg-amber-500"}`} />
            <span className="font-medium">{c.label}</span>
            <span className="truncate text-muted-foreground" title={c.detail ?? ""}>
              {c.status === "down" ? `down since ${when(c.down_since)} · ` : ""}{c.detail}
            </span>
            {c.name.startsWith("worker:") && c.status === "down" && (
              <Button variant="ghost" size="sm" className="ml-auto h-7 text-xs" disabled={forget.isPending}
                      onClick={() => forget.mutate({ name: c.name })} data-testid={`button-forget-${c.name}`}>
                Stop watching
              </Button>
            )}
          </div>
        ))}
      </div>
      {!!data?.recent_sends.length && (
        <div className="space-y-1.5">
          <h3 className="text-sm font-medium">Recent report emails</h3>
          {data.recent_sends.map((s) => (
            <p key={`${s.kind}-${s.slot}`} className="text-sm text-muted-foreground">
              {s.kind === "ingest" ? "Ingestion report" : "Trends debrief"} · {when(s.sent_at)} · {s.recipients} recipient{s.recipients === 1 ? "" : "s"}
              {s.error && <span className="text-destructive"> · failed: {s.error}</span>}
            </p>
          ))}
        </div>
      )}
    </section>
  );
}

export default function SettingsPage() {
  const qc = useQueryClient();
  const { toast } = useToast();
  const { data, isLoading } = useGetNotificationSettings();
  const [form, setForm] = useState<NotificationSettingsInput | null>(null);
  const [testing, setTesting] = useState<NotificationTestInputKind | null>(null);

  useEffect(() => { if (data) setForm(toInput(data)); }, [data]);
  const dirty = useMemo(() => !!data && !!form && JSON.stringify(toInput(data)) !== JSON.stringify(form), [data, form]);

  const save = useUpdateNotificationSettings({
    mutation: {
      onSuccess: (res) => { qc.setQueryData(getGetNotificationSettingsQueryKey(), res); toast({ title: "Settings saved" }); },
      onError: (err) => toast({ title: apiError(err, "Couldn't save — try again"), variant: "destructive" }),
    },
  });
  const test = useSendTestNotification({
    mutation: {
      onSuccess: (res) => toast({ title: `Test sent to ${res.sent_to.length} address${res.sent_to.length === 1 ? "" : "es"}` }),
      onError: (err) => toast({ title: apiError(err, "The test email could not be sent"), variant: "destructive" }),
      onSettled: () => setTesting(null),
    },
  });
  // Unsaved edits are saved first, so the test goes to the addresses shown on screen.
  const onTest = async (kind: NotificationTestInputKind) => {
    setTesting(kind);
    if (dirty && form) {
      try { await save.mutateAsync({ data: form }); } catch { setTesting(null); return; }
    }
    test.mutate({ data: { kind } });
  };

  if (isLoading || !form || !data) {
    return <div className="flex-1 p-8 text-sm text-muted-foreground">Loading settings…</div>;
  }
  const set = <K extends keyof NotificationSettingsInput>(k: K, v: NotificationSettingsInput[K]) => setForm({ ...form, [k]: v });

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-3xl px-6 py-8 space-y-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Settings</h1>
          <p className="text-sm text-muted-foreground">Who gets system alerts and the daily update emails.</p>
        </div>

        {!data.email_configured && (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-sm">
            Email sending is not configured on the server, so nothing will be delivered until it is.
          </div>
        )}

        <Section icon={<BellRing className="h-5 w-5" />} title="System down alerts"
                 description="Sent right away when a server, worker or core service stops responding, and again when it recovers."
                 enabled={form.alerts_enabled} onEnabled={(v) => set("alerts_enabled", v)}
                 testKind="alert" onTest={onTest} testing={testing === "alert"} savedEmpty={!form.alert_emails.length} dirty={dirty}>
          <EmailList id="alert-emails" value={form.alert_emails} onChange={(v) => set("alert_emails", v)} />
        </Section>

        <Section icon={<Newspaper className="h-5 w-5" />} title="Ingestion progress and system log"
                 description="Daily: assets finished, stage-by-stage progress, 2026 catch-up status, errors, stuck jobs, server health and outages from the last 24 hours."
                 enabled={form.ingest_enabled} onEnabled={(v) => set("ingest_enabled", v)}
                 testKind="ingest" onTest={onTest} testing={testing === "ingest"} savedEmpty={!form.ingest_emails.length} dirty={dirty}>
          <HourPicker id="select-ingest-hour" value={form.ingest_hour} onChange={(h) => set("ingest_hour", h)} />
          <EmailList id="ingest-emails" value={form.ingest_emails} onChange={(v) => set("ingest_emails", v)} />
        </Section>

        <Section icon={<TrendingUp className="h-5 w-5" />} title="Instagram trends debrief"
                 description="Daily: the top rising viral videos with links, view counts and matching library episodes, plus new viral videos found in the last 24 hours."
                 enabled={form.trends_enabled} onEnabled={(v) => set("trends_enabled", v)}
                 testKind="trends" onTest={onTest} testing={testing === "trends"} savedEmpty={!form.trends_emails.length} dirty={dirty}>
          <HourPicker id="select-trends-hour" value={form.trends_hour} onChange={(h) => set("trends_hour", h)} />
          <EmailList id="trends-emails" value={form.trends_emails} onChange={(v) => set("trends_emails", v)} />
        </Section>

        <StatusPanel />

        {data.updated_at && (
          <p className="text-xs text-muted-foreground flex items-center gap-1.5">
            <Mail className="h-3.5 w-3.5" /> Last changed {when(data.updated_at)}{data.updated_by ? ` by ${data.updated_by}` : ""}
          </p>
        )}
      </div>
      <div className={`sticky bottom-0 border-t border-border bg-background/95 backdrop-blur px-6 py-3 ${dirty ? "" : "hidden"}`}>
        <div className="mx-auto max-w-3xl flex items-center justify-end gap-3">
          <span className="text-sm text-muted-foreground mr-auto">You have unsaved changes.</span>
          <Button variant="ghost" onClick={() => setForm(toInput(data))} data-testid="button-discard">Discard</Button>
          <Button onClick={() => save.mutate({ data: form })} disabled={save.isPending} data-testid="button-save-settings">
            {save.isPending ? "Saving..." : "Save"}
          </Button>
        </div>
      </div>

    </div>
  );
}
