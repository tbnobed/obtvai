"""SQL expressions shared by the media list and its original air date column."""
from datetime import datetime
from sqlalchemy import DateTime, case, cast, func, or_


def library_air_fields(media, catalog, sort):
    # Cataloged assets may never have been opened in the player. Use the
    # local Curator snapshot, never a per-asset Gateway request on list reads.
    values = func.coalesce(catalog.metadata_snapshot['TBN_OriginalAirDate']['values'],
                           catalog.metadata_snapshot['metadata']['TBN_OriginalAirDate']['values'])
    raw = values[0].astext
    valid = (func.jsonb_typeof(values) == 'array') & (values[1].astext.is_(None)) & raw.op('~')(
        r'^[0-9]{4}-[0-9]{2}-[0-9]{2}($|T)') & func.pg_input_is_valid(raw, 'timestamp without time zone')
    snapshot = case((valid, cast(raw, DateTime)))
    original = func.coalesce(media.curator_original_air_date, snapshot)
    role = func.coalesce(media.editorial_role, 'unclassified')
    now = datetime.utcnow()
    status = case((role == 'source', 'not_applicable'),
                  (or_(original <= now, media.curator_last_air_date <= now), 'aired'),
                  ((role == 'episode') & (original > now), 'scheduled'),
                  ((role == 'episode') & media.curator_confirmed_not_aired.is_(True), 'not_aired'),
                  else_='unknown')
    date = case((role != 'source', original))
    newest = date.desc().nulls_last()
    order = []
    if sort in ('aired_first', 'not_aired_first'):
        unaired = status.in_(('not_aired', 'scheduled'))
        primary, secondary = (status == 'aired', unaired) if sort == 'aired_first' else (unaired, status == 'aired')
        order = [case((primary, 0), (secondary, 1), else_=2), newest]
    elif sort in (None, 'air_date_desc', 'air_date_asc'):
        order = [date.asc().nulls_last() if sort == 'air_date_asc' else newest]
    return date, role, status, order
