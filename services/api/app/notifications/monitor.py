"""System health checks and down / recovery emails.

Runs inside the API every minute. State lives in memory first (so a database
outage can still be detected and emailed with the last known recipients) and
is written through to monitor_checks / monitor_events when Postgres is up.
The Dell cannot report its own total outage; the GPU-server watchdog covers
that case from outside.
"""
from __future__ import annotations

import asyncio
import os
import shutil
from datetime import datetime
from html import escape

import httpx
from sqlalchemy import text

from ..config import settings
from . import logic, mailer
from .logic import CheckState

DISK_MIN_FREE = 0.05


async def _timed(coro, seconds: float = 10.0):
    return await asyncio.wait_for(coro, seconds)


async def _check_db() -> tuple[bool, str]:
    from ..database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        await _timed(db.execute(text("SELECT 1")))
    return True, "responding"


async def _check_redis() -> tuple[bool, str]:
    import redis.asyncio as aioredis
    client = aioredis.Redis.from_url(settings.redis_url, socket_timeout=5, socket_connect_timeout=5)
    try:
        await _timed(client.ping())
    finally:
        await client.aclose()
    return True, "responding"


async def _http_ok(url: str, headers: dict | None = None) -> tuple[bool, str]:
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as c:
        r = await c.get(url, headers=headers or {})
    return (r.status_code < 400), f"HTTP {r.status_code}"


async def _check_qdrant():
    return await _http_ok(settings.qdrant_url.rstrip("/") + "/readyz")


async def _check_llm():
    base = (os.getenv("LLM_BASE_URL") or "").rstrip("/")
    key = os.getenv("LLM_API_KEY") or ""
    return await _http_ok(base + "/models", {"Authorization": f"Bearer {key}"} if key else None)


async def _check_public():
    return await _http_ok(settings.public_app_url.rstrip("/") + "/api/healthz")


async def _check_disk() -> tuple[bool, str]:
    worst = None
    for path in {settings.artifacts_root, settings.media_root}:
        if not os.path.isdir(path):
            continue
        u = await asyncio.to_thread(shutil.disk_usage, path)
        free = u.free / u.total if u.total else 1.0
        if worst is None or free < worst[0]:
            worst = (free, path, u.free)
    if worst is None:
        return True, "no mounted storage to check"
    free, path, nbytes = worst
    return free >= DISK_MIN_FREE, f"{path}: {free:.0%} free ({nbytes / 1e12:.2f} TB)"


async def _check_catalog() -> tuple[bool, str] | None:
    from ..database import AsyncSessionLocal
    from ..catalog_models import CatalogCheckpoint
    from ..catalog_overview import runner_health
    async with AsyncSessionLocal() as db:
        runner = await _timed(db.get(CatalogCheckpoint, "runner"))
    if runner is None:
        return None  # not deployed here; nothing to monitor
    fresh, state = runner_health(runner, datetime.utcnow())
    return fresh, f"heartbeat {'fresh' if fresh else 'stale'}, state {state}"


def _ping_workers() -> dict[str, bool]:
    from ..worker_client import _celery
    replies = _celery.control.ping(timeout=5.0) or []
    seen: dict[str, bool] = {}
    for reply in replies:
        for node, body in reply.items():
            seen[logic.worker_prefix(node)] = bool(body and body.get("ok") == "pong")
    return seen


FIXED = [
    ("database", "Database (Postgres)", _check_db),
    ("redis", "Job queue (Redis)", _check_redis),
    ("qdrant", "Search index (Qdrant)", _check_qdrant),
    ("llm", "Language model service", _check_llm),
    ("disk", "Storage space", _check_disk),
    ("public", "Public website (ai.obtv.io)", _check_public),
    ("catalog", "Ingestion runner (catalog)", _check_catalog),
]


