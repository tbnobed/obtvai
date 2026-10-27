# Invitation and password recovery rollout

This feature preserves the existing username/password session system. New account
data lives in additive tables created by the API's existing metadata startup.
There is no ALTER on the hot users table and no automatic conversion of accounts.

## Configuration

The API container needs SENDGRID_API_KEY with Mail Send permission and a verified
sender. MAIL_FROM defaults to alerts@obedtv.com; PUBLIC_APP_URL defaults to
https://ai.obtv.io. The public URL must use HTTPS and contain no query or fragment.
These variables are API-only in docker-compose.yml. Never print the resolved
Compose environment, credentials, action-link URLs, or email bodies.

The connected Replit SendGrid account rejected sender lookup during implementation.
Do not interpret configuration-presence status as verified delivery. The separately
hosted production API needs its own runtime credential configuration.

## Behavior

Admins assign existing users an email under Users, or issue invitations with
the intended role. Recipients choose their own username and password. Invitations
expire after 48 hours, password resets after one hour. Resending revokes old links.
Only SHA-256 token hashes are stored. Links carry tokens in fragments, not query
strings, to keep them out of server access logs. Click/open tracking is disabled.
Tokens activate only after SendGrid accepts the email; ambiguous failures are
not automatically retried. SendGrid acceptance is not proof of inbox delivery.

Password resets revoke all sessions and outstanding reset tokens. Changing an
email or administratively changing a password revokes reset tokens. Reset requests
return a generic message and send in a background task, with database-backed rate
limits that work across API replicas. Admin email assignments must be accurate:
they authorize that mailbox to recover the account.

## Tests / deployment

test_account_links.py uses actual PostgreSQL TEMP tables on a dedicated connection,
with search_path restricted to pg_temp, mocked mail, and connection invalidation.
It must never run against public tables or send a real email. Run with the API's
Python dependencies; tests create no production users.

Before production use, securely configure the API credential, deploy API/frontend
and the narrow Compose environment additions (preserve all other production
overrides), verify the sender, and send a test invitation to an authorized mailbox.
Verify acceptance, sign-in, reset, old-session revocation and link replay rejection.
Do not bulk-invite users as part of rollout.
