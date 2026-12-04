"""Instagram-first trend monitoring for Christian values and entertainment.

One run (every 2 h on beat, or POST /trends/instagram/refresh):

1. Discover: rotate niche queries through self-hosted SearXNG and keep only
   usernames that search results unambiguously point at (profile URLs or
   Instagram's "(@user)" titles). Tracked accounts' captions add @mentions.
2. Validate: look each candidate up through Meta Business Discovery (the only
   authorized way to read public business/creator accounts). Personal or
   missing accounts are marked unavailable — never guessed.
3. Judge relevance with the self-hosted LLM (LLM_BASE_URL) from bio and
   recent captions; relevant accounts become tracked.
4. Poll tracked accounts and snapshot every recent post's engagement, so
   momentum is measured between observations rather than inferred from
   lifetime totals.
5. Score viral videos (VIRAL_MIN_VIEWS+ views) of tracked accounts, newest
   first, for relevance and a short theme. Nothing below the bar is shown.
6. Relevant posts become opportunities (posts older than the snapshot
   window are labelled "older" — no momentum), matched against finished
   library episodes through the local transcript index (bge-m3 + Qdrant).

Privacy boundary: only niche search phrases and Instagram usernames leave
the network. Library media, transcripts and embeddings never do.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta

import httpx
from sqlalchemy import text

from app import celery_app
from db import get_session
from config import (
    SEARXNG_URL, META_ACCESS_TOKEN, META_IG_USER_ID, EMBEDDINGS_MODEL,
)
from tasks.base import update_job, append_log
from tasks import ig_trend_logic as logic

GRAPH = "https://graph.facebook.com/v25.0"  # v21 is retired by Meta on 2027-01-21
HTTP_TIMEOUT = 20.0
POSTS_PER_ACCOUNT = 12
RECENT_DAYS = 7

DISCOVERY_QUERIES_PER_RUN = 4
VALIDATIONS_PER_RUN = 20
POLLS_PER_RUN = 120           # Business Discovery budget ≈ 200 calls/hour/user
UNAVAILABLE_RECHECK_DAYS = 14
ACCOUNT_TRACK_THRESHOLD = 70.0
POST_RELEVANT_THRESHOLD = 60.0
POST_SCORE_BATCH = 8
POSTS_SCORED_PER_RUN = 240
MATCHES_PER_RUN = 150
MATCH_REFRESH_HOURS = 24
# Only viral videos are scored, matched and shown (user rule, 2026-11-24).
VIRAL_MIN_VIEWS = 250_000
# Local Whisper transcription applies only to the most viral videos (user rule, 2026-12-04).
TRANSCRIBE_MIN_VIEWS = 500_000
TRANSCRIBES_PER_RUN = 20
IG_WHISPER_MODEL = os.getenv("IG_WHISPER_MODEL", "small")
IG_TRANSCRIBE_MAX_SECONDS = 180
IG_DOWNLOAD_TIMEOUT = 30.0
IG_DOWNLOAD_MAX_BYTES = 100 * 1024 * 1024
IG_TRANSCRIPT_MAX_CHARS = 6000
MATCH_MIN_SCORE = 0.5
MATCH_EPISODES = 3
QDRANT_CANDIDATES = 300

NICHE = (
    "Christian values and entertainment: faith-based creators and ministries, "
    "worship and gospel/Christian music, clean faith-based Christian comedy and "
    "family-friendly entertainment, testimonies, Bible teaching, Christian takes on culture, "
    "news and current events, and celebrities or public figures openly "
    "discussing faith"
)

DISCOVERY_QUERIES = [
    "christian creator",
    "faith based comedy",
    "christian music artist",
    "worship leader reels",
    "gospel singer",
    "christian influencer",
    "bible teacher",
    "christian podcast",
    "pastor sermon clips",
    "christian actor",
    "faith family entertainment",
    "christian comedian",
    "christian rapper",
    "christian apologetics",
    "testimony jesus reels",
    "christian news commentary",
    "catholic creator",
    "christian lifestyle mom",
    "christian motivational speaker",
    "faith movie",
]

# Meta throttles at 100% of the rolling-hour app budget, which the Socials
# sync shares. Stop at this level so the rest of the app keeps working.
GRAPH_USAGE_CEILING = 75.0
# Rate-limit codes: pause until the next run (not an error).
_GRAPH_LIMIT_CODES = {4, 17, 32, 613, 80001, 80002}
# Credential / permission codes: stop the run and report it.
_GRAPH_STOP_CODES = {10, 190}
_SECRET_RE = re.compile(r"(key|access_token)=[^&\s\"']+", re.IGNORECASE)


class GraphError(RuntimeError):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


class GraphStop(RuntimeError):
    """Credential failure: halt all Graph calls this run."""


class GraphPaused(RuntimeError):
    """Meta's hourly request budget is (nearly) used: resume next run."""


