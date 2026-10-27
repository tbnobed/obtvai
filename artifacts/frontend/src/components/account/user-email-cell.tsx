import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useSetUserEmail, getListUserEmailsQueryKey } from "@workspace/api-client-react";
import type { UserEmail } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useToast } from "@/hooks/use-toast";
import { apiError, isValidEmail } from "@/lib/account-links";
import { AlertTriangle, Check, Pencil, X } from "lucide-react";

export function UserEmailCell({ userId, username, email, loading }: { userId: string; username: string; email: string | null; loading: boolean }) {
  const qc = useQueryClient();
  const { toast } = useToast();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const save = useSetUserEmail({ mutation: { retry: false,
    onSuccess: (res) => {
      qc.setQueryData<UserEmail[]>(getListUserEmailsQueryKey(), (old) => {
        const rest = (old ?? []).filter((r) => r.user_id !== res.user_id);
        return [...rest, res];
      });
      setEditing(false);
      toast({ title: res.email ? "Email saved" : "Email removed" });
    },
    onError: (err) => toast({ title: "Couldn't save email", description: apiError(err), variant: "destructive" }),
  } });

  if (loading) return <span className="text-muted-foreground">…</span>;

  if (editing) {
    const trimmed = draft.trim();
    const ok = trimmed === "" || isValidEmail(trimmed);
    return (
      <form className="flex items-center gap-1" onSubmit={(e) => { e.preventDefault(); if (ok) save.mutate({ id: userId, data: { email: trimmed || null } }); }}>
        <Input autoFocus type="email" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="name@example.org"
          className="h-8 w-56" aria-invalid={!ok} onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
          data-testid={`input-email-${username}`} />
        <Button type="submit" size="sm" variant="ghost" disabled={!ok || save.isPending} data-testid={`button-save-email-${username}`}><Check className="h-4 w-4" /></Button>
        <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(false)} data-testid={`button-cancel-email-${username}`}><X className="h-4 w-4" /></Button>
      </form>
    );
  }

  return (
    <div className="flex items-center gap-1.5 group">
      {email ? (
        <span className="truncate max-w-[14rem]" data-testid={`text-email-${username}`}>{email}</span>
      ) : (
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="inline-flex items-center gap-1 text-xs text-destructive" data-testid={`warning-missing-email-${username}`}>
              <AlertTriangle className="h-3.5 w-3.5" />No email
            </span>
          </TooltipTrigger>
          <TooltipContent className="max-w-xs">Password recovery needs an email on file. Without one, this person can't reset a forgotten password themselves — an admin must do it.</TooltipContent>
        </Tooltip>
      )}
      <Button size="sm" variant="ghost" className="h-7 px-2 opacity-60 group-hover:opacity-100"
        onClick={() => { setDraft(email ?? ""); setEditing(true); }} data-testid={`button-edit-email-${username}`}>
        <Pencil className="h-3.5 w-3.5" />
      </Button>
    </div>
  );
}
