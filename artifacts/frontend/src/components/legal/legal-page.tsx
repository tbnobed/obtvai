import type { ReactNode } from "react";
import { Link } from "wouter";

export const COMPANY = {
  legalName: "OBTV",
  entity: "a sole proprietorship",
  brand: "OBTV",
  email: "admin@obedtv.com",
  address: "2442 Michelle Dr., Tustin, CA 92780",
  site: "https://ai.obtv.io",
  effective: "November 25, 2026",
};

export function LegalSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold text-foreground">{title}</h2>
      <div className="space-y-3 text-[15px] leading-relaxed text-muted-foreground [&_strong]:text-foreground [&_ul]:list-disc [&_ul]:pl-5 [&_ul]:space-y-1.5 [&_a]:text-primary [&_a]:underline-offset-4 hover:[&_a]:underline">
        {children}
      </div>
    </section>
  );
}

/** Public, sign-in-free document page (privacy policy, SMS terms). */
export function LegalPage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="min-h-screen bg-background">
      <header className="border-b border-border">
        <div className="mx-auto max-w-3xl px-6 py-5 flex items-center justify-between gap-4">
          <Link href="/" className="font-bold tracking-tight text-foreground">{COMPANY.brand}</Link>
          <nav className="flex gap-5 text-sm text-muted-foreground">
            <Link href="/privacy" className="hover:text-foreground">Privacy Policy</Link>
            <Link href="/sms-terms" className="hover:text-foreground">SMS Terms</Link>
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-3xl px-6 py-10 space-y-8">
        <div className="space-y-2">
          <h1 className="text-3xl font-bold tracking-tight text-foreground">{title}</h1>
          <p className="text-sm text-muted-foreground">Effective date: {COMPANY.effective}</p>
        </div>
        {children}
        <LegalSection title="Contact us">
          <p>
            {COMPANY.legalName} ({COMPANY.entity})<br />
            {COMPANY.address}<br />
            Email: <a href={`mailto:${COMPANY.email}`}>{COMPANY.email}</a><br />
            Website: <a href={COMPANY.site}>{COMPANY.site.replace("https://", "")}</a>
          </p>
        </LegalSection>
      </main>
      <footer className="border-t border-border">
        <div className="mx-auto max-w-3xl px-6 py-6 text-xs text-muted-foreground">
          © {new Date().getFullYear()} {COMPANY.legalName}. All rights reserved.
        </div>
      </footer>
    </div>
  );
}
