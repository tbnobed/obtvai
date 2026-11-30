"""Background loop: health checks every minute, daily reports at the configured Pacific hour."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
from datetime import datetime

from sqlalchemy import text

from ..config import settings
from . import logic, mailer
from .monitor import monitor
from .reports import REPORTS

CHECK_INTERVAL = 60


def watchdog_token() -> str:
    """Narrow credential for the off-Dell watchdog: it can read alert recipients only."""
    if not settings.internal_api_token:
        return ""
    return hmac.new(settings.internal_api_token.encode(), b"obtv-watchdog-recipients",
                    hashlib.sha256).hexdigest()


async def get_settings(db):
    from ..models import NotificationSettings
    s = await db.get(NotificationSettings, "default")
    if s is None:
        s = NotificationSettings(id="default", alert_emails=[], ingest_emails=[], trends_emails=[],
                                 alerts_enabled=True, ingest_enabled=True, trends_enabled=True,
                                 ingest_hour=7, trends_hour=8)
        db.add(s)
        await db.flush()
    return s


async def send_report(db, kind: str, to: list[str]):
    subject, body, html = await REPORTS[kind](db)
    await mailer.send(to, subject, body, html)


async def _reports_cycle(now: datetime):
    from ..database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        s = await get_settings(db)
        await db.commit()
        plan = [("ingest", s.ingest_enabled, list(s.ingest_emails or []), s.ingest_hour),
                ("trends", s.trends_enabled, list(s.trends_emails or []), s.trends_hour)]
        for kind, enabled, to, hour in plan:
            slot = logic.report_slot(now, hour)
            if not (enabled and to and slot):
                continue
            # Claim the slot first: a crash mid-send must not produce a second email.
            claimed = (await db.execute(text("""
                INSERT INTO notification_sends (kind, slot, sent_at, recipients)
                VALUES (:k, :s, :now, :n) ON CONFLICT DO NOTHING RETURNING kind
            """), {"k": kind, "s": slot, "now": now, "n": len(to)})).first()
            await db.commit()
            if not claimed:
                continue
            error = None
            try:
                await send_report(db, kind, to)
            except Exception as exc:
                await db.rollback()
                error = str(exc)[:500] or type(exc).__name__
                print(f"[notifications] {kind} report failed: {error}")
            await db.execute(text("UPDATE notification_sends SET error = :e, sent_at = :t WHERE kind = :k AND slot = :s"),
                             {"e": error, "t": datetime.utcnow(), "k": kind, "s": slot})
            await db.commit()


async def mark_today_sent_if_past(db, now: datetime):
    """After settings change, don't fire a report immediately for a slot whose hour already passed."""
    s = await get_settings(db)
    for kind, hour in (("ingest", s.ingest_hour), ("trends", s.trends_hour)):
        slot = logic.report_slot(now, hour)
        if slot:
            await db.execute(text("""
                INSERT INTO notification_sends (kind, slot, sent_at, recipients, error)
                VALUES (:k, :s, :now, 0, 'skipped: settings saved after send time')
                ON CONFLICT DO NOTHING
            """), {"k": kind, "s": slot, "now": now})


async def loop():
    await asyncio.sleep(45)  # let startup migrations and workers settle
    while True:
        started = asyncio.get_running_loop().time()
        try:
            await monitor.cycle()
        except Exception as exc:
            print(f"[monitor] cycle failed: {exc}")
        try:
            await _reports_cycle(datetime.utcnow())
        except Exception as exc:
            print(f"[notifications] report cycle failed: {exc}")
        elapsed = asyncio.get_running_loop().time() - started
        await asyncio.sleep(max(5, CHECK_INTERVAL - elapsed))
