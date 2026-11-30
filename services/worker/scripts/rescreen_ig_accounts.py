"""One-off: re-judge tracked Instagram accounts with the stricter screening rules.

Uses the stored bio and captions (no Meta API calls). Accounts editors added by
hand are left alone. Accounts that fail become "rejected"; editors can restore
any of them from the Discovered accounts tab. Viral posts are queued for
rescoring so crude posts drop out on the next Trends run.

Run inside the worker-cpu container:  cd /worker && python3 scripts/rescreen_ig_accounts.py [--dry-run]
"""
import sys
from datetime import datetime

from sqlalchemy import text

sys.path.insert(0, "/worker")
from db import get_session  # noqa: E402
from tasks import ig_trends as t  # noqa: E402

DRY = "--dry-run" in sys.argv


def main():
    with get_session() as db:
        accounts = db.execute(text("""
            SELECT id, username, name, biography, followers FROM ig_trend_accounts
            WHERE status = 'tracked' AND origin <> 'manual' ORDER BY followers DESC NULLS LAST
        """)).fetchall()
        kept, rejected, failed = 0, [], 0
        for i, (aid, username, name, bio, followers) in enumerate(accounts, 1):
            captions = [r[0] for r in db.execute(text("""
                SELECT caption FROM ig_trend_posts WHERE account_id = :a AND COALESCE(btrim(caption), '') <> ''
                ORDER BY posted_at DESC NULLS LAST LIMIT 10"""), {"a": aid}).fetchall()]
            try:
                data = t._llm_json(t.ACCOUNT_SCREEN_PROMPT,
                                   t._account_evidence(username, name, bio, followers, captions), max_tokens=300)
                score, reason = t.logic.account_verdict(data)
            except Exception as exc:
                failed += 1
                print(f"[{i}/{len(accounts)}] @{username}: check failed ({t._safe(exc)}); left tracked", flush=True)
                continue
            if score >= t.ACCOUNT_TRACK_THRESHOLD:
                kept += 1
                continue
            rejected.append((username, followers, score, reason))
            print(f"[{i}/{len(accounts)}] REJECT @{username} ({followers or 0:,} followers) {score:.0f}: {reason}", flush=True)
            if not DRY:
                db.execute(text("""UPDATE ig_trend_accounts SET status = 'rejected', relevance = :s,
                                   relevance_reason = :r WHERE id = :id AND status = 'tracked'"""),
                           {"s": score, "r": reason, "id": aid})
                db.commit()
        if not DRY:
            n = db.execute(text("""
                UPDATE ig_trend_posts p SET scored_at = NULL FROM ig_trend_accounts a
                WHERE a.id = p.account_id AND a.status = 'tracked'
                  AND p.media_type = 'VIDEO' AND p.views >= :v
            """), {"v": t.VIRAL_MIN_VIEWS}).rowcount
            gone = t._update_opportunities(db, datetime.utcnow())
            db.commit()
            print(f"Queued {n} viral posts for rescoring; opportunity states now {gone}")
        print(f"DONE checked={len(accounts)} kept={kept} rejected={len(rejected)} failed={failed} dry_run={DRY}")


if __name__ == "__main__":
    main()
