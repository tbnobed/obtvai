"""Transactional account email; credentials and action tokens never enter logs."""
from html import escape
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from .config import settings


def configured():
    url = urlsplit(settings.public_app_url)
    return bool(settings.sendgrid_api_key and settings.mail_from
                and url.scheme == "https" and url.netloc and not url.query and not url.fragment)


async def send_link(email: str, token: str, purpose: str):
    if not configured():
        raise HTTPException(503, "Account email is not configured. Contact your administrator.")
    invite = purpose == "invite"
    path = "/accept-invite" if invite else "/reset-password"
    url = settings.public_app_url.rstrip("/") + path + "#token=" + token
    title = "Your invitation to OBTV.AI" if invite else "Reset your OBTV.AI password"
    action = "Create your account" if invite else "Reset your password"
    instructions = ("Choose your own username and password. This invitation expires in 48 hours."
                    if invite else "This reset link expires in one hour. If you did not request it, ignore this email.")
    payload = {
        "personalizations": [{"to": [{"email": email}]}],
        "from": {"email": settings.mail_from, "name": "OBTV.AI"},
        "subject": title,
        "content": [
            {"type": "text/plain", "value": f"{title}\n\n{instructions}\n\n{action}: {url}\n\nThis link can only be used once."},
            {"type": "text/html", "value": f'<h1>{escape(title)}</h1><p>{escape(instructions)}</p><p><a href="{escape(url, quote=True)}">{action}</a></p><p>This link can only be used once.</p>'},
        ],
        # Do not send security tokens through tracking redirectors.
        "tracking_settings": {"click_tracking": {"enable": False, "enable_text": False},
                              "open_tracking": {"enable": False}},
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post("https://api.sendgrid.com/v3/mail/send",
                headers={"Authorization": f"Bearer {settings.sendgrid_api_key}"}, json=payload)
        if response.status_code != 202:
            raise HTTPException(503, "SendGrid did not accept the email. Check the sender and mail configuration.")
    except httpx.HTTPError:
        # Never retry ambiguous sends automatically; no provider body or token in errors.
        raise HTTPException(503, "Email delivery could not be confirmed. Ask an administrator to resend.") from None
