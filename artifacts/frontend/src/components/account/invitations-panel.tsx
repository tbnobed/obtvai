import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useListInvitations, useCreateInvitation, useResendInvitation, useRevokeInvitation, useGetMailStatus,
  getListInvitationsQueryKey, getGetMailStatusQueryKey,
} from "@workspace/api-client-react";
import type { Invitation } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { useToast } from "@/hooks/use-toast";
import { apiError, invitationActions, isValidEmail } from "@/lib/account-links";
import { Mail, MailWarning, RotateCw, Send, Ban, RefreshCw } from "lucide-react";

type Role = "admin" | "user" | "viewer";
const ROLE_LABEL: Record<string, string> = { admin: "Admin", user: "User", viewer: "View only" };

const STATUS_STYLE: Record<string, string> = {
  pending: "bg-primary/10 text-primary border-primary/30",
  active: "bg-primary/10 text-primary border-primary/30",
  used: "bg-muted text-muted-foreground border-border",
  revoked: "bg-muted text-muted-foreground border-border line-through",
  expired: "bg-muted text-muted-foreground border-border",
  failed: "bg-destructive/10 text-destructive border-destructive/40",
};

export function MailStatusBanner() {
  const q = useGetMailStatus({ query: { queryKey: getGetMailStatusQueryKey(), retry: false } });
  if (q.isLoading) return <Skeleton className="h-14 w-full" />;
  if (q.isError) {
    return <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive flex items-center justify-between gap-3" data-testid="status-mail-error">
      <span>Couldn't load mail configuration. {apiError(q.error, "")}</span>
      <Button size="sm" variant="outline" onClick={() => q.refetch()} data-testid="button-retry-mail-status"><RefreshCw className="h-3.5 w-3.5 mr-1.5" />Retry</Button>
    </div>;
  }
  const s = q.data!;
  return (
    <div className={`rounded-lg border px-4 py-3 text-sm flex items-start gap-3 ${s.configured ? "border-border bg-card" : "border-destructive/30 bg-destructive/5"}`} data-testid="status-mail">
      {s.configured ? <Mail className="h-4 w-4 mt-0.5 text-primary shrink-0" /> : <MailWarning className="h-4 w-4 mt-0.5 text-destructive shrink-0" />}
      <div className="space-y-0.5">
        <div className="font-medium" data-testid="text-mail-configured">
          {s.configured ? "Outbound email is configured" : "Outbound email is not configured"}
        </div>
        <div className="text-muted-foreground">
          {s.configured
            ? <>Sender <span className="font-mono text-foreground" data-testid="text-mail-sender">{s.sender}</span>{s.app_url && <> · links point to <span className="font-mono text-foreground" data-testid="text-mail-app-url">{s.app_url}</span></>}. Configuration only — delivery to each inbox isn't confirmed here.</>
            : "Invitations and password-reset emails can't be sent until mail is set up on the server."}
        </div>
      </div>
    </div>
  );
}

