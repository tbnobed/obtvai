"""SQL expressions shared by the media list and its original air date column."""
from datetime import datetime
from sqlalchemy import DateTime, case, cast, func, or_


def library_air_order(media, catalog, sort):
    # Cataloged assets may never have been opened in the player. Use the
    # local Curator snapshot, never a per-asset Gateway request on list reads.
    values = func.coalesce(catalog.metadata_snapshot['TBN_OriginalAirDate']['values'],
                           catalog.metadata_snapshot['metadata']['TBN_OriginalAirDate']['values'])
    raw = values[0].astext
    valid = (func.jsonb_typeof(values) == 'array') & (values[1].astext.is_(None)) & raw.op('~')(
        r'^[0-9]{4}-[0-9]{2}-[0-9]{2}($|T)') & func.pg_input_is_valid(raw, 'timestamp without time zone')
    snapshot = case((valid, cast(raw, DateTime)))
    original = func.coalesce(media.curator_original_air_date, snapshot)
    newest = original.desc().nulls_last()
    if sort in ('aired_first', 'not_aired_first'):
        now = datetime.utcnow()
        aired = case((or_(original <= now, media.curator_last_air_date <= now), 1), else_=0)
        return original, [aired.desc() if sort == 'aired_first' else aired.asc(), newest]
    if sort in (None, 'air_date_desc', 'air_date_asc'):
        return original, [original.asc().nulls_last() if sort == 'air_date_asc' else newest]
    return original, []
