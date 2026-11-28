import json
import wave

import pytest

from music_fixtures import music_project
from vkf.build.completed import build_audio_ref
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.model.common import FrameRange, VkfError
from vkf.model.film import parse_film
from vkf.project.edit import read_draft, save_draft
from vkf.themes import load_theme
from vkf.timeline.compile import compile_timeline


def test_film_music_request(tmp_path):
    from vkf.timeline.music import build_music_request

    _, draft = music_project(tmp_path / "project", narration=True)
    wire = json.loads(draft.bytes)
    track = wire["tracks"][0]
    track["end"] = track["end"] | {"edge": "end", "offsetFrames": 0}
    track.update(loop=True, loopCrossfadeFrames=1, fadeInFrames=1, duckingDb=-8)
    film = parse_film(json.dumps(wire).encode())
    timeline = compile_timeline(film, load_theme("warm-paper"))
    req = build_music_request(timeline, FrameRange(start_frame=1, end_frame=4))
    assert req.total_samples == 8000
    assert (req.placements[0].start_sample, req.placements[0].end_sample) == (1600, 8000)
    assert (req.range.start_sample, req.range.end_sample) == (1600, 6400)
    assert [(x.start_sample, x.end_sample) for x in req.speech_intervals] == [(0, 3210)]
    assert req.placements[0].loop_crossfade_samples == req.placements[0].fade_in_samples == 1600
    from factories import make_audio_project
    longer = make_audio_project(tmp_path / "longer", total_samples=6200)
    resized = wire | {"segments": json.loads((longer / "film.json").read_bytes())["segments"]}
    extended = compile_timeline(parse_film(json.dumps(resized).encode()), load_theme("warm-paper"))
    assert extended.music[0].end_sample == 9600
    assert extended.music[0].music == req.placements[0].music
    wire["tracks"].append(track | {"id": "overlap"})
    with pytest.raises(VkfError, match="MUSIC_PLACEMENT_INVALID"):
        compile_timeline(parse_film(json.dumps(wire).encode()), load_theme("warm-paper"))


def test_music_only_and_silent_subrange(tmp_path):
    project, _ = music_project(tmp_path / "project")
    span = FrameRange(start_frame=3, end_frame=5)
    build = run_build(project, BuildOptions(range=span, draft=True))
    directory = project / "builds" / build.build_id
    assert "audio" in build.stages and "silence" not in build.stages
    assert (directory / "subtitles.srt").read_bytes() == b""
    assert build_audio_ref(directory, build).channels == 2
    with wave.open(str(directory / "mix.wav"), "rb") as pcm:
        assert pcm.readframes(3200) == bytes(12800)
    assert build.media.audio_channels == 2 and not build.media.decode_errors


def test_workflow_uses_music_api(tmp_path, monkeypatch):
    from vkf.build import media
    from vkf.music.render import render_music
    from vkf.timeline.music import build_music_request

    project, draft = music_project(tmp_path / "project")
    timeline = compile_timeline(draft.film, load_theme("warm-paper"))
    span = FrameRange(start_frame=1, end_frame=4)
    req = build_music_request(timeline, span)
    standalone = tmp_path / "standalone"
    expected = render_music(req, project, standalone)
    calls = []

    def capture(request, *args):
        calls.append(request)
        return render_music(request, *args)

    monkeypatch.setattr(media, "render_music", capture)
    path = tmp_path / "mix.wav"
    actual = media.write_mixed_audio(path, timeline, project, span)
    assert calls == [req]
    assert actual.sha256 == expected.audio.sha256
    assert path.read_bytes() == (standalone / "bgm.wav").read_bytes()


def test_music_resources_in_revision(tmp_path):
    from vkf.build.runtime import RUNTIME_ROOT
    from vkf.music.assets import inspect_music
    from vkf.music.models import MusicAsset
    from vkf.project.snapshot import freeze_input

    project, draft = music_project(tmp_path / "project")
    track = draft.film.tracks[0]
    snapshot = freeze_input(project, BuildOptions(), RUNTIME_ROOT)
    refs = inspect_music(MusicAsset(audio=track.asset, provenance=track.license_ref), project).files
    assert all(ref in snapshot.resources for ref in refs)
    for ref in refs:
        path = project / ref.path
        original = path.read_bytes()
        path.write_bytes(original + b"!")
        with pytest.raises(VkfError, match="MUSIC_ASSET"):
            freeze_input(project, BuildOptions(), RUNTIME_ROOT)
        path.write_bytes(original)

    film = json.loads(draft.bytes)
    from test_music_assets import adopt
    source = tmp_path / "project-music-source"
    (source / "evidence.html").write_text("<p>Updated synthetic source evidence</p>")
    replacement = adopt(source / "original.wav", source / "metadata.json", project / "music")
    film["tracks"][0].update(
        asset=replacement.audio.model_dump(by_alias=True) | {"path": f"music/{replacement.audio.path}"},
        licenseRef=replacement.provenance.model_dump(by_alias=True) | {"path": f"music/{replacement.provenance.path}"},
    )
    changed = save_draft(project, draft.sha256, json.dumps(film).encode())
    assert changed.film.segments == draft.film.segments
    assert freeze_input(project, BuildOptions(), RUNTIME_ROOT).revision_id != snapshot.revision_id
    assert inspect_music(MusicAsset(audio=track.asset, provenance=track.license_ref), project).files == refs


def test_music_change_reuses_frames_and_resumes_frozen(tmp_path):
    from vkf.build.resume import resume_build

    project, draft = music_project(tmp_path / "project")
    opts = BuildOptions(range=FrameRange(start_frame=1, end_frame=4))
    first = run_build(project, opts)
    initial = build_audio_ref(project / "builds" / first.build_id, first)
    film = json.loads(draft.bytes)
    film["tracks"][0]["gainDb"] = -9
    save_draft(project, read_draft(project).sha256, json.dumps(film).encode())
    second = run_build(project, opts)
    mixed = build_audio_ref(project / "builds" / second.build_id, second)
    assert second.revision_id != first.revision_id and mixed.sha256 != initial.sha256
    assert second.rebuild_plan.reused_group_ids
    resumed = resume_build(project, first.build_id)
    assert build_audio_ref(project / "builds" / resumed.build_id, resumed) == initial
