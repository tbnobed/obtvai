"""Classify the asset itself, never its parent production or its filename."""
import re
from .commands.import_curator_workbook import _field_values

# Match editorial *folder components*, not a file name or a show title.
SOURCE_FOLDER = re.compile(
    r'(?:spot |truck |bts )?b[ -]?roll(?:[ -]+(?:seg|part) \d+)?'
    r'|(?:raw|source|camera|stock|interview) footage|camera originals|raw cameras?|dailies|iso cameras?'
    r'|cam(?:era)?[ _-]+(?:[a-z]|[0-9]{1,2})|(?:[a-z]|[0-9]{1,2})[ _-]+cam(?:[ -]+brl)?', re.I)

EPISODE_FOLDER = re.compile(r'(?:finished|final|completed|broadcast) episodes?|episode masters?', re.I)


def curator_role(payload):
    paths = _field_values(payload, ('FolderPath',))
    parts = [v.strip() for path in paths for v in re.split(r'[\\/]', path)]
    source = any(SOURCE_FOLDER.fullmatch(v) for v in parts)
    content = {v.strip().casefold() for v in _field_values(payload, ('TBN_BXFContentType',))}
    episode = any(EPISODE_FOLDER.fullmatch(v) for v in parts) or (
        content == {'programcontent'} and any(v.strip() for v in _field_values(payload, ('TBN_EpisodeTitle',))))
    # A copy of conflicting metadata must not silently turn a source into an episode.
    role = 'unclassified' if source == episode else 'source' if source else 'episode'
    statuses = {v.strip().casefold() for v in _field_values(payload, ('AssetStatus',))}
    confirmed_not_aired = role == 'episode' and statuses in ({'not aired'}, {'never aired'}, {'unaired'})
    return role, confirmed_not_aired
