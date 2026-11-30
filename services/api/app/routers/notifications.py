"""Admin settings for down alerts and the two daily report emails."""
from __future__ import annotations

import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_admin
from ..database import get_db
from ..models import MonitorCheck, NotificationSend
from ..notifications import logic, mailer
from ..notifications.monitor import monitor, render_alert
from ..notifications.runner import get_settings, mark_today_sent_if_past, send_report, watchdog_token
from ..schemas import (
    MonitorCheckOut, MonitorStatusOut, NotificationSendOut, NotificationSettingsIn,
    NotificationSettingsOut, NotificationTestIn, NotificationTestOut,
)

router = APIRouter(prefix="/settings/notifications", tags=["settings"])


def _out(s) -> NotificationSettingsOut:
    return NotificationSettingsOut(
        alert_emails=s.alert_emails or [], ingest_emails=s.ingest_emails or [],
        trends_emails=s.trends_emails or [], alerts_enabled=s.alerts_enabled,
        ingest_enabled=s.ingest_enabled, trends_enabled=s.trends_enabled,
        ingest_hour=s.ingest_hour, trends_hour=s.trends_hour,
        email_configured=mailer.configured(), updated_at=s.updated_at, updated_by=s.updated_by,
    )


@router.get("", response_model=NotificationSettingsOut)
async def get_notification_settings(request: Request, db: AsyncSession = Depends(get_db)):
    require_admin(request)
    s = await get_settings(db)
    await db.commit()
    return _out(s)


@router.put("", response_model=NotificationSettingsOut)
async def update_notification_settings(body: NotificationSettingsIn, request: Request,
                                       db: AsyncSession = Depends(get_db)):
    user = require_admin(request)
    try:
        lists = {k: logic.clean_emails(getattr(body, k))
                 for k in ("alert_emails", "ingest_emails", "trends_emails")}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    s = await get_settings(db)
    for k, v in lists.items():
        setattr(s, k, v)
    for k in ("alerts_enabled", "ingest_enabled", "trends_enabled", "ingest_hour", "trends_hour"):
        setattr(s, k, getattr(body, k))
    s.updated_at, s.updated_by = datetime.utcnow(), user.username
    await mark_today_sent_if_past(db, datetime.utcnow())
    await db.commit()
    monitor.recipients, monitor.enabled = list(s.alert_emails), bool(s.alerts_enabled)
    return _out(s)


@router.post("/test", response_model=NotificationTestOut)
async def send_test_notification(body: NotificationTestIn, request: Request,
                                 db: AsyncSession = Depends(get_db)):
    require_admin(request)
    s = await get_settings(db)
    to = {"alert": s.alert_emails, "ingest": s.ingest_emails, "trends": s.trends_emails}[body.kind] or []
    if not to:
        raise HTTPException(status_code=422, detail="Add at least one address and save first")
    try:
        if body.kind == "alert":
            now = datetime.utcnow()
            down = [(n, st) for n, st in monitor.states.items() if st.status == "down"]
            subject, text_body, html = render_alert([], monitor.states, monitor.labels, now)
            state = ("Currently down: " + ", ".join(monitor.labels.get(n, n) for n, _ in down)) if down \
                else f"All {len(monitor.states)} checks are up."
            subject = "OBTV alert test"
            text_body = f"This is a test of OBTV down alerts. {state}\n\n" + text_body
            html = f"<p style=\"font-family:sans-serif\">This is a test of OBTV down alerts. {state}</p>" + html
            await mailer.send(to, subject, text_body, html)
        else:
            await send_report(db, body.kind, to)
    except mailer.MailError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return NotificationTestOut(sent_to=to)


@router.get("/status", response_model=MonitorStatusOut)
async def get_monitor_status(request: Request, db: AsyncSession = Depends(get_db)):
    require_admin(request)
    checks = (await db.execute(select(MonitorCheck).order_by(MonitorCheck.label))).scalars().all()
    sends = (await db.execute(select(NotificationSend).where(NotificationSend.recipients > 0)
                              .order_by(NotificationSend.sent_at.desc()).limit(10))).scalars().all()
    return MonitorStatusOut(
        checks=[MonitorCheckOut(name=c.name, label=c.label, status=c.status, detail=c.detail,
                                last_checked_at=c.last_checked_at, last_ok_at=c.last_ok_at,
                                down_since=c.down_since) for c in checks],
        recent_sends=[NotificationSendOut(kind=x.kind, slot=x.slot, sent_at=x.sent_at,
                                          recipients=x.recipients, error=x.error) for x in sends],
    )


@router.delete("/checks/{name}", status_code=204)
async def forget_monitor_check(name: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Stop watching a retired worker. It is re-learned if it answers again."""
    require_admin(request)
    if not name.startswith("worker:"):
        raise HTTPException(status_code=422, detail="Only worker checks can be removed")
    await db.execute(text("DELETE FROM monitor_checks WHERE name = :n"), {"n": name})
    await db.commit()
    monitor.forget(name)


watchdog_router = APIRouter(prefix="/watchdog", tags=["settings"])


@watchdog_router.get("/recipients", include_in_schema=False)
async def watchdog_recipients(request: Request, db: AsyncSession = Depends(get_db)):
    """For the off-Dell watchdog only (path is public; the narrow token is checked here)."""
    expected = watchdog_token()
    given = request.headers.get("x-watchdog-token", "")
    if not expected or not secrets.compare_digest(given, expected):
        raise HTTPException(status_code=401, detail="Not authenticated")
    s = await get_settings(db)
    await db.commit()
    return {"alert_emails": s.alert_emails if s.alerts_enabled else []}