export function InvitationsPanel() {
  const { toast } = useToast();
  const qc = useQueryClient();
  const list = useListInvitations({ query: { queryKey: getListInvitationsQueryKey(), retry: false } });
  const invalidate = () => qc.invalidateQueries({ queryKey: getListInvitationsQueryKey() });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("user");
  const [formError, setFormError] = useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<Invitation | null>(null);

  const create = useCreateInvitation({ mutation: { retry: false,
    onSuccess: (inv) => {
      invalidate(); setEmail(""); setRole("user");
      toast({ title: "Invitation queued", description: `Status for ${inv.email}: ${inv.status}.` });
    },
    onError: (err) => { invalidate(); setFormError(apiError(err, "Couldn't create the invitation")); },
  } });
  const resend = useResendInvitation({ mutation: { retry: false,
    onSuccess: (inv) => { invalidate(); toast({ title: "Invitation resent", description: `A fresh link was issued to ${inv.email}; the old one no longer works.` }); },
    onError: (err) => { invalidate(); toast({ title: "Couldn't resend", description: apiError(err), variant: "destructive" }); },
  } });
  const revoke = useRevokeInvitation({ mutation: { retry: false,
    onSuccess: () => { invalidate(); setRevokeTarget(null); toast({ title: "Invitation revoked" }); },
    onError: (err) => toast({ title: "Couldn't revoke", description: apiError(err), variant: "destructive" }),
  } });

  const invites = list.data ?? [];

  return (
    <section className="space-y-4" data-testid="section-invitations">
      <div>
        <h2 className="text-lg font-semibold">Invitations</h2>
        <p className="text-sm text-muted-foreground">Invite someone by email. They pick their own username and password from the link; it can be used once.</p>
      </div>

      <form
        className="rounded-lg border border-border bg-card p-4 flex flex-col md:flex-row md:items-end gap-3"
        onSubmit={(e) => { e.preventDefault(); setFormError(null); create.mutate({ data: { email: email.trim(), role } }); }}
      >
        <div className="flex-1 space-y-1.5">
          <Label htmlFor="invite-email">Email</Label>
          <Input id="invite-email" type="email" value={email} placeholder="name@example.org"
            onChange={(e) => setEmail(e.target.value)} data-testid="input-invite-email" />
        </div>
        <div className="space-y-1.5 md:w-44">
          <Label>Role</Label>
          <Select value={role} onValueChange={(v) => setRole(v as Role)}>
            <SelectTrigger data-testid="select-invite-role"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="admin">Admin</SelectItem>
              <SelectItem value="user">User</SelectItem>
              <SelectItem value="viewer">View only</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <Button type="submit" disabled={create.isPending || !isValidEmail(email)} data-testid="button-send-invite">
          <Send className="h-4 w-4 mr-2" />{create.isPending ? "Sending…" : "Send invite"}
        </Button>
      </form>
      {formError && <p className="text-sm text-destructive" role="alert" data-testid="text-invite-form-error">{formError}</p>}

      {list.isLoading ? (
        <div className="space-y-2" data-testid="status-invitations-loading">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-11 w-full" />)}</div>
      ) : list.isError ? (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive flex items-center justify-between" data-testid="status-invitations-error">
          <span>{apiError(list.error, "Couldn't load invitations")}</span>
          <Button size="sm" variant="outline" onClick={() => list.refetch()} data-testid="button-retry-invitations">Retry</Button>
        </div>
      ) : invites.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground" data-testid="status-invitations-empty">
          No invitations yet. Sent invites and their status show up here.
        </div>
      ) : (
        <div className="rounded-lg border border-border overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-muted-foreground">
              <tr>
                <th className="text-left px-4 py-2 font-medium">Email</th>
                <th className="text-left px-4 py-2 font-medium">Role</th>
                <th className="text-left px-4 py-2 font-medium">Status</th>
                <th className="text-left px-4 py-2 font-medium">Sent</th>
                <th className="text-left px-4 py-2 font-medium">Expires</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody>
              {invites.map((inv) => {
                const a = invitationActions(inv.status);
                const busy = (resend.isPending && resend.variables?.id === inv.id);
                return (
                  <tr key={inv.id} className="border-t border-border" data-testid={`row-invitation-${inv.id}`}>
                    <td className="px-4 py-3 font-medium">{inv.email}</td>
                    <td className="px-4 py-3">{ROLE_LABEL[inv.role] ?? inv.role}</td>
                    <td className="px-4 py-3">
                      <span className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-medium capitalize ${STATUS_STYLE[inv.status] ?? STATUS_STYLE.used}`} data-testid={`status-invitation-${inv.id}`}>{inv.status}</span>
                    </td>
                    <td className="px-4 py-3 text-muted-foreground">{new Date(inv.created_at).toLocaleString()}</td>
                    <td className="px-4 py-3 text-muted-foreground">{new Date(inv.expires_at).toLocaleString()}</td>
                    <td className="px-4 py-3">
                      <div className="flex justify-end gap-1">
                        <Button variant="ghost" size="sm" disabled={!a.canResend || busy}
                          onClick={() => resend.mutate({ id: inv.id })} data-testid={`button-resend-invitation-${inv.id}`}>
                          <RotateCw className={`h-4 w-4 mr-1 ${busy ? "animate-spin" : ""}`} />Resend
                        </Button>
                        <Button variant="ghost" size="sm" className="text-destructive" disabled={!a.canRevoke}
                          onClick={() => setRevokeTarget(inv)} data-testid={`button-revoke-invitation-${inv.id}`}>
                          <Ban className="h-4 w-4 mr-1" />Revoke
                        </Button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <AlertDialog open={!!revokeTarget} onOpenChange={(o) => !o && setRevokeTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Revoke invitation for {revokeTarget?.email}?</AlertDialogTitle>
            <AlertDialogDescription>The link in their email stops working immediately. You can invite them again later.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="button-cancel-revoke">Keep</AlertDialogCancel>
            <AlertDialogAction disabled={revoke.isPending}
              onClick={(e) => { e.preventDefault(); if (revokeTarget) revoke.mutate({ id: revokeTarget.id }); }}
              data-testid="button-confirm-revoke">
              {revoke.isPending ? "Revoking…" : "Revoke"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
