"""SendGrid delivery for alerts and reports. One personalization per
recipient so team members do not see each other's addresses."""
from __future__ import annotations

import httpx

from ..config import settings


class MailError(RuntimeError):
    pass


def configured() -> bool:
    return bool(settings.sendgrid_api_key and settings.mail_from)


async def send(to: list[str], subject: str, text: str, html: str) -> None:
    if not to:
        return
    if not configured():
        raise MailError("Email is not configured on the server (SENDGRID_API_KEY / MAIL_FROM)")
    payload = {
        "personalizations": [{"to": [{"email": e}]} for e in to],
        "from": {"email": settings.mail_from, "name": "OBTV.AI"},
        "subject": subject[:200],
        "content": [{"type": "text/plain", "value": text}, {"type": "text/html", "value": html}],
        "tracking_settings": {"click_tracking": {"enable": False, "enable_text": False},
                              "open_tracking": {"enable": False}},
    }
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post("https://api.sendgrid.com/v3/mail/send",
                                  headers={"Authorization": f"Bearer {settings.sendgrid_api_key}"},
                                  json=payload)
    except httpx.HTTPError as exc:
        raise MailError(f"SendGrid unreachable: {type(exc).__name__}") from None
    if r.status_code != 202:
        # Provider bodies can echo request details; keep only the status.
        raise MailError(f"SendGrid rejected the email (HTTP {r.status_code})")
