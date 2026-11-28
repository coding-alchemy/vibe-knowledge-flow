import json
import subprocess
import sys

import pytest

from vkf.model.common import VkfError
from vkf.music.cli import resolve_catalog_path


def test_search_config_is_private(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / "config"
    config.write_text('{"bgm":{"catalogPath":"catalog.json"},"credentials":{"API_KEY":"fixture-secret"}}')
    assert resolve_catalog_path(None, config) == tmp_path / "catalog.json"
    assert resolve_catalog_path(tmp_path / "override.json", config) == tmp_path / "override.json"
    for raw in ('{"credentials":"fixture-secret"', '{"bgm":{"catalogPath":["fixture-secret"]}}'):
        config.write_text(raw)
        with pytest.raises(VkfError) as exc:
            resolve_catalog_path(None, config)
        assert "fixture-secret" not in str(exc.value)
        assert exc.value.__cause__ is None
        assert exc.value.__suppress_context__ or exc.value.__context__ is None


def test_search_without_project(tmp_path):
    catalog = tmp_path / "catalog.json"
    catalog.write_text('{"schemaVersion":1,"tracks":[]}')
    args = ["search", "--query", "", "--catalog", str(catalog)]
    for module, command in (("vkf.music", []), ("vkf", ["music"])):
        result = subprocess.run([sys.executable, "-m", module, *command, *args], cwd=tmp_path,
                                capture_output=True, text=True, check=True)
        assert json.loads(result.stdout) == []


def test_import_cli_without_film(tmp_path):
    from music_fixtures import music_source
    from test_music_assets import adopt

    source, metadata = music_source(tmp_path, [(600, -300)] * 2400)
    root = tmp_path / "assets"
    command = [sys.executable, "-m", "vkf.music", "import", "--file", str(source),
               "--metadata", str(metadata), "--asset-root", str(root)]
    raw = source.read_bytes()
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == adopt(source, metadata, root).model_dump(mode="json", by_alias=True)
    assert source.read_bytes() == raw
