"""Refresh verified editorial metadata by exact Curator ID. Dry run unless --apply."""
import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import quote, urljoin
from sqlalchemy import text
from ..database import AsyncSessionLocal
from ..asset_editorial_role import curator_role
from .import_curator_workbook import CuratorClient, _field_values


def one_date(payload, key):
    values = set(_field_values(payload, (key,)))
    if len(values) != 1:
        return None
    try:
        value = datetime.fromisoformat(values.pop().replace('Z', '+00:00'))
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    except ValueError:
        return None


async def run(args):
    # No filename is used to classify a role. The prefix only bounds the sync.
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(text("""SELECT id, curator_asset_id FROM media_assets
            WHERE curator_asset_id IS NOT NULL AND id > :after AND
            (strpos(lower(filename), lower(:prefix))>0 OR strpos(lower(original_path), lower(:prefix))>0)
            ORDER BY id LIMIT :lim"""), {'prefix':args.contains, 'after':args.after, 'lim':args.limit})).all()
    client = CuratorClient(); counts = Counter()
    try:
        client._authenticate()
        for mid, aid in rows:
            response = client.http.get(urljoin(client.base_url, 'api/v1/assets/'+quote(aid,safe='')),
                                       headers={'Authorization':'Bearer '+client._access_token})
            if response.status_code == 404:
                counts['missing_in_curator'] += 1; continue
            response.raise_for_status(); payload=response.json()
            if _field_values(payload, ('Id',)) != [aid]:
                raise ValueError('Curator identity mismatch; stopped without updating this record')
            role, not_aired = curator_role(payload)
            if args.apply:
                async with AsyncSessionLocal() as db:
                    await db.execute(text("""UPDATE media_assets SET editorial_role=:role,
                        curator_confirmed_not_aired=:unaired, curator_original_air_date=:original,
                        curator_last_air_date=:last, curator_air_info_fetched_at=:checked
                        WHERE id=:mid AND curator_asset_id=:aid"""), dict(role=role, unaired=not_aired,
                        original=one_date(payload,'TBN_OriginalAirDate'), last=one_date(payload,'TBN_LastAirDate'),
                        checked=datetime.utcnow(),mid=mid,aid=aid)); await db.commit()
            counts[role] += 1
    finally:
        client.close()
        print(dict(counts), 'applied' if args.apply else 'dry run')
    if rows: print('Last scanned media ID:',rows[-1][0])


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--contains',default='PRS_');p.add_argument('--after',default='');p.add_argument('--limit',type=int,default=600);p.add_argument('--apply',action='store_true');a=p.parse_args()
    if not 1 <= a.limit <= 1000: p.error('limit must be 1..1000')
    asyncio.run(run(a))