class Monitor:
    def __init__(self):
        self.states: dict[str, CheckState] = {}
        self.labels: dict[str, str] = {}
        self.known_workers: set[str] = set()
        self.recipients: list[str] = []
        self.enabled = True
        self.loaded = False

    async def _load(self):
        from ..database import AsyncSessionLocal
        from ..models import MonitorCheck
        from sqlalchemy import select
        async with AsyncSessionLocal() as db:
            for row in (await db.execute(select(MonitorCheck))).scalars():
                self.states[row.name] = CheckState(row.status, row.fails, row.down_since,
                                                   row.last_ok_at, row.detail)
                self.labels[row.name] = row.label
                if row.name.startswith("worker:"):
                    self.known_workers.add(row.name[7:])
        self.loaded = True

    async def _refresh_recipients(self):
        from ..database import AsyncSessionLocal
        from ..models import NotificationSettings
        async with AsyncSessionLocal() as db:
            s = await db.get(NotificationSettings, "default")
        if s is not None:
            self.recipients, self.enabled = list(s.alert_emails or []), bool(s.alerts_enabled)

    async def run_checks(self) -> dict[str, tuple[bool, str]]:
        results: dict[str, tuple[bool, str]] = {}

        async def one(name, fn):
            try:
                r = await _timed(fn(), 15)
            except Exception as exc:  # the failure *is* the result
                r = (False, f"{type(exc).__name__}: {str(exc)[:200]}" if str(exc) else type(exc).__name__)
            if r is not None:
                results[name] = r

        checks = [(n, f) for n, _, f in FIXED if n != "llm" or os.getenv("LLM_BASE_URL")]
        await asyncio.gather(*(one(n, f) for n, f in checks))
        redis_ok = results.get("redis", (False, ""))[0]
        if redis_ok:
            try:
                seen = await asyncio.to_thread(_ping_workers)
            except Exception as exc:
                seen = None
                results["workers"] = (False, f"ping failed: {type(exc).__name__}")
            if seen is not None:
                for prefix in sorted(self.known_workers | set(seen)):
                    ok = seen.get(prefix, False)
                    results["worker:" + prefix] = (ok, "answering" if ok else "not answering")
        return results

    async def cycle(self) -> list[tuple[str, str, logic.Transition]]:
        if not self.loaded:
            try:
                await self._load()
            except Exception:
                pass  # database down at boot; run on memory until it returns
        try:
            await self._refresh_recipients()
        except Exception:
            pass  # keep the last known recipients during a database outage
        now = datetime.utcnow()
        results = await self.run_checks()
        transitions = []
        for name, (ok, detail) in results.items():
            label = self._label(name)
            if name.startswith("worker:"):
                self.known_workers.add(name[7:])
            st = self.states.setdefault(name, CheckState())
            t = logic.observe(st, ok, detail, now)
            if t:
                transitions.append((name, label, t))
        emailed = False
        if transitions and self.enabled and self.recipients:
            try:
                await mailer.send(self.recipients, *render_alert(transitions, self.states, self.labels, now))
                emailed = True
            except Exception as exc:
                print(f"[monitor] alert email failed: {exc}")
        try:
            await self._persist(now, transitions, emailed)
        except Exception:
            pass
        return transitions

    def _label(self, name: str) -> str:
        if name not in self.labels:
            fixed = {n: l for n, l, _ in FIXED}
            self.labels[name] = (logic.worker_label(name[7:]) if name.startswith("worker:")
                                 else fixed.get(name, "Worker queue" if name == "workers" else name))
        return self.labels[name]

    async def _persist(self, now, transitions, emailed):
        from ..database import AsyncSessionLocal
        from ..models import MonitorEvent
        async with AsyncSessionLocal() as db:
            for name, st in self.states.items():
                await db.execute(text("""
                    INSERT INTO monitor_checks (name, label, status, fails, detail, last_ok_at, last_checked_at, down_since)
                    VALUES (:n, :l, :s, :f, :d, :ok, :now, :ds)
                    ON CONFLICT (name) DO UPDATE SET label=EXCLUDED.label, status=EXCLUDED.status,
                      fails=EXCLUDED.fails, detail=EXCLUDED.detail, last_ok_at=EXCLUDED.last_ok_at,
                      last_checked_at=EXCLUDED.last_checked_at, down_since=EXCLUDED.down_since
                """), {"n": name, "l": self._label(name), "s": st.status, "f": st.fails,
                       "d": (st.detail or "")[:500], "ok": st.last_ok_at, "now": now, "ds": st.down_since})
            for name, label, t in transitions:
                db.add(MonitorEvent(check_name=name, label=label, kind=t.kind,
                                    detail=(t.detail or "")[:500], at=now, emailed=emailed))
            await db.commit()

    def forget(self, name: str):
        self.states.pop(name, None)
        self.labels.pop(name, None)
        if name.startswith("worker:"):
            self.known_workers.discard(name[7:])


def render_alert(transitions, states, labels, now) -> tuple[str, str, str]:
    down = [(l, t) for _, l, t in transitions if t.kind == "down"]
    up = [(l, t) for _, l, t in transitions if t.kind == "up"]
    if down:
        subject = "OBTV DOWN: " + ", ".join(l for l, _ in down)
    else:
        subject = "OBTV recovered: " + ", ".join(l for l, _ in up)
    lines, rows = [], []
    for label, t in down:
        since = f" since {_local(t.down_since)}" if t.down_since else ""
        lines.append(f"DOWN  {label}{since} - {t.detail or ''}")
        rows.append(f'<li><b style="color:#c62828">DOWN</b> {escape(label)}{escape(since)} &mdash; {escape(t.detail or "")}</li>')
    for label, t in up:
        took = f" after {logic.duration((now - t.down_since).total_seconds())}" if t.down_since else ""
        lines.append(f"BACK UP  {label}{took}")
        rows.append(f'<li><b style="color:#2e7d32">BACK UP</b> {escape(label)}{escape(took)}</li>')
    still = [labels.get(n, n) for n, s in states.items() if s.status == "down"
             and n not in {x for x, _, _ in transitions}]
    if still:
        lines.append("Still down: " + ", ".join(still))
        rows.append(f"<li>Still down: {escape(', '.join(still))}</li>")
    link = settings.public_app_url.rstrip("/") + "/settings"
    text_body = "\n".join(lines) + f"\n\nChecked {_local(now)}. Manage alerts: {link}"
    html = (f"<h2 style=\"font-family:sans-serif\">{escape(subject)}</h2><ul style=\"font-family:sans-serif\">"
            + "".join(rows) + f"</ul><p style=\"font-family:sans-serif;color:#666\">Checked {escape(_local(now))}. "
            f"<a href=\"{escape(link)}\">Manage alerts</a></p>")
    return subject, text_body, html


def _local(dt: datetime | None) -> str:
    if dt is None:
        return ""
    from zoneinfo import ZoneInfo
    return dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(logic.LOCAL_TZ).strftime("%b %-d, %-I:%M %p %Z")


monitor = Monitor()
