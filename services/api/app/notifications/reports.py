"""Daily emails: ingestion progress + system log, and the Instagram trends debrief."""
from __future__ import annotations

from datetime import datetime, timedelta
from html import escape

from sqlalchemy import text

from ..config import settings
from ..catalog_service import PIPELINE_JOB_TYPES
from . import logic
from .monitor import _local

_FONT = "font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif"
_TD = "padding:6px 10px;border-bottom:1px solid #e5e5e5;vertical-align:top"


def _n(v) -> str:
    return f"{int(v or 0):,}"


def _compact(v) -> str:
    v = int(v or 0)
    if v >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"{v / 1_000:.0f}K"
    return str(v)


def _table(headers: list[str], rows: list[list[str]]) -> str:
    """rows contain pre-escaped HTML cells."""
    if not rows:
        return '<p style="color:#666">None.</p>'
    head = "".join(f'<th style="{_TD};text-align:left;background:#f6f6f6">{escape(h)}</th>' for h in headers)
    body = "".join("<tr>" + "".join(f'<td style="{_TD}">{c}</td>' for c in r) + "</tr>" for r in rows)
    return f'<table style="border-collapse:collapse;font-size:14px;width:100%">{head and "<tr>" + head + "</tr>"}{body}</table>'


def _wrap(title: str, subtitle: str, sections: list[tuple[str, str]], link: str, link_label: str) -> str:
    parts = [f'<div style="{_FONT};max-width:760px;color:#111">',
             f'<h1 style="font-size:22px;margin:0 0 4px">{escape(title)}</h1>',
             f'<p style="color:#666;margin:0 0 20px">{escape(subtitle)}</p>']
    for heading, html in sections:
        parts.append(f'<h2 style="font-size:17px;margin:24px 0 8px">{escape(heading)}</h2>{html}')
    parts.append(f'<p style="margin-top:28px"><a href="{escape(link, quote=True)}">{escape(link_label)}</a></p></div>')
    return "".join(parts)


# ── Ingestion progress and system log ────────────────────────────────────────

