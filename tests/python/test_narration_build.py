import wave

from factories import make_audio_project
from vkf.build.media import write_narration
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.model.common import FrameRange
from vkf.project.edit import read_draft
from vkf.themes import load_theme
from vkf.timeline.compile import compile_timeline


def test_pcm_clips_inside_phrase(tmp_path):
    project = make_audio_project(tmp_path / "project")
    film = read_draft(project).film
    timeline = compile_timeline(film, load_theme(film.settings.theme_id))
    output = tmp_path / "clip.wav"
    asset = write_narration(output, timeline, project, FrameRange(start_frame=1, end_frame=4))
    with wave.open(str(project / timeline.sounds[0].audio.path), "rb") as wav:
        expected = wav.readframes(3210)[3200:] + bytes(3190 * 2)
    with wave.open(str(output), "rb") as wav:
        assert wav.readframes(4800) == expected
    assert asset.total_samples == 4800


def test_narration_silent_subrange(tmp_path):
    project = make_audio_project(tmp_path / "project")
    manifest = run_build(project, BuildOptions(range=FrameRange(start_frame=3, end_frame=5), draft=True))
    assert "audio" in manifest.stages and "silence" not in manifest.stages
    build_dir = project / "builds" / manifest.build_id
    with wave.open(str(build_dir / "narration.wav"), "rb") as wav:
        assert wav.readframes(3200) == bytes(6400)
    assert (build_dir / "subtitles.srt").read_bytes() == b""
    assert manifest.media is not None and manifest.media.decode_errors == []


def test_narration_audio_stage_excludes_silence_stage(tmp_path):
    from vkf.build.completed import is_completed
    from vkf.build.models import read_build_manifest
    from vkf.model.common import VkfError
    import json
    import pytest

    project = make_audio_project(tmp_path / "project")
    manifest = run_build(project, BuildOptions(range=FrameRange(start_frame=1, end_frame=2)))
    assert is_completed(manifest)
    directory = project / "builds" / manifest.build_id
    path = directory / "manifest.json"
    data = json.loads(path.read_bytes())
    data["stages"]["silence"] = data["stages"]["audio"]
    path.write_text(json.dumps(data))
    with pytest.raises(VkfError, match="BUILD_MANIFEST_INVALID"):
        read_build_manifest(directory)
