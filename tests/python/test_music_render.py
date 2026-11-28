
import pytest

from music_fixtures import music_source, read_pcm
from test_music_assets import adopt
from vkf.model.common import VkfError
from vkf.music import render
from vkf.music.credits import music_credits
from vkf.music.models import MusicPlacement, MusicRequest, SampleRange
from vkf.music.render import render_music


@pytest.fixture
def track(tmp_path):
    frames = [(1000, -500)] * 4800 + [(2000, -750)] * 1600
    root = tmp_path / "assets"
    asset = adopt(*music_source(tmp_path / "source", frames), root)
    return root, asset


def request(asset, length=3200, **kwargs):
    return MusicRequest(schema_version=1, total_samples=length, placements=[
        MusicPlacement(id="a", music=asset, start_sample=0, end_sample=length, gain_db=0, **kwargs),
    ])


def test_stereo_and_range(tmp_path, track):
    root, asset = track
    req = request(asset)
    req.range = SampleRange(start_sample=800, end_sample=2400)
    result = render_music(req, root, tmp_path / "out")
    assert result.audio.total_samples == 1600
    assert read_pcm(tmp_path / "out" / result.audio.path) == [(1000, -500)] * 1600
    assert (tmp_path / "out" / result.audio.path).stat().st_size == 44 + 6400


def test_global_slice_matches(tmp_path, track, monkeypatch):
    root, asset = track
    req = request(asset, 18000, loop=True, loop_crossfade_samples=1600, fade_in_samples=1700,
                  fade_out_samples=4500, ducking_db=-12)
    req.placements[0].start_sample = 1000
    req.speech_intervals = [SampleRange(start_sample=9300, end_sample=11000)]
    full = render_music(req, root, tmp_path / "full")
    full_pcm = read_pcm(tmp_path / "full" / full.audio.path)
    assert full_pcm[999:1002] == [(0, 0), (0, 0), (1, 0)]
    req.range = SampleRange(start_sample=4800, end_sample=9600)
    monkeypatch.setattr(render, "_BLOCK", 191)
    part = render_music(req, root, tmp_path / "part")
    assert read_pcm(tmp_path / "part" / part.audio.path) == full_pcm[4800:9600]


def test_duck_at_zero(tmp_path, track):
    root, asset = track
    req = request(asset, 25600, loop=True, ducking_db=-20, source_end_sample=4800)
    req.speech_intervals = [SampleRange(start_sample=0, end_sample=4800)]
    result = render_music(req, root, tmp_path / "out")
    pcm = read_pcm(tmp_path / "out" / result.audio.path)
    assert pcm[0] == (100, -50)
    assert pcm[24000] == (1000, -500)


def test_envelope_bounds(tmp_path, track):
    root, asset = track
    req = request(asset, 39000, loop=True, source_end_sample=4800,
                  fade_in_samples=1, fade_out_samples=1, ducking_db=-20)
    req.speech_intervals = [
        SampleRange(start_sample=1000, end_sample=2000), SampleRange(start_sample=13999, end_sample=15000),
        SampleRange(start_sample=27000, end_sample=28000),
    ]
    result = render_music(req, root, tmp_path / "out")
    pcm = read_pcm(tmp_path / "out" / result.audio.path)
    assert pcm[0] == pcm[-1] == (0, 0)
    assert pcm[8000] == (100, -50)
    assert pcm[19000][0] > 100
    assert pcm[26999][0] == 100


@pytest.mark.parametrize("case", ["short", "crossfade", "range", "overlap", "clipping"])
def test_music_invalid_ranges_and_clipping(tmp_path, track, case):
    root, asset = track
    req = request(asset)
    if case == "short":
        req.placements[0].source_end_sample = 1200
    if case == "crossfade":
        req.placements[0].loop = True
        req.placements[0].loop_crossfade_samples = 3200
    if case == "range":
        req.range = SampleRange(start_sample=1, end_sample=5000)
    if case == "overlap":
        req.placements.append(req.placements[0].model_copy(update={"id": "b"}))
    if case == "clipping":
        req.placements[0].gain_db = 60
    with pytest.raises(VkfError, match="AUDIO_CLIPPING" if case == "clipping" else "MUSIC_REQUEST"):
        render_music(req, root, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_music_credits_ranges(tmp_path, track):
    root, asset = track
    other = adopt(*music_source(tmp_path / "other", [(500, -200)] * 4800, title="Other"), root)
    req = request(asset, 6400, loop=True)
    req.placements[0].end_sample = 3200
    req.placements.append(req.placements[0].model_copy(update={
        "id": "b", "music": other, "start_sample": 3200, "end_sample": 6400, "loop": False,
    }))
    req.range = SampleRange(start_sample=800, end_sample=2400)
    text = music_credits(req, root)
    used, library = text.split("## 工程素材")
    assert "Fixture" in used and "Other" not in used and "循环" in used
    assert "Fixture" in library and "Other" in library
    result = render_music(req, root, tmp_path / "out")
    assert result.used_assets == [asset]
    assert (tmp_path / "out" / result.credits.path).read_text() == text
