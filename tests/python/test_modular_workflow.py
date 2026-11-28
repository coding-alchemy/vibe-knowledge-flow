import json

import pytest

from factories import make_audio_project, make_drawing_project
from music_fixtures import music_project
from speech_fixtures import speech_config
from test_workflow import _hash, _png_hashes
from vkf.audio.models import phrase_fingerprint
from vkf.audio.speech import prepare_speech
from vkf.audio.task_models import SpeechOptions, SpeechTaskRequest, SpokenPhrase
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.model.common import FrameRange
from vkf.project.audio import adopt_speech
from vkf.project.edit import read_draft, save_draft


@pytest.mark.parametrize("mode", ["silent", "narration", "music", "mixed"])
def test_modular_sound_combinations(tmp_path, monkeypatch, mode):
    def forbidden(*args, **kwargs):
        raise AssertionError("Production must not generate or align")

    monkeypatch.setattr("vkf.audio.speech.synthesize", forbidden)
    monkeypatch.setattr("vkf.audio.speech.align_audio", forbidden)
    root = tmp_path / "project"
    if mode == "silent":
        project = make_drawing_project(root)
    elif mode == "narration":
        project = make_audio_project(root)
    else:
        project, _ = music_project(root, narration=mode == "mixed")
    span = FrameRange(start_frame=0, end_frame=5)
    result = run_build(project, BuildOptions(range=span, draft=True))
    assert result.media and result.media.frame_count == 5 and not result.media.decode_errors
    expected = {"silent": "silence.wav", "narration": "narration.wav", "music": "mix.wav", "mixed": "mix.wav"}
    directory = project / "builds" / result.build_id
    assert {path.name for path in directory.glob("*.wav")} == {expected[mode]}
    assert (directory / "music-credits.md").is_file() == (mode in ("music", "mixed"))
    assert bool((directory / "subtitles.srt").read_bytes()) == (mode in ("narration", "mixed"))


def test_modular_change_scope(tmp_path):
    project, draft = music_project(tmp_path / "project", narration=True)
    task = tmp_path / "task"
    config, preset, log = speech_config(tmp_path, record=True)
    options = SpeechOptions(preset_path=preset, aligner_id="fixture-align", config_path=config)
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="outside", speech_text="两个圆片")])
    initial = prepare_speech(task, request, options)
    assert initial.timing_ready
    mapping = {"outside": "spoken"}
    draft = adopt_speech(project, task, initial.candidate_id, "first", mapping, draft.sha256)
    bound = draft.film.segments[0].recording
    before_fingerprint = bound.phrase_content_sha256
    before_audio = bound.audio.sha256

    def change(edit):
        current = read_draft(project)
        data = json.loads(current.bytes)
        edit(data)
        return save_draft(project, current.sha256, json.dumps(data).encode())

    def build():
        manifest = run_build(project, BuildOptions(range=FrameRange(start_frame=0, end_frame=5), draft=True))
        return manifest, project / "builds" / manifest.build_id

    draft = change(lambda data: data["segments"][0]["phrases"][0].update(displayText="两片"))
    draft = adopt_speech(project, task, initial.candidate_id, "first", mapping, draft.sha256)
    segment = draft.film.segments[0]
    bound = segment.recording
    assert bound.audio.sha256 == before_audio
    assert bound.phrase_content_sha256 == phrase_fingerprint(segment.phrases) != before_fingerprint
    assert log.read_text() == "synthesize\n"
    first, first_dir = build()
    change(lambda data: data["tracks"][0].update(gainDb=-12))
    music, music_dir = build()
    assert music.revision_id != first.revision_id
    assert music.rebuild_plan and music.rebuild_plan.reused_group_ids and not music.rebuild_plan.rebuilt_group_ids
    assert _png_hashes(music_dir) == _png_hashes(first_dir)
    assert _hash(music_dir / "mix.wav") != _hash(first_dir / "mix.wav")
    change(lambda data: data["settings"].update(themeId="clear-diagram"))
    theme, theme_dir = build()
    assert theme.rebuild_plan and theme.rebuild_plan.rebuilt_group_ids and not theme.rebuild_plan.reused_group_ids
    assert _hash(theme_dir / "mix.wav") == _hash(music_dir / "mix.wav")
    assert _png_hashes(theme_dir) != _png_hashes(music_dir)
    assert log.read_text() == "synthesize\n"
    draft = change(lambda data: data["segments"][0]["phrases"][0].update(speechText="一枚新圆片"))
    request = request.model_copy(update={"phrases": [SpokenPhrase(id="outside", speech_text="一枚新圆片")]})
    updated = prepare_speech(task, request, options)
    assert updated.timing_ready and updated.jobs[-1].job_id != initial.jobs[-1].job_id
    adopt_speech(project, task, updated.candidate_id, "first", mapping, draft.sha256)
    assert log.read_text() == "synthesize\nsynthesize\n"
