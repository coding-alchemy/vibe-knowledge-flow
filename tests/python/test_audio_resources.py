import json

import pytest

from factories import FIXTURES, make_audio_project
from vkf.build.models import BuildOptions
from vkf.cli import _publish_timeline
from vkf.model.common import VkfError
from vkf.project.snapshot import freeze_input


def test_stale_recording_rejected_at_consumers(tmp_path):
    project = make_audio_project(tmp_path / "project")
    path = project / "film.json"
    film = json.loads(path.read_bytes())
    film["segments"][0]["phrases"][0]["speechText"] = "新的口播"
    path.write_text(json.dumps(film))
    with pytest.raises(VkfError, match="RECORDING_STALE"):
        _publish_timeline(project)
    with pytest.raises(VkfError, match="RECORDING_STALE"):
        freeze_input(project, BuildOptions(), FIXTURES.parents[2])
    assert not list((project / "builds").glob("*/manifest.json"))


def test_audio_dependencies_frozen(tmp_path):
    project = make_audio_project(tmp_path / "project")
    snapshot = freeze_input(project, BuildOptions(), FIXTURES.parents[2])
    audio = {ref.path for ref in snapshot.resources if ref.path.startswith("audio/")}
    assert audio == {
        "audio/assets/narration.wav", "audio/evidence/fixture/evidence.json",
        "audio/evidence/fixture/raw/timing.json",
    }
    for path in audio:
        assert (snapshot.input_dir / path).read_bytes() == (project / path).read_bytes()
    (project / "audio/evidence/fixture/raw/timing.json").write_bytes(b"tampered")
    with pytest.raises(VkfError, match="RECORDING_INVALID"):
        freeze_input(project, BuildOptions(), FIXTURES.parents[2])
    assert list((project / "builds").iterdir()) == [snapshot.build_dir]


def test_pcm_metadata_must_match_recording(tmp_path):
    project = make_audio_project(tmp_path / "project")
    path = project / "film.json"
    data = json.loads(path.read_bytes())
    data["segments"][0]["recording"]["audio"]["totalSamples"] = 3211
    path.write_text(json.dumps(data))
    with pytest.raises(VkfError, match="RECORDING_INVALID"):
        _publish_timeline(project)
