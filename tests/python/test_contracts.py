import json

import pytest

from factories import film_data
from vkf.model.common import VkfError
from vkf.model.film import parse_film


def test_python_rejects_unknown_settings_field():
    data = film_data("silent")
    data["settings"]["unknownOption"] = True
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    assert caught.value.diagnostics[0].path == "/settings/unknownOption"


def test_optional_fields_are_omitted_and_do_not_accept_null():
    data = film_data("silent")
    film = parse_film(json.dumps(data).encode())
    assert "background" not in film.settings.model_dump(by_alias=True)
    data["settings"]["background"] = None
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    assert caught.value.diagnostics[0].path == "/settings/background"


def test_aliases_keep_json_wire_field_names():
    data = film_data("silent")
    data["settings"]["theme_id"] = data["settings"].pop("themeId")
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    assert {issue.path for issue in caught.value.diagnostics} == {
        "/settings/themeId", "/settings/theme_id",
    }


def test_integral_json_numbers_have_the_same_semantics_as_javascript():
    data = film_data("silent")
    data["segments"][0]["durationFrames"] = 30.0
    film = parse_film(json.dumps(data).encode())
    assert film.segments[0].model_dump(by_alias=True)["durationFrames"] == 30


@pytest.mark.parametrize("path", [
    "/outside.png", "C:/outside.png", "c:local.png", "\\server\\a",
    "https://example.test/asset.svg", "../escape.png", "assets/../../escape.png",
    "assets\\..\\escape.png", "assets\u2028/../escape.png", "assets/a\x00.png",
])
def test_owned_resource_paths_are_portable_and_relative(path):
    data = film_data("bgm")
    data["sources"][0]["snapshotPath"] = path
    data["sources"][0]["imagePaths"] = [path]
    data["entities"][0].update(assetPath=path, drawingPath=path)
    data["actions"][0]["sfxAssetPath"] = path
    track = data["tracks"][0]
    track["asset"].update(path=path, channels=2, sampleRate=48000, totalSamples=1600)
    track["licenseRef"] = {"path": path, "sha256": "c" * 64}
    track.update(sourceStartSample=0, loop=False, loopCrossfadeFrames=0, fadeInFrames=0, fadeOutFrames=0, duckingDb=0)
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    assert {issue.path for issue in caught.value.diagnostics} == {
        "/sources/0/snapshotPath", "/sources/0/imagePaths/0", "/entities/0/assetPath",
        "/entities/0/drawingPath", "/actions/0/sfxAssetPath", "/tracks/0/asset/path", "/tracks/0/licenseRef/path",
    }


@pytest.mark.parametrize("original_path", ["/outside/source.md", "../provenance.md", "C:\\Source\\source.md"])
def test_resource_paths_preserve_valid_spelling_and_external_provenance(original_path):
    path = "./src/.目录/图.. 标.svg"
    data = film_data("bgm")
    data["sources"][0].update(originalPath=original_path, snapshotPath=path, imagePaths=[path])
    data["entities"][0].update(assetPath=path, drawingPath=path)
    data["actions"][0]["sfxAssetPath"] = path
    track = data["tracks"][0]
    track["asset"].update(path=path, channels=2, sampleRate=48000, totalSamples=1600)
    track["licenseRef"] = {"path": path, "sha256": "c" * 64}
    track.update(sourceStartSample=0, loop=False, loopCrossfadeFrames=0, fadeInFrames=0, fadeOutFrames=0, duckingDb=0)
    assert parse_film(json.dumps(data).encode()).model_dump(by_alias=True) == data
