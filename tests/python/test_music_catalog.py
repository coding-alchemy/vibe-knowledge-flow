import json

import pytest

from vkf.model.common import VkfError
from vkf.music.catalog import load_catalog, search_catalog


def test_catalog_identity(tmp_path):
    path = tmp_path / "catalog.json"
    track = {
        "id": "B", "title": "Quiet Piano", "sourceUrl": "https://example.com/album",
        "licenseId": "CC0-1.0", "licenseUrl": "https://example.com/license",
    }
    tracks = [track, track | {"id": "A", "creator": "K", "tags": ["warm"]},
              track | {"id": "C", "creator": "M"}]
    path.write_text(json.dumps({"schemaVersion": 1, "tracks": tracks}))
    catalog = load_catalog(path)
    assert [track.id for track in search_catalog(catalog, "")] == ["A", "B", "C"]
    assert [track.id for track in search_catalog(catalog, "WARM piano k")] == ["A"]
    assert "creator" not in catalog.tracks[0].model_dump(by_alias=True)
    path.write_text(json.dumps({"schemaVersion": 1, "tracks": [track, track]}))
    with pytest.raises(VkfError, match="MUSIC_CATALOG_INVALID"):
        load_catalog(path)
