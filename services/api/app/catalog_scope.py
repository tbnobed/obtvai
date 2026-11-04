"""Optional immutable audited catch-up list. Invalid scope must fail closed."""
import csv
import os
from datetime import datetime
from functools import lru_cache
from zoneinfo import ZoneInfo


@lru_cache(maxsize=4)
def load_scope(path):
    with open(path, newline="") as source:
        rows = list(csv.DictReader(source))
    if not rows:
        raise ValueError("Catalog scope is empty")
    dated = {}
    for row in rows:
        asset_id = row["curator_asset_id"].strip()
        air = datetime.fromisoformat(row["original_air_date"].replace("Z", "+00:00"))
        if not asset_id or asset_id in dated or air.tzinfo is None:
            raise ValueError("Catalog scope contains missing/duplicate IDs or ambiguous dates")
        if air.astimezone(ZoneInfo("America/Los_Angeles")).year != 2026:
            raise ValueError("Catch-up scope must contain only original-air-year 2026")
        if air > datetime.now(air.tzinfo):
            raise ValueError("Catch-up scope cannot contain future air dates")
        dated[asset_id] = air
    return tuple(sorted(dated, key=lambda asset_id: (dated[asset_id], asset_id)))


def scoped_ids():
    path = os.getenv("CURATOR_CATALOG_SCOPE_CSV")
    return load_scope(path) if path else None