def _safe(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{exc.request.url.host} HTTP {exc.response.status_code}"
    return _SECRET_RE.sub(r"\1=***", str(exc))[:500]


def _log(db, job_id, message):
    if job_id:
        append_log(db, job_id, message)


def _parse_ts(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt


# ── Discovery ────────────────────────────────────────────────────────────────

def _add_candidate(db, username: str, origin: str, via: str) -> bool:
    row = db.execute(text("""
        INSERT INTO ig_trend_accounts (id, username, status, origin, discovered_via, first_seen_at)
        VALUES (:id, :u, 'candidate', :origin, :via, :now)
        ON CONFLICT (username) DO NOTHING
        RETURNING id
    """), {"id": str(uuid.uuid4()), "u": username, "origin": origin,
           "via": via[:300], "now": datetime.utcnow()}).first()
    return row is not None


def _discover_web(db, job_id) -> int:
    if not SEARXNG_URL:
        _log(db, job_id, "Discovery skipped: SEARXNG_URL not configured")
        return 0
    slot = int(datetime.utcnow().timestamp() // 7200)
    start = (slot * DISCOVERY_QUERIES_PER_RUN) % len(DISCOVERY_QUERIES)
    queries = [DISCOVERY_QUERIES[(start + i) % len(DISCOVERY_QUERIES)]
               for i in range(DISCOVERY_QUERIES_PER_RUN)]
    added = 0
    failures = 0
    base = SEARXNG_URL.rstrip("/")
    with httpx.Client(timeout=15.0) as client:
        for phrase in queries:
            for q in (f"site:instagram.com {phrase}", f"{phrase} instagram"):
                try:
                    r = client.get(f"{base}/search", params={"q": q, "format": "json"})
                    r.raise_for_status()
                    results = r.json().get("results") or []
                except Exception as exc:
                    failures += 1
                    _log(db, job_id, f"Discovery search failed for '{q}': {_safe(exc)}")
                    continue
                for res in results:
                    for name in logic.handles_from_search_result(
                            res.get("url"), res.get("title"), res.get("content")):
                        if _add_candidate(db, name, "web_search", f"search: {phrase}"):
                            added += 1
                db.commit()
    if failures and failures == len(queries) * 2:
        raise RuntimeError(f"SearXNG unreachable at {base}")
    _log(db, job_id, f"Discovery: searched {', '.join(queries)} — {added} new candidate accounts")
    return added


# ── Meta Graph ───────────────────────────────────────────────────────────────

def _graph_discovery(client, username: str) -> dict | None:
    # Set after a response reports usage at the ceiling; the next call pauses.
    if getattr(client, "graph_paused", None):
        raise GraphPaused(client.graph_paused)
    fields = (
        f"business_discovery.username({username})"
        "{id,username,name,biography,profile_picture_url,followers_count,media_count,"
        f"media.limit({POSTS_PER_ACCOUNT})"
        "{id,caption,permalink,media_type,media_product_type,media_url,thumbnail_url,"
        "timestamp,like_count,comments_count,view_count}}"
    )
    r = client.get(f"{GRAPH}/{META_IG_USER_ID}",
                   params={"fields": fields, "access_token": META_ACCESS_TOKEN})
    usage = logic.graph_usage_percent(r.headers)
    try:
        body = r.json()
    except ValueError:
        r.raise_for_status()
        raise GraphError("Graph API returned a non-JSON response")
    if "error" in body:
        err = body["error"] or {}
        code = err.get("code")
        msg = err.get("error_user_msg") or err.get("message") or "Graph API error"
        if code in _GRAPH_LIMIT_CODES or r.status_code == 429:
            raise GraphPaused(f"Meta's hourly request limit was reached (code {code})")
        if code in _GRAPH_STOP_CODES:
            raise GraphStop(f"Meta Graph stopped the run (code {code}): {msg}")
        # 100/110 with "cannot find user"/not business → account unavailable.
        raise GraphError(msg, code)
    r.raise_for_status()
    result = body.get("business_discovery") or None
    if usage is not None and usage >= GRAPH_USAGE_CEILING:
        # This response is valid and gets stored; the next call pauses.
        client.graph_paused = f"Meta's hourly request budget is {usage:.0f}% used"
    return result


def _store_account_profile(db, account_id: str, bd: dict, now: datetime):
    db.execute(text("""
        UPDATE ig_trend_accounts SET
            ig_user_id = :ig, name = :name, biography = :bio,
            profile_picture_url = :pic, followers = :followers,
            media_count = :media_count, last_checked_at = :now, last_error = NULL
        WHERE id = :id
    """), {"id": account_id, "ig": str(bd.get("id") or "") or None,
           "name": bd.get("name"), "bio": bd.get("biography"),
           "pic": bd.get("profile_picture_url"), "followers": bd.get("followers_count"),
           "media_count": bd.get("media_count"), "now": now})


def _store_posts(db, account_id: str, bd: dict, now: datetime) -> list[dict]:
    """Upsert posts; snapshot engagement for recent ones. Returns media dicts."""
    media = ((bd.get("media") or {}).get("data")) or []
    cutoff = now - timedelta(days=RECENT_DAYS)
    for m in media:
        posted = _parse_ts(m.get("timestamp"))
        likes, comments = m.get("like_count"), m.get("comments_count")
        views = m.get("view_count")
        media_url = m.get("media_url") if m.get("media_type") == "VIDEO" else None
        db.execute(text("""
            INSERT INTO ig_trend_posts
                (id, account_id, permalink, caption, media_type, media_product_type,
                 media_url, thumbnail_url, posted_at, likes, comments, views, first_seen_at, last_fetched_at)
            VALUES (:id, :aid, :link, :cap, :mt, :mpt, :murl, :thumb, :posted, :likes,
                    :comments, :views, :now, :now)
            ON CONFLICT (id) DO UPDATE SET
                permalink = EXCLUDED.permalink,
                caption = EXCLUDED.caption,
                media_type = EXCLUDED.media_type,
                media_product_type = EXCLUDED.media_product_type,
                media_url = COALESCE(EXCLUDED.media_url, ig_trend_posts.media_url),
                thumbnail_url = EXCLUDED.thumbnail_url,
                likes = EXCLUDED.likes,
                comments = EXCLUDED.comments,
                views = EXCLUDED.views,
                last_fetched_at = EXCLUDED.last_fetched_at,
                transcript_status = CASE
                    WHEN ig_trend_posts.transcript_status = 'unavailable' AND EXCLUDED.media_url IS NOT NULL
                    THEN NULL ELSE ig_trend_posts.transcript_status END,
                scored_at = CASE WHEN ig_trend_posts.caption IS DISTINCT FROM EXCLUDED.caption
                                 THEN NULL ELSE ig_trend_posts.scored_at END
        """), {"id": str(m["id"]), "aid": account_id, "link": m.get("permalink"),
               "cap": m.get("caption"), "mt": m.get("media_type"),
               "mpt": m.get("media_product_type"), "murl": media_url,
               "thumb": m.get("thumbnail_url") or m.get("media_url"),
               "posted": posted, "likes": likes, "comments": comments,
               "views": views, "now": now})
        if posted and posted >= cutoff and (likes is not None or comments is not None or views is not None):
            db.execute(text("""
                INSERT INTO ig_trend_post_snapshots (id, post_id, fetched_at, likes, comments, views)
                VALUES (:id, :pid, :now, :likes, :comments, :views)
            """), {"id": str(uuid.uuid4()), "pid": str(m["id"]), "now": now,
                   "likes": likes, "comments": comments, "views": views})
    return media


# ── Self-hosted LLM ──────────────────────────────────────────────────────────

def _llm_json(system: str, user: str, max_tokens: int = 1200) -> dict:
    from tasks.llm_remote import remote_chat, remote_enabled
    if not remote_enabled():
        raise RuntimeError("Self-hosted LLM not configured (LLM_BASE_URL)")
    raw = remote_chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_new_tokens=max_tokens, response_format={"type": "json_object"},
    )
    return json.loads(raw)


ACCOUNT_SCREEN_PROMPT = (
    "You screen Instagram accounts for a Christian TV network's social team. "
    f"Niche: {NICHE}. Judge only from the evidence given. Reply with JSON "
    '{"relevance": <0-100 integer>, "faith_content": <true|false>, '
    '"family_friendly": <true|false>, "reason": "<one sentence citing the evidence>"}. '
    "faith_content is true only when the bio or captions themselves show Christian "
    "faith, worship, scripture, ministry or Christian values as a real focus. "
    "\"Christian\" (or Christi, Christina, Faith, Grace, etc.) as a person's first or "
    "last name, a manager's or brand name, or in the username is NOT evidence. "
    "Comedy, lifestyle or entertainment accounts count only when the humor or "
    "content is itself faith-based. family_friendly is false for profanity "
    "(including censored words), sexual content or innuendo, crude or vulgar humor, "
    "drug or alcohol jokes, or mocking faith. Serious subjects (war, grief, addiction, "
    "struggle, testimony) are fine: judge the language and humor, not the topic. "
    "When unsure, answer false. "
    "Score 70+ only when both are true and faith is clearly central to the account."
)


def _account_evidence(username: str, name, biography, followers, captions: list[str]) -> str:
    return json.dumps({
        "username": username, "name": name, "biography": (biography or "")[:600],
        "followers": followers, "recent_captions": [c[:300] for c in captions[:10]],
    }, ensure_ascii=False)


def _score_account(username: str, bd: dict) -> tuple[float, str]:
    captions = [m.get("caption") for m in ((bd.get("media") or {}).get("data") or [])[:10]
                if m.get("caption")]
    data = _llm_json(ACCOUNT_SCREEN_PROMPT,
                     _account_evidence(username, bd.get("name"), bd.get("biography"),
                                       bd.get("followers_count"), captions),
                     max_tokens=300)
    return logic.account_verdict(data)


def _score_posts(batch: list[dict]) -> dict[str, dict]:
    payload = []
    for p in batch:
        entry = {"id": p["id"], "account": p["username"], "caption": (p["caption"] or "")[:900]}
        if p.get("transcript"):
            entry["transcript"] = p["transcript"][:1200]
        payload.append(entry)
    data = _llm_json(
        "You review Instagram posts for a Christian TV network that wants to make "
        f"timely clips from its own finished episodes. Niche: {NICHE}. Posts may "
        "include both a caption and a spoken video transcript; evaluate BOTH when "
        'present. For each post return {"id", "relevance": 0-100, "vulgar": true|false, '
        '"reason": one sentence, "theme": '
        "a 5-15 word plain-language description of the subject that could be used "
        "to search spoken TV transcripts (no hashtags, no @handles)}. Score 70+ "
        "only when the post's subject fits the niche and could inspire a response "
        "or related clip. vulgar is true ONLY when the caption or transcript itself contains "
        "profanity (including censored words like f***), sexual content or innuendo, "
        "or crude bathroom/drug/drinking humor; topic, tone, off-niche subjects, "
        "advertising, family news and serious subjects are not vulgar. "
        'Reply as JSON {"posts": [...]} with every id.',
        json.dumps(payload, ensure_ascii=False),
        max_tokens=200 + 160 * len(batch),
    )
    out = {}
    for item in data.get("posts") or []:
        if not isinstance(item, dict) or "id" not in item:
            continue
        try:
            rel, reason = logic.post_verdict(item)
        except (TypeError, ValueError):
            continue
        out[str(item["id"])] = {
            "relevance": rel,
            "reason": reason,
            "theme": str(item.get("theme") or "")[:300] or None,
        }
    return out


# ── Stages ───────────────────────────────────────────────────────────────────

def _validate_candidates(db, client, job_id, now) -> dict:
    recheck = now - timedelta(days=UNAVAILABLE_RECHECK_DAYS)
    rows = db.execute(text("""
        SELECT id, username FROM ig_trend_accounts
        WHERE status = 'candidate'
           OR (status = 'unavailable' AND (last_checked_at IS NULL OR last_checked_at < :recheck))
        ORDER BY (origin = 'manual') DESC, (status = 'candidate') DESC, first_seen_at
        LIMIT :lim
    """), {"recheck": recheck, "lim": VALIDATIONS_PER_RUN}).fetchall()
    stats = {"checked": 0, "tracked": 0, "rejected": 0, "unavailable": 0}
    for account_id, username in rows:
        stats["checked"] += 1
        try:
            bd = _graph_discovery(client, username)
        except GraphError as exc:
            db.rollback()
            db.execute(text("""UPDATE ig_trend_accounts SET status='unavailable',
                               last_checked_at=:now, last_error=:err WHERE id=:id"""),
                       {"now": now, "err": _safe(exc), "id": account_id})
            db.commit()
            stats["unavailable"] += 1
            continue
        if not bd:
            db.execute(text("""UPDATE ig_trend_accounts SET status='unavailable',
                               last_checked_at=:now,
                               last_error='Not a public business or creator account'
                               WHERE id=:id"""), {"now": now, "id": account_id})
            db.commit()
            stats["unavailable"] += 1
            continue
        _store_account_profile(db, account_id, bd, now)
        db.commit()
        try:
            score, reason = _score_account(username, bd)
        except Exception as exc:
            db.rollback()
            # Leave as candidate so it is judged once the LLM is back.
            db.execute(text("UPDATE ig_trend_accounts SET status='candidate', last_error=:err WHERE id=:id"),
                       {"err": f"Relevance check failed: {_safe(exc)}", "id": account_id})
            db.commit()
            stats["llm_error"] = _safe(exc)
            break
        status = "tracked" if score >= ACCOUNT_TRACK_THRESHOLD else "rejected"
        db.execute(text("""UPDATE ig_trend_accounts SET status=:st, relevance=:rel,
                           relevance_reason=:reason WHERE id=:id AND status <> 'excluded'"""),
                   {"st": status, "rel": score, "reason": reason, "id": account_id})
        if status == "tracked":
            _store_posts(db, account_id, bd, now)
        db.commit()
        stats[status] += 1
    return stats


def _poll_tracked(db, client, job_id, now) -> dict:
    rows = db.execute(text("""
        SELECT id, username FROM ig_trend_accounts
        WHERE status = 'tracked' AND (last_checked_at IS NULL OR last_checked_at < :fresh)
        ORDER BY last_checked_at NULLS FIRST
        LIMIT :lim
    """), {"fresh": now - timedelta(minutes=90), "lim": POLLS_PER_RUN}).fetchall()
    stats = {"polled": 0, "failed": 0, "mentions": 0}
    for account_id, username in rows:
        try:
            bd = _graph_discovery(client, username)
        except GraphError as exc:
            db.rollback()
            db.execute(text("UPDATE ig_trend_accounts SET last_checked_at=:now, last_error=:err WHERE id=:id"),
                       {"now": now, "err": _safe(exc), "id": account_id})
            db.commit()
            stats["failed"] += 1
            continue
        if not bd:
            db.execute(text("""UPDATE ig_trend_accounts SET last_checked_at=:now,
                               last_error='No longer discoverable' WHERE id=:id"""),
                       {"now": now, "id": account_id})
            db.commit()
            stats["failed"] += 1
            continue
        _store_account_profile(db, account_id, bd, now)
        media = _store_posts(db, account_id, bd, now)
        for m in media:
            for name in logic.caption_mentions(m.get("caption")):
                if name != username and _add_candidate(db, name, "mention", f"mentioned by @{username}"):
                    stats["mentions"] += 1
        db.commit()
        stats["polled"] += 1
    return stats


_whisper = None


def _get_whisper():
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        _whisper = WhisperModel(IG_WHISPER_MODEL, device="cpu", compute_type="int8")
    return _whisper


def _release_whisper():
    global _whisper
    _whisper = None
    import gc
    gc.collect()


def _download_and_transcribe(client: httpx.Client, media_url: str) -> str:
    """Download a viral Reel transiently, extract 16 kHz mono WAV, transcribe locally."""
    with tempfile.TemporaryDirectory(prefix="ig_whisper_") as tmp:
        video_path = os.path.join(tmp, "video.mp4")
        wav_path = os.path.join(tmp, "audio.wav")
        total = 0
        with client.stream("GET", media_url, follow_redirects=True, timeout=IG_DOWNLOAD_TIMEOUT) as r:
            r.raise_for_status()
            with open(video_path, "wb") as f:
                for chunk in r.iter_bytes(65536):
                    total += len(chunk)
                    if total > IG_DOWNLOAD_MAX_BYTES:
                        raise RuntimeError("video exceeds download size cap")
                    f.write(chunk)
        proc = subprocess.run(
            ["ffmpeg", "-y", "-i", video_path, "-t", str(IG_TRANSCRIBE_MAX_SECONDS),
             "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", wav_path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45, check=False,
        )
        if proc.returncode != 0 or not os.path.exists(wav_path) or os.path.getsize(wav_path) == 0:
            raise RuntimeError("ffmpeg audio extraction failed (video may have no audio track)")
        model = _get_whisper()
        segments, _ = model.transcribe(
            wav_path,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        parts = [s.text.strip() for s in segments if s.text and s.text.strip()]
        return re.sub(r"\s+", " ", " ".join(parts)).strip()[:IG_TRANSCRIPT_MAX_CHARS]


def _transcribe_viral_posts(db, client: httpx.Client, job_id, now) -> dict:
    """Transcribe the most viral tracked videos (500k+ views, top 20/run) locally."""
    rows = db.execute(text("""
        SELECT p.id, p.media_url, p.views
        FROM ig_trend_posts p JOIN ig_trend_accounts a ON a.id = p.account_id
        WHERE a.status = 'tracked'
          AND p.media_type = 'VIDEO'
          AND p.views >= :min_views
          AND p.transcript_status IS NULL
        ORDER BY p.views DESC NULLS LAST, p.posted_at DESC NULLS LAST
        LIMIT :lim
    """), {"min_views": TRANSCRIBE_MIN_VIEWS, "lim": TRANSCRIBES_PER_RUN}).fetchall()
    stats = {"ready": 0, "empty": 0, "unavailable": 0, "failed": 0}
    for post_id, media_url, _views in rows:
        if not media_url:
            db.execute(text("""
                UPDATE ig_trend_posts
                SET transcript_status = 'unavailable', transcribed_at = :now
                WHERE id = :id
            """), {"id": post_id, "now": now})
            db.commit()
            stats["unavailable"] += 1
            continue
        try:
            transcript = _download_and_transcribe(client, media_url)
            if transcript:
                db.execute(text("""
                    UPDATE ig_trend_posts
                    SET transcript = :tx, transcript_status = 'ready',
                        transcribed_at = :now, scored_at = NULL
                    WHERE id = :id
                """), {"tx": transcript, "now": now, "id": post_id})
                stats["ready"] += 1
            else:
                db.execute(text("""
                    UPDATE ig_trend_posts
                    SET transcript = NULL, transcript_status = 'empty', transcribed_at = :now
                    WHERE id = :id
                """), {"now": now, "id": post_id})
                stats["empty"] += 1
            db.commit()
        except Exception as exc:
            db.rollback()
            db.execute(text("""
                UPDATE ig_trend_posts
                SET transcript_status = 'failed', transcribed_at = :now
                WHERE id = :id
            """), {"now": now, "id": post_id})
            db.commit()
            stats["failed"] += 1
            _log(db, job_id, f"Whisper skipped post {post_id}: {_safe(exc)}")
    return stats


def _score_recent_posts(db, job_id, now) -> int:
    # Every stored post of a tracked account is scored (older ones still
    # surface evergreen episode matches); newest first so trends stay fresh.
    rows = db.execute(text("""
        SELECT p.id, p.caption, p.transcript, a.username
        FROM ig_trend_posts p JOIN ig_trend_accounts a ON a.id = p.account_id
        WHERE a.status = 'tracked' AND p.scored_at IS NULL
          AND (COALESCE(btrim(p.caption), '') <> '' OR COALESCE(btrim(p.transcript), '') <> '')
          AND p.media_type = 'VIDEO' AND p.views >= :min_views
        ORDER BY p.posted_at DESC NULLS LAST
        LIMIT :lim
    """), {"lim": POSTS_SCORED_PER_RUN, "min_views": VIRAL_MIN_VIEWS}).fetchall()
    posts = [{"id": r[0], "caption": r[1], "transcript": r[2], "username": r[3]} for r in rows]
    scored = 0
    for i in range(0, len(posts), POST_SCORE_BATCH):
        batch = posts[i:i + POST_SCORE_BATCH]
        results = _score_posts(batch)
        for p in batch:
            res = results.get(p["id"])
            if not res:
                continue
            db.execute(text("""UPDATE ig_trend_posts SET relevance=:rel, relevance_reason=:reason,
                               theme=:theme, scored_at=:now WHERE id=:id"""),
                       {**res, "rel": res["relevance"], "now": now, "id": p["id"]})
            scored += 1
        db.commit()
    return scored


def _update_opportunities(db, now) -> dict:
    cutoff = now - timedelta(days=RECENT_DAYS)
    posts = db.execute(text("""
        SELECT p.id, p.account_id, p.posted_at FROM ig_trend_posts p
        JOIN ig_trend_accounts a ON a.id = p.account_id
        WHERE a.status = 'tracked' AND p.relevance >= :thr
          AND p.media_type = 'VIDEO' AND p.views >= :min_views
    """), {"thr": POST_RELEVANT_THRESHOLD, "min_views": VIRAL_MIN_VIEWS}).fetchall()
    # Untouched suggestions leave when their post or account no longer qualifies
    # (rescreened, rejected or excluded). Saved and sent items are editor decisions.
    db.execute(text("""
        DELETE FROM trend_opportunities o USING ig_trend_posts p, ig_trend_accounts a
        WHERE o.post_id = p.id AND a.id = p.account_id AND o.status = 'new'
          AND (a.status <> 'tracked' OR p.relevance IS NULL OR p.relevance < :thr)
    """), {"thr": POST_RELEVANT_THRESHOLD})
    baselines: dict[str, float | None] = {}
    counts = {"rising": 0, "steady": 0, "cooling": 0, "measuring": 0, "older": 0}
    for post_id, account_id, posted_at in posts:
        if posted_at is None or posted_at < cutoff:
            # Outside the snapshot window: momentum is never measured, so the
            # post is labelled as older rather than left "measuring" forever.
            counts["older"] += 1
            db.execute(text("""
                INSERT INTO trend_opportunities
                    (id, post_id, status, momentum_state, momentum, velocity_per_hour,
                     baseline_per_hour, accelerating, created_at, updated_at)
                VALUES (:id, :pid, 'new', 'older', NULL, NULL, NULL, NULL, :now, :now)
                ON CONFLICT (post_id) DO UPDATE SET
                    momentum_state = 'older', momentum = NULL, velocity_per_hour = NULL,
                    baseline_per_hour = NULL, accelerating = NULL
            """), {"id": str(uuid.uuid4()), "pid": post_id, "now": now})
            continue
        if account_id not in baselines:
            # Momentum is measured in views (the viral signal); posts and
            # snapshots without a view count are left out, never mixed in.
            hist = db.execute(text("""
                SELECT posted_at, views FROM ig_trend_posts
                WHERE account_id = :aid AND media_type = 'VIDEO' AND views IS NOT NULL
            """), {"aid": account_id}).fetchall()
            baselines[account_id] = logic.account_baseline([(r[0], r[1]) for r in hist], now)
        snaps = db.execute(text("""
            SELECT fetched_at, views
            FROM ig_trend_post_snapshots WHERE post_id = :pid AND views IS NOT NULL
              AND fetched_at >= :since ORDER BY fetched_at
        """), {"pid": post_id, "since": now - timedelta(hours=72)}).fetchall()
        m = logic.measure_momentum([(r[0], r[1]) for r in snaps], baselines[account_id],
                                   min_velocity=logic.MIN_RISING_VIEW_VELOCITY)
        counts[m["state"]] += 1
        db.execute(text("""
            INSERT INTO trend_opportunities
                (id, post_id, status, momentum_state, momentum, velocity_per_hour,
                 baseline_per_hour, accelerating, created_at, updated_at)
            VALUES (:id, :pid, 'new', :state, :momentum, :velocity, :baseline, :acc, :now, :now)
            ON CONFLICT (post_id) DO UPDATE SET
                momentum_state = EXCLUDED.momentum_state,
                momentum = EXCLUDED.momentum,
                velocity_per_hour = EXCLUDED.velocity_per_hour,
                baseline_per_hour = EXCLUDED.baseline_per_hour,
                accelerating = EXCLUDED.accelerating
        """), {"id": str(uuid.uuid4()), "pid": post_id, "state": m["state"],
               "momentum": m["momentum"], "velocity": m["velocity"],
               "baseline": baselines[account_id], "acc": m["accelerating"], "now": now})
    db.commit()
    return counts


_embedder = None


def _get_embedder():
    global _embedder
    if _embedder is None:
        from sentence_transformers import SentenceTransformer
        _embedder = SentenceTransformer(EMBEDDINGS_MODEL)
    return _embedder


def _release_embedder():
    global _embedder
    _embedder = None
    import gc
    gc.collect()


def _match_opportunities(db, job_id, now) -> int:
    rows = db.execute(text("""
        SELECT o.id, p.theme, p.caption, p.transcript
        FROM trend_opportunities o JOIN ig_trend_posts p ON p.id = o.post_id
        WHERE o.status IN ('new', 'saved') AND p.theme IS NOT NULL
          AND (o.status = 'saved' OR (p.media_type = 'VIDEO' AND p.views >= :min_views))
          AND (o.matched_at IS NULL OR o.matched_theme IS DISTINCT FROM p.theme
               OR (p.transcribed_at IS NOT NULL AND p.transcribed_at > o.matched_at)
               OR o.matched_at < :stale)
        ORDER BY o.matched_at NULLS FIRST
        LIMIT :lim
    """), {"stale": now - timedelta(hours=MATCH_REFRESH_HOURS), "lim": MATCHES_PER_RUN,
           "min_views": VIRAL_MIN_VIEWS}).fetchall()
    if not rows:
        return 0
    from tasks.qdrant_util import get_qdrant, qdrant_retry
    model = _get_embedder()
    qdrant = get_qdrant()
    queries = [logic.build_match_query(theme, caption, transcript) for _, theme, caption, transcript in rows]
    vectors = model.encode(queries, normalize_embeddings=True, show_progress_bar=False)
    matched = 0
    for (opp_id, theme, _, _), vector in zip(rows, vectors):
        found = qdrant_retry(qdrant.search, collection_name="transcripts",
                             query_vector=vector.tolist(), limit=QDRANT_CANDIDATES,
                             with_payload=True)
        hits = [{"media_id": (h.payload or {}).get("media_id"),
                 "segment_id": (h.payload or {}).get("segment_id"),
                 "score": float(h.score)} for h in found]
        ids = sorted({h["media_id"] for h in hits if h["media_id"]})
        assets = {}
        if ids:
            for r in db.execute(text("""
                SELECT id, filename, curator_original_air_date, curator_last_air_date,
                       curator_confirmed_not_aired, duration_seconds
                FROM media_assets
                WHERE id = ANY(:ids) AND COALESCE(editorial_role, 'unclassified') = 'episode'
                  AND status = 'ready'
            """), {"ids": ids}).fetchall():
                assets[r[0]] = r
        best = logic.best_hits_per_asset(hits, set(assets), MATCH_MIN_SCORE, MATCH_EPISODES)
        matches = []
        for hit in best:
            seg = db.execute(text("SELECT start_time, end_time FROM transcript_segments WHERE id = :id"),
                             {"id": hit["segment_id"]}).first()
            if not seg:
                continue
            passage = db.execute(text("""
                SELECT start_time, end_time, text FROM transcript_segments
                WHERE media_id = :mid AND end_time > :lo AND start_time < :hi
                ORDER BY start_time
            """), {"mid": hit["media_id"], "lo": max(0.0, seg[0] - 12.0),
                   "hi": seg[1] + 35.0}).fetchall()
            if not passage:
                continue
            a = assets[hit["media_id"]]
            original = a[2]
            matches.append({
                "media_id": hit["media_id"],
                "title": a[1],
                "score": round(hit["score"], 4),
                "start_time": float(passage[0][0]),
                "end_time": float(passage[-1][1]),
                "text": " ".join(p[2].strip() for p in passage)[:900],
                "air_date": original.isoformat() if original else None,
                "broadcast_status": logic.broadcast_status(original, a[3], a[4], now),
            })
        db.execute(text("""UPDATE trend_opportunities SET matches = CAST(:m AS jsonb),
                           matched_theme = :theme, matched_at = :now WHERE id = :id"""),
                   {"m": json.dumps(matches), "theme": theme, "now": now, "id": opp_id})
        db.commit()
        matched += 1
    _log(db, job_id, f"Matched {matched} opportunities against finished episodes")
    return matched


# ── Task ─────────────────────────────────────────────────────────────────────

def _own_job(db) -> str | None:
    """Beat runs create their own job row so the UI can show the last run.
    Returns None when another run is already active (singleton index)."""
    job_id = str(uuid.uuid4())
    try:
        db.execute(text("""
            DELETE FROM processing_jobs
            WHERE job_type = 'ig_trends' AND media_id IS NULL
              AND status IN ('success', 'error', 'cancelled')
        """))
        db.execute(text("""
            INSERT INTO processing_jobs (id, media_id, job_type, status, logs, retry_count, created_at)
            VALUES (:id, NULL, 'ig_trends', 'pending', '[]'::jsonb, 0, :now)
        """), {"id": job_id, "now": datetime.utcnow()})
        db.commit()
        return job_id
    except Exception:
        db.rollback()
        return None


@celery_app.task(bind=True, name="tasks.ig_trends.monitor_instagram_trends", queue="cpu")
def monitor_instagram_trends(self, job_id: str | None = None, media_id: str | None = None):
    db = get_session()
    try:
        if not job_id:
            job_id = _own_job(db)
            if not job_id:
                return {"skipped": "already running"}
        update_job(db, job_id, status="running", started_at=datetime.utcnow(),
                   progress=2, celery_task_id=self.request.id)
        now = datetime.utcnow()
        problems: list[str] = []
        paused_note: str | None = None

        try:
            _discover_web(db, job_id)
        except Exception as exc:
            db.rollback()
            problems.append(f"discovery: {_safe(exc)}")
            _log(db, job_id, f"Discovery failed: {_safe(exc)}")
        update_job(db, job_id, progress=15)

        meta_ready = bool(META_ACCESS_TOKEN and META_IG_USER_ID)
        if not meta_ready:
            problems.append("Instagram access not configured (META_ACCESS_TOKEN and META_IG_USER_ID)")
            _log(db, job_id, "Validation and polling skipped: Instagram access not configured")
        else:
            with httpx.Client(timeout=HTTP_TIMEOUT) as client:
                try:
                    v = _validate_candidates(db, client, job_id, now)
                    _log(db, job_id, f"Validated {v['checked']} candidates: {v['tracked']} tracked, "
                                     f"{v['rejected']} off-niche, {v['unavailable']} unavailable")
                    if v.get("llm_error"):
                        problems.append(f"account relevance: {v['llm_error']}")
                        _log(db, job_id, f"Account relevance stopped: {v['llm_error']}")
                    update_job(db, job_id, progress=40)
                    p = _poll_tracked(db, client, job_id, now)
                    _log(db, job_id, f"Polled {p['polled']} tracked accounts ({p['failed']} failed); "
                                     f"{p['mentions']} new candidates from @mentions")
                except GraphPaused as exc:
                    db.rollback()
                    left = db.execute(text("""
                        SELECT count(*) FILTER (WHERE status = 'tracked' AND
                                 (last_checked_at IS NULL OR last_checked_at < :fresh)),
                               count(*) FILTER (WHERE status = 'candidate')
                        FROM ig_trend_accounts
                    """), {"fresh": now - timedelta(minutes=90)}).one()
                    paused_note = (f"{exc}. Paused Instagram checks; {left[0]} tracked accounts and "
                                   f"{left[1]} candidates wait for the next run.")
                    _log(db, job_id, paused_note)
                except GraphStop as exc:
                    db.rollback()
                    problems.append(_safe(exc))
                    _log(db, job_id, _safe(exc))
                except Exception as exc:
                    db.rollback()
                    problems.append(f"instagram: {_safe(exc)}")
                    _log(db, job_id, f"Instagram stage failed: {_safe(exc)}")
        update_job(db, job_id, progress=55)

        try:
            with httpx.Client(timeout=IG_DOWNLOAD_TIMEOUT) as dl_client:
                tx = _transcribe_viral_posts(db, dl_client, job_id, now)
            if any(tx.values()):
                _log(db, job_id,
                     f"Whisper transcribed {tx['ready']} viral videos "
                     f"({tx['empty']} no speech, {tx['unavailable']} no video URL, {tx['failed']} failed)")
        except Exception as exc:
            db.rollback()
            problems.append(f"whisper: {_safe(exc)}")
            _log(db, job_id, f"Viral video transcription failed: {_safe(exc)}")
        finally:
            _release_whisper()
        update_job(db, job_id, progress=65)

        try:
            n = _score_recent_posts(db, job_id, now)
            _log(db, job_id, f"Scored {n} recent posts for relevance")
        except Exception as exc:
            db.rollback()
            problems.append(f"relevance: {_safe(exc)}")
            _log(db, job_id, f"Post relevance scoring failed: {_safe(exc)}")
        update_job(db, job_id, progress=75)

        counts = _update_opportunities(db, now)
        _log(db, job_id, "Opportunities: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
        update_job(db, job_id, progress=82)

        try:
            _match_opportunities(db, job_id, now)
        except Exception as exc:
            db.rollback()
            problems.append(f"library matching: {_safe(exc)}")
            _log(db, job_id, f"Library matching failed: {_safe(exc)}")
        finally:
            _release_embedder()

        if problems:
            raise RuntimeError("; ".join(problems))
        # A rate-limit pause is expected under Meta's hourly budget: the run
        # succeeds, the note explains the deferral, polling resumes next run.
        update_job(db, job_id, status="success", progress=100, finished_at=datetime.utcnow(),
                   error_message=paused_note)
        return {"ok": True, **counts}
    except Exception as exc:
        db.rollback()
        if job_id:
            update_job(db, job_id, status="error", error_message=_safe(exc)[:500],
                       finished_at=datetime.utcnow())
        raise
    finally:
        db.close()
