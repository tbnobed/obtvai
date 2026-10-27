import { Link } from "wouter";
import { ThemeToggle } from "@/components/theme-toggle";
import logoUrl from "@assets/obtv.ai_1783921425806.png";

export function AuthShell({ title, subtitle, children, footer }: {
  title: string;
  subtitle?: React.ReactNode;
  children: React.ReactNode;
  footer?: React.ReactNode;
}) {
  return (
    <div className="relative min-h-[100dvh] flex flex-col items-center justify-center gap-8 px-4 py-12 bg-background text-foreground app-ambient">
      <div className="absolute top-4 right-4"><ThemeToggle showLabels /></div>
      <Link href="/" className="logo-plate" data-theme-exception="brand-logo" data-testid="link-home-logo">
        <img src={logoUrl} alt="OBTV.AI" className="h-20 w-auto" />
      </Link>
      <div className="w-full max-w-md rounded-lg border border-border bg-card text-card-foreground shadow-sm">
        <div className="px-8 pt-7 pb-2 space-y-1.5">
          <h1 className="text-xl font-semibold tracking-tight" data-testid="text-auth-title">{title}</h1>
          {subtitle && <div className="text-sm text-muted-foreground leading-relaxed">{subtitle}</div>}
        </div>
        <div className="px-8 pb-8 pt-4">{children}</div>
      </div>
      {footer && <div className="text-sm text-muted-foreground">{footer}</div>}
    </div>
  );
}

export function FieldError({ id, children }: { id: string; children: React.ReactNode }) {
  if (!children) return null;
  return <p className="text-xs text-destructive" data-testid={`error-${id}`}>{children}</p>;
}

export function FormAlert({ tone = "error", children, testId }: { tone?: "error" | "info"; children: React.ReactNode; testId: string }) {
  const cls = tone === "error"
    ? "border-destructive/40 bg-destructive/10 text-destructive"
    : "border-primary/30 bg-primary/10 text-foreground";
  return <div role={tone === "error" ? "alert" : "status"} className={`rounded-md border px-3 py-2.5 text-sm ${cls}`} data-testid={testId}>{children}</div>;
}
