import { Link } from "wouter";
import { COMPANY, LegalPage, LegalSection } from "@/components/legal/legal-page";

export default function PrivacyPage() {
  return (
    <LegalPage title="Privacy Policy">
      <LegalSection title="Overview">
        <p>
          This Privacy Policy explains how {COMPANY.legalName}, {COMPANY.entity} ("{COMPANY.brand}", "we", "us"),
          collects, uses and protects information when you use the {COMPANY.brand} AI media server at{" "}
          {COMPANY.site.replace("https://", "")} and related services, including our SMS text messaging program. The
          server is self-hosted in our home lab.
        </p>
      </LegalSection>

      <LegalSection title="Information we collect">
        <ul>
          <li><strong>Account information:</strong> your name, email address and password when you are invited to or create an account.</li>
          <li><strong>Mobile phone number:</strong> when you choose to receive text messages from us.</li>
          <li><strong>Usage information:</strong> sign-in activity, pages and features you use, and technical data such as browser type, device and IP address.</li>
          <li><strong>Content you provide:</strong> searches, projects and other material you create while using the service.</li>
        </ul>
      </LegalSection>

      <LegalSection title="How we use your information">
        <ul>
          <li>To provide, operate, secure and maintain the service.</li>
          <li>To verify your identity, including sending one-time passcodes (OTP).</li>
          <li>To send alerts when a server goes down or comes back online, and notices about planned maintenance.</li>
          <li>To respond to your questions and support requests.</li>
          <li>To comply with legal obligations and protect against fraud or misuse.</li>
        </ul>
      </LegalSection>

      <LegalSection title="SMS text messaging">
        <p>
          If you opt in to text messages, we use your mobile number only to send the messages described in our{" "}
          <Link href="/sms-terms">SMS Terms &amp; Conditions</Link>: one-time passcodes, server down and
          back-online alerts, and maintenance notices. You can opt out at any time by replying <strong>STOP</strong>. Reply <strong>HELP</strong> for help.
        </p>
        <p>
          <strong>
            No mobile information will be shared with third parties or affiliates for marketing or promotional
            purposes. Text messaging originator opt-in data and consent will not be shared with any third parties.
          </strong>{" "}
          This does not include the service providers that deliver our messages on our behalf (such as messaging
          platforms and wireless carriers), which use the information only to deliver the messages.
        </p>
      </LegalSection>

      <LegalSection title="How we share information">
        <p>We do not sell your personal information. We share information only:</p>
        <ul>
          <li>With service providers that host, operate or support the service on our behalf, under confidentiality obligations.</li>
          <li>When required by law, subpoena or other legal process, or to protect the rights, property or safety of {COMPANY.brand}, our users or others.</li>
        </ul>
      </LegalSection>

      <LegalSection title="Data retention and security">
        <p>
          We keep personal information only as long as needed for the purposes described here or as required by law.
          We use reasonable administrative, technical and physical safeguards to protect it, but no method of
          transmission or storage is completely secure.
        </p>
      </LegalSection>

      <LegalSection title="Your choices and rights">
        <ul>
          <li>You can stop text messages at any time by replying STOP.</li>
          <li>You can ask to access, correct or delete your personal information by emailing <a href={`mailto:${COMPANY.email}`}>{COMPANY.email}</a>.</li>
          <li>California residents may have additional rights under the California Consumer Privacy Act, including the right to know, delete and correct personal information and not to be discriminated against for exercising these rights.</li>
        </ul>
      </LegalSection>

      <LegalSection title="Children's privacy">
        <p>Our service is not directed to children under 13, and we do not knowingly collect their personal information.</p>
      </LegalSection>

      <LegalSection title="Changes to this policy">
        <p>We may update this Privacy Policy from time to time. We will post the updated version on this page with a new effective date.</p>
      </LegalSection>
    </LegalPage>
  );
}
