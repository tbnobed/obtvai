import { Link } from "wouter";
import { COMPANY, LegalPage, LegalSection } from "@/components/legal/legal-page";

export default function SmsTermsPage() {
  return (
    <LegalPage title="SMS Terms & Conditions">
      <LegalSection title="Program description">
        <p>
          <strong>{COMPANY.brand} Alerts</strong> is a text messaging program operated by {COMPANY.legalName},{" "}
          {COMPANY.entity} that runs the self-hosted {COMPANY.brand} AI media server in its home lab. Messages go only
          to {COMPANY.brand} account holders who opt in. When you opt in, you may receive:
        </p>
        <ul>
          <li>One-time passcodes (OTP) to verify your identity and sign in.</li>
          <li>Alerts when an {COMPANY.brand} server stops responding or comes back online.</li>
          <li>Notices about planned maintenance and other service updates.</li>
        </ul>
        <p>No marketing or promotional messages are sent.</p>
      </LegalSection>

      <LegalSection title="Example messages">
        <ul>
          <li>"OBTV: Your sign-in code is 482913. It expires in 10 minutes. Reply STOP to opt out, HELP for help."</li>
          <li>"OBTV alert: Server media-gpu-01 stopped responding at 9:42 PM. We're looking into it. Reply STOP to opt out."</li>
          <li>"OBTV alert: Server media-gpu-01 is back online. Reply STOP to opt out."</li>
        </ul>
      </LegalSection>

      <LegalSection title="How you opt in">
        <p>Opt-in happens only inside the {COMPANY.brand} web app at {COMPANY.site.replace("https://", "")}:</p>
        <ol className="list-decimal pl-5 space-y-1.5">
          <li>Sign in to your {COMPANY.brand} account.</li>
          <li>Open the <strong>Account</strong> page and find the <strong>Text message alerts</strong> section.</li>
          <li>Enter your mobile number.</li>
          <li>Check the consent box (it is never pre-checked) and click <strong>Save</strong>.</li>
        </ol>
        <p>
          We record the date and time you agreed. Consent is not a condition of purchase or of using the service. The
          opt-in form looks like this:
        </p>
        <div className="rounded-xl border border-border bg-card p-5 space-y-4 text-sm" aria-label="Opt-in form example">
          <div>
            <p className="font-semibold text-foreground">Text message alerts</p>
            <p>Get one-time passcodes, service updates and downtime notices by text.</p>
          </div>
          <div className="space-y-1.5 max-w-xs">
            <p className="font-medium text-foreground">Mobile number</p>
            <div className="rounded-md border border-border bg-background px-3 py-2">(555) 555-5555</div>
          </div>
          <div className="flex items-start gap-3 rounded-lg border border-border bg-background/50 p-4">
            <span className="mt-0.5 h-4 w-4 shrink-0 rounded-sm border border-primary" aria-hidden />
            <p className="leading-relaxed">
              By checking this box, I agree to receive text messages from {COMPANY.brand} at the number provided,
              including one-time passcodes, service updates and downtime notices. Message frequency varies. Message
              and data rates may apply. Reply STOP to opt out or HELP for help. See our SMS Terms and Privacy Policy.
            </p>
          </div>
          <span className="inline-block rounded-md bg-primary px-4 py-2 font-medium text-primary-foreground">Save</span>
        </div>
      </LegalSection>

      <LegalSection title="Message frequency">
        <p>Message frequency varies.</p>
      </LegalSection>

      <LegalSection title="Cost">
        <p><strong>Message and data rates may apply.</strong> {COMPANY.brand} does not charge for text messages, but your wireless carrier's standard rates apply.</p>
      </LegalSection>

      <LegalSection title="How to opt out">
        <p>
          You can cancel at any time. Reply <strong>STOP</strong> to any message (or STOPALL, UNSUBSCRIBE, CANCEL, END or
          QUIT). We will send one final message confirming you have been unsubscribed, and you will receive no further
          messages unless you opt in again.
        </p>
      </LegalSection>

      <LegalSection title="Help">
        <p>
          Reply <strong>HELP</strong> to any message for help, or email{" "}
          <a href={`mailto:${COMPANY.email}`}>{COMPANY.email}</a>.
        </p>
      </LegalSection>

      <LegalSection title="Carrier disclaimer">
        <p>
          Wireless carriers are not liable for delayed or undelivered messages. Delivery depends on your carrier and
          device and is not guaranteed.
        </p>
      </LegalSection>

      <LegalSection title="Privacy">
        <p>
          We use your mobile number only for this program. No mobile information will be shared with third parties
          or affiliates for marketing or promotional purposes. See our <Link href="/privacy">Privacy Policy</Link> for
          details.
        </p>
      </LegalSection>

      <LegalSection title="Changes">
        <p>We may change these terms at any time. Changes are posted on this page with a new effective date.</p>
      </LegalSection>
    </LegalPage>
  );
}