async def ingestion_report(db, now: datetime | None = None) -> tuple[str, str, str]:
    now = now or datetime.utcnow()
    since = now - timedelta(hours=24)
    types = list(PIPELINE_JOB_TYPES)
    p = {"since": since, "types": types, "stuck_before": now - timedelta(hours=3)}

    lib = dict((await db.execute(text("SELECT status, count(*) FROM media_assets GROUP BY 1"))).all())
    finished = (await db.execute(text("""
        SELECT count(*), coalesce(sum(m.duration_seconds), 0) FROM media_assets m
        WHERE m.status = 'ready'
          AND EXISTS (SELECT 1 FROM processing_jobs j WHERE j.media_id = m.id
                      AND j.job_type = ANY(:types) AND j.finished_at >= :since)
          AND NOT EXISTS (SELECT 1 FROM processing_jobs j WHERE j.media_id = m.id
                      AND j.job_type = ANY(:types) AND j.status IN ('pending', 'running'))
    """), p)).one()
    started = (await db.execute(text("""
        SELECT count(*) FROM processing_jobs WHERE job_type IN ('ingest', 'catalog_ingest')
        AND created_at >= :since"""), p)).scalar()
    stages = (await db.execute(text("""
        SELECT job_type,
               count(*) FILTER (WHERE status = 'success' AND finished_at >= :since),
               count(*) FILTER (WHERE status = 'error' AND finished_at >= :since),
               count(*) FILTER (WHERE status = 'running'),
               count(*) FILTER (WHERE status = 'pending')
        FROM processing_jobs WHERE job_type = ANY(:types)
          AND (finished_at >= :since OR status IN ('running', 'pending'))
        GROUP BY 1 ORDER BY 2 DESC
    """), p)).all()
    errors = (await db.execute(text("""
        SELECT job_type, left(coalesce(error_message, 'no message'), 160) AS msg, count(*), max(finished_at)
        FROM processing_jobs WHERE status = 'error' AND finished_at >= :since
        GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10
    """), p)).all()
    stuck = (await db.execute(text("""
        SELECT j.job_type, coalesce(m.filename, '(library job)'), j.started_at, j.heartbeat_at
        FROM processing_jobs j LEFT JOIN media_assets m ON m.id = j.media_id
        WHERE j.status = 'running' AND j.started_at < :stuck_before
        ORDER BY j.started_at LIMIT 10
    """), p)).all()
    other = (await db.execute(text("""
        SELECT DISTINCT ON (job_type) job_type, status, finished_at, left(coalesce(error_message, ''), 200)
        FROM processing_jobs WHERE NOT (job_type = ANY(:types)) AND created_at >= :since
          AND status IN ('success', 'error')
        ORDER BY job_type, created_at DESC
    """), p)).all()
    checks = (await db.execute(text(
        "SELECT label, status, detail, down_since FROM monitor_checks ORDER BY status = 'up', label"))).all()
    events = (await db.execute(text("""
        SELECT at, label, kind, detail FROM monitor_events WHERE at >= :since ORDER BY at DESC LIMIT 30
    """), p)).all()

    catalog_html, catalog_text = "", ""
    try:
        from ..catalog_overview import overview
        ov = await overview(db)
        counts = ov.get("counts") or {}
        total = (ov.get("scope") or {}).get("total")
        done = counts.get("complete", 0) + counts.get("completed", 0) + counts.get("ready", 0)
        pct = f" ({done / total:.0%} of {total:,} in the 2026 manifest)" if total else ""
        runner = ("paused" if ov.get("paused") else ov.get("runner_state")) if ov.get("heartbeat_fresh") else "not reporting"
        catalog_text = (f"Ingestion runner: {runner}. Catalog records: "
                        + ", ".join(f"{k} {v:,}" for k, v in sorted(counts.items())) + pct)
        catalog_html = (f"<p>Ingestion runner: <b>{escape(str(runner))}</b>{escape(pct)}</p>"
                        + _table(["Catalog status", "Records"], [[escape(k), _n(v)] for k, v in sorted(counts.items())]))
        if ov.get("error"):
            catalog_html += f'<p style="color:#c62828">Runner error: {escape(str(ov["error"])[:300])}</p>'
    except Exception as exc:
        catalog_html = f'<p style="color:#c62828">Catalog overview unavailable: {escape(type(exc).__name__)}</p>'
        catalog_text = "Catalog overview unavailable."

    hours = float(finished[1] or 0) / 3600
    n_err = sum(r[2] for r in errors)
    down = [c for c in checks if c[1] == "down"]
    health = "all systems up" if not down else f"{len(down)} DOWN"
    subject = (f"OBTV ingestion: {finished[0]:,} assets finished, {n_err:,} errors, {health}"
               f" ({_local(now).split(',')[0]})")

    summary = _table(["", ""], [
        ["Assets finished (last 24 h)", f"<b>{_n(finished[0])}</b> ({hours:,.1f} hours of media)"],
        ["New ingests started", _n(started)],
        ["Library ready", _n(lib.get("ready"))],
        ["Processing now", _n(lib.get("processing"))],
        ["In error", _n(lib.get("error"))],
    ])
    stage_rows = [[escape(t), _n(ok), (f'<span style="color:#c62828">{_n(er)}</span>' if er else "0"), _n(ru), _n(pe)]
                  for t, ok, er, ru, pe in stages]
    err_rows = [[escape(t), escape(m), _n(c), escape(_local(at))] for t, m, c, at in errors]
    stuck_rows = [[escape(t), escape(f), escape(_local(s)), escape(_local(h) or "never")] for t, f, s, h in stuck]
    check_rows = [[escape(l), ('<b style="color:#c62828">DOWN</b>' if s == "down" else
                               '<span style="color:#2e7d32">up</span>' if s == "up" else escape(s)),
                   escape((d or "")[:160]) + (f" (since {escape(_local(ds))})" if ds else "")]
                  for l, s, d, ds in checks]
    event_rows = [[escape(_local(at)), escape(l), ('<b style="color:#c62828">down</b>' if k == "down"
                                                    else '<span style="color:#2e7d32">recovered</span>'),
                   escape((d or "")[:160])] for at, l, k, d in events]
    other_rows = [[escape(t), ('<span style="color:#c62828">error</span>' if s == "error" else "ok"),
                   escape(_local(f)), escape(e or "")] for t, s, f, e in other]

    link = settings.public_app_url.rstrip("/") + "/jobs"
    html = _wrap("Ingestion progress and system log", f"Last 24 hours, as of {_local(now)}", [
        ("Summary", summary),
        ("2026 catch-up", catalog_html),
        ("Pipeline stages", _table(["Stage", "Done", "Failed", "Running", "Waiting"], stage_rows)),
        ("Most common errors", _table(["Stage", "Error", "Count", "Last"], err_rows)),
        ("Jobs running over 3 hours", _table(["Stage", "Asset", "Started", "Last heartbeat"], stuck_rows)),
        ("Servers and services", _table(["Check", "Status", "Detail"], check_rows)),
        ("Outages and recoveries", _table(["When", "Check", "Event", "Detail"], event_rows)),
        ("Scheduled jobs", _table(["Job", "Last result", "Finished", "Message"], other_rows)),
    ], link, "Open Jobs in OBTV")

    lines = [f"Ingestion progress and system log - last 24 hours, as of {_local(now)}", "",
             f"Assets finished: {finished[0]:,} ({hours:,.1f} h of media); new ingests started: {started:,}",
             f"Library: {lib.get('ready', 0):,} ready, {lib.get('processing', 0):,} processing, {lib.get('error', 0):,} in error",
             catalog_text, "", "Pipeline stages (done / failed / running / waiting):"]
    lines += [f"  {t}: {ok} / {er} / {ru} / {pe}" for t, ok, er, ru, pe in stages]
    lines += ["", "Most common errors:"] + ([f"  {c}x {t}: {m}" for t, m, c, _ in errors] or ["  none"])
    lines += ["", "Servers and services:"] + [f"  {l}: {s.upper() if s == 'down' else s} {d or ''}" for l, s, d, _ in checks]
    lines += ["", "Outages and recoveries:"] + ([f"  {_local(at)} {l} {k}" for at, l, k, _ in events] or ["  none"])
    lines += ["", link]
    return subject, "\n".join(lines), html


