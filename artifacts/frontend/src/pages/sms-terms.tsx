import { Link } from "wouter";
import { COMPANY, LegalPage, LegalSection } from "@/components/legal/legal-page";

export default function SmsTermsPage() {
  return (
    <LegalPage title="SMS Terms & Conditions">
      <LegalSection title="Program description">
        <p>
          <strong>{COMPANY.brand} Alerts</strong> is a text messaging program operated by {COMPANY.legalName} When you opt
          in, you may receive:
        </p>
        <ul>
          <li>One-time passcodes (OTP) to verify your identity and sign in.</li>
          <li>Updates about your account and the {COMPANY.brand} service.</li>
          <li>Notices about planned maintenance and service downtime.</li>
        </ul>
      </LegalSection>

      <LegalSection title="How you opt in">
        <p>
          You opt in by entering your mobile phone number and checking the consent checkbox on our web form. Consent
          is not a condition of purchase or of using the service. Example consent language:
        </p>
        <p className="rounded-lg border border-border bg-card px-4 py-3 text-foreground">
          "By checking this box, I agree to receive text messages from {COMPANY.brand} at the number provided, including
          one-time passcodes, service updates and downtime notices. Message frequency varies. Message and data rates
          may apply. Reply STOP to opt out or HELP for help."
        </p>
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
