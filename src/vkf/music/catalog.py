from pathlib import Path

from pydantic import ValidationError

from ..model.common import json_pointer
from .errors import music_error
from .models import CatalogTrack, MusicCatalog


def load_catalog(path: Path) -> MusicCatalog:
    try:
        return MusicCatalog.model_validate_json(path.read_bytes(), by_alias=True, by_name=False)
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_context=False)[0]
        location = json_pointer(*first["loc"]) or "/tracks"
        raise music_error("MUSIC_CATALOG_INVALID", path, f"Invalid catalog at {location}: {first['type']}") from None
    except OSError:
        raise music_error("MUSIC_CATALOG_INVALID", path, "Cannot read catalog") from None


def search_catalog(catalog: MusicCatalog, query: str) -> list[CatalogTrack]:
    terms = query.casefold().split()
    matches = []
    for track in catalog.tracks:
        text = " ".join([track.title, track.creator or "", *track.tags]).casefold()
        if all(term in text for term in terms):
            matches.append(track)
    return sorted(matches, key=lambda track: track.id)
