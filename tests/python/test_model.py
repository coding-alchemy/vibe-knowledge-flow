import json
from collections.abc import Callable
from typing import Any

import pytest

from factories import film_data
from vkf.model.capabilities import audio_diagnostics, capabilities, require_silent
from vkf.model.common import VkfError
from vkf.model.film import parse_film


def test_v2_has_no_required_provider():
    film = parse_film(json.dumps(film_data("silent")).encode())
    assert film.schema_version == 2
    assert "voice" not in film.settings.model_dump(by_alias=True)
    assert audio_diagnostics(film) == []
    require_silent(film)
    assert capabilities().model_dump(by_alias=True) == dict(
        speechSynthesis=True, recordedNarration=True,
        backgroundMusic=True, soundEffects=False,
    )


@pytest.mark.parametrize(("case", "paths"), [
    ("speech", ["/segments/0/kind"]),
    ("recording", ["/segments/0/kind", "/segments/0/recording"]),
    ("sfx", ["/tracks/0"]),
    ("action-sfx", ["/actions/0/sfxAssetPath"]),
])
def test_audio_is_explicitly_unavailable(case, paths):
    film = parse_film(json.dumps(film_data(case)).encode())
    issues = audio_diagnostics(film)
    assert [issue.path for issue in issues] == paths
    assert all(d.code == "AUDIO_FEATURE_NOT_IMPLEMENTED" and d.ids for d in issues)
    with pytest.raises(VkfError) as caught:
        require_silent(film)
    assert caught.value.diagnostics == issues


@pytest.mark.parametrize("frames", ["30", True, 2**53, -1, 1.5])
def test_strict_frame_numbers(frames):
    data = film_data("silent")
    data["segments"][0]["durationFrames"] = frames
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    assert caught.value.diagnostics[0].path == "/segments/0/durationFrames"


@pytest.mark.parametrize("invalid", [float("inf"), float("-inf"), float("nan")])
def test_nonfinite_is_rejected_even_inside_custom_data(invalid):
    data = film_data("silent")
    data["entities"][0]["data"]["nested/key"] = [{"~test": invalid}]
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    assert caught.value.diagnostics[0].path == "/entities/0/data/nested~1key/0/~0test"


@pytest.mark.parametrize(("change", "code", "path"), [
    (lambda f: f["entities"].append(f["entities"][0]), "DUPLICATE_ID", "/entities/6/id"),
    (lambda f: f["actions"][0].update(entityId="absent"), "MISSING_REFERENCE", "/actions/0/entityId"),
    (lambda f: f["entities"][0].update(parentId="token"), "PARENT_CYCLE", "/entities/0/parentId"),
    (lambda f: f["entities"][1]["data"].update(attachTo="label"), "SCENE_CYCLE", "/entities/1/data/attachTo"),
    (lambda f: f["entities"][4]["data"].update(fromId="absent"), "MISSING_REFERENCE", "/entities/4/data/fromId"),
    (lambda f: f["shots"][0]["start"].update(edge="audioEnd"), "INVALID_TIME_REFERENCE", "/shots/0/start/edge"),
    (lambda f: f["actions"][0]["start"].update(edge="end"), "INVALID_TIME_REFERENCE", "/actions/0/start/edge"),
    (lambda f: f["units"][0]["sourceRefs"][0].update(startOffset=20, endOffset=20),
     "INVALID_RANGE", "/units/0/sourceRefs/0/endOffset"),
    (lambda f: f["units"][0]["sourceRefs"][0].update(sha256="d" * 64),
     "SOURCE_HASH_MISMATCH", "/units/0/sourceRefs/0/sha256"),
])
def test_graph_diagnostics(change: Callable[[dict[str, Any]], None], code: str, path: str):
    data = film_data("silent")
    change(data)
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    assert (code, path) in [(issue.code, issue.path) for issue in caught.value.diagnostics]


def test_recording_evidence_must_match_audio():
    data = film_data("recording")
    data["segments"][0]["recording"]["anchors"]["audioSha256"] = "f" * 64
    with pytest.raises(VkfError):
        parse_film(json.dumps(data).encode())


@pytest.mark.parametrize("version", [1, 2.5, True])
def test_schema_version_error(version):
    data = film_data("silent")
    data["schemaVersion"] = version
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    assert caught.value.diagnostics[0].code == "SCHEMA_VERSION"


def test_large_integer_that_overflows_javascript_is_rejected():
    data = film_data("silent")
    data["entities"][0]["data"]["huge"] = 10**400
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    assert caught.value.diagnostics[0].path == "/entities/0/data/huge"


@pytest.mark.parametrize("first", ["NaN", "1e400", "1"])
def test_duplicate_schema_version_cannot_hide_invalid_input(first):
    raw = json.dumps(film_data("silent")).replace('"schemaVersion": 2', f'"schemaVersion": {first}, "schemaVersion": 2')
    with pytest.raises(VkfError) as caught:
        parse_film(raw.encode())
    assert caught.value.diagnostics[0].code == "INVALID_RECORD"
    assert "schemaVersion" in caught.value.diagnostics[0].message


@pytest.mark.parametrize("bad_key", [False, True])
def test_escaped_lone_surrogate_is_rejected_in_data_value_or_key(bad_key):
    data = film_data("silent")
    data["entities"][0]["data"] = {"\ud800": "value"} if bad_key else {"value": "\udfff"}
    with pytest.raises(VkfError) as caught:
        parse_film(json.dumps(data).encode())
    expected = "/entities/0/data" if bad_key else "/entities/0/data/value"
    assert caught.value.diagnostics[0].path == expected


def test_escaped_surrogate_pair_round_trips_as_unicode():
    data = film_data("silent")
    data["entities"][0]["data"] = {"😀": "😀"}
    result = parse_film(json.dumps(data).encode()).model_dump_json(by_alias=True)
    assert json.loads(result)["entities"][0]["data"] == {"😀": "😀"}


def test_old_bgm_placeholder_requires_music_import():
    with pytest.raises(VkfError) as error:
        parse_film(json.dumps(film_data("bgm")).encode())
    assert any(issue.path.endswith("/licenseRef") for issue in error.value.diagnostics)


def test_midnight_theme_uses_a_dark_palette_and_existing_font():
    from vkf.themes import load_theme

    data = film_data("silent")
    data["settings"]["themeId"] = "midnight"
    film = parse_film(json.dumps(data).encode())
    theme = load_theme(film.settings.theme_id)
    assert theme.background == "#0d1119"
    assert theme.colors.text == "#eaf0f8"
    assert theme.font_paths == load_theme("clear-diagram").font_paths