# ── Instagram trends debrief ─────────────────────────────────────────────────

TRENDS_LIMIT = 15
_STATE_RANK = "CASE o.momentum_state WHEN 'rising' THEN 0 WHEN 'steady' THEN 1 WHEN 'measuring' THEN 2 WHEN 'cooling' THEN 3 ELSE 4 END"


async def trends_report(db, now: datetime | None = None) -> tuple[str, str, str]:
    now = now or datetime.utcnow()
    since = now - timedelta(hours=24)
    p = {"since": since, "recent": now - timedelta(days=7), "min_views": 250_000, "lim": TRENDS_LIMIT}
    viral = "p.media_type = 'VIDEO' AND p.views >= :min_views"
    top = (await db.execute(text(f"""
        SELECT o.momentum_state, o.momentum, p.permalink, p.views, p.likes, p.comments, p.posted_at,
               coalesce(p.theme, left(p.caption, 140)), a.username, a.followers, o.matches
        FROM trend_opportunities o
        JOIN ig_trend_posts p ON p.id = o.post_id
        JOIN ig_trend_accounts a ON a.id = p.account_id
        WHERE o.status IN ('new', 'saved') AND a.status = 'tracked' AND {viral} AND p.posted_at >= :recent
        ORDER BY {_STATE_RANK}, o.momentum DESC NULLS LAST, p.views DESC
        LIMIT :lim
    """), p)).all()
    unmatched = (await db.execute(text(f"""
        SELECT p.permalink, p.views, p.posted_at, coalesce(p.theme, left(p.caption, 140)), a.username
        FROM ig_trend_posts p JOIN ig_trend_accounts a ON a.id = p.account_id
        WHERE a.status = 'tracked' AND {viral} AND p.first_seen_at >= :since
          AND NOT EXISTS (SELECT 1 FROM trend_opportunities o WHERE o.post_id = p.id)
        ORDER BY p.views DESC LIMIT 5
    """), p)).all()
    new_viral = (await db.execute(text(f"""
        SELECT count(*) FROM ig_trend_posts p JOIN ig_trend_accounts a ON a.id = p.account_id
        WHERE a.status = 'tracked' AND {viral} AND p.first_seen_at >= :since"""), p)).scalar()
    accounts = dict((await db.execute(text("SELECT status, count(*) FROM ig_trend_accounts GROUP BY 1"))).all())
    new_tracked = (await db.execute(text("""
        SELECT count(*) FROM ig_trend_accounts WHERE status = 'tracked' AND first_seen_at >= :since"""), p)).scalar()
    runs = (await db.execute(text("""
        SELECT status, count(*) FROM processing_jobs WHERE job_type = 'ig_trends'
        AND created_at >= :since GROUP BY 1"""), p)).all()
    last = (await db.execute(text("""
        SELECT status, finished_at, error_message FROM processing_jobs WHERE job_type = 'ig_trends'
        ORDER BY created_at DESC LIMIT 1"""))).first()

    rising = sum(1 for r in top if r[0] == "rising")
    subject = f"OBTV trends debrief: {rising} rising, {new_viral:,} new viral videos ({_local(now).split(',')[0]})"
    app_link = settings.public_app_url.rstrip("/") + "/trends"

    def match_text(matches) -> tuple[str, str]:
        ms = [m for m in (matches or []) if isinstance(m, dict)][:2]
        if not ms:
            return "", ""
        plain = "; ".join(f"{m.get('title') or 'Episode'} ({m.get('broadcast_status', 'unknown')})" for m in ms)
        html = "<br>".join(
            f'<a href="{escape(settings.public_app_url.rstrip("/") + "/library/" + str(m.get("media_id")), quote=True)}">'
            f'{escape(m.get("title") or "Episode")}</a> <span style="color:#666">{escape(m.get("broadcast_status") or "")}</span>'
            for m in ms)
        return plain, html

    rows, lines = [], []
    for i, (state, momentum, link, views, likes, comments, posted, theme, user, followers, matches) in enumerate(top, 1):
        plain_m, html_m = match_text(matches)
        badge = {"rising": "#c62828", "steady": "#1565c0"}.get(state, "#666")
        mom = f" {momentum:.1f}x" if momentum else ""
        rows.append([
            str(i),
            f'<b style="color:{badge}">{escape(state)}</b>{escape(mom)}',
            f'<a href="{escape(link or "", quote=True)}">{escape(theme or "Instagram video")}</a>'
            f'<br><span style="color:#666">@{escape(user)} · {escape(_compact(followers))} followers · posted {escape(_local(posted))}</span>',
            f"{_compact(views)} views<br>{_compact(likes)} likes · {_compact(comments)} comments",
            html_m or '<span style="color:#666">no episode match</span>',
        ])
        lines += [f"{i}. [{state}{mom}] @{user}: {theme or 'Instagram video'}",
                  f"   {_compact(views)} views, {_compact(likes)} likes - {link}",
                  f"   Library match: {plain_m or 'none'}"]
    un_rows = [[f'<a href="{escape(l or "", quote=True)}">{escape(t or "Instagram video")}</a>'
                f'<br><span style="color:#666">@{escape(u)}</span>', f"{_compact(v)} views", escape(_local(ps))]
               for l, v, ps, t, u in unmatched]

    run_summary = ", ".join(f"{c} {s}" for s, c in runs) or "no runs"
    status_line = f"Runs in the last 24 h: {run_summary}."
    if last and last[2]:
        status_line += f" Latest note: {last[2][:200]}"
    stats = _table(["", ""], [
        ["New viral videos found (250K+ views)", f"<b>{_n(new_viral)}</b>"],
        ["Tracked accounts", f"{_n(accounts.get('tracked'))} ({_n(new_tracked)} added today)"],
        ["Accounts awaiting verification", _n(accounts.get("candidate"))],
        ["Monitoring", escape(status_line)],
    ])
    html = _wrap("Instagram trends debrief", f"Christian values and entertainment, as of {_local(now)}", [
        ("Overview", stats),
        ("Top trending videos this week", _table(["#", "Momentum", "Video", "Engagement", "Matching episodes"], rows)),
        ("New viral videos with no episode match", _table(["Video", "Views", "Posted"], un_rows)),
    ], app_link, "Open Trends in OBTV")
    text_body = "\n".join([f"Instagram trends debrief - {_local(now)}", "",
                           f"New viral videos (250K+): {new_viral:,}. Tracked accounts: {accounts.get('tracked', 0):,}.",
                           status_line, "", "Top trending videos this week:"] + (lines or ["  none"])
                          + ["", "New viral videos with no episode match:"]
                          + ([f"  @{u}: {t} - {_compact(v)} views - {l}" for l, v, _, t, u in unmatched] or ["  none"])
                          + ["", app_link])
    return subject, text_body, html


REPORTS = {"ingest": ingestion_report, "trends": trends_report}
