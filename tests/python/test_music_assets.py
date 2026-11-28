import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest

from music_fixtures import music_source, read_pcm
from vkf.build.runtime import MediaTools
from vkf.model.common import VkfError
from vkf.music import assets
from vkf.music.assets import import_music, inspect_music


def adopt(source, metadata, root):
    tools = MediaTools.resolve()
    return import_music(source, metadata, root, ffmpeg=tools.ffmpeg, ffprobe=tools.ffprobe)


@pytest.mark.parametrize("frame", [(1000, -500), (1000,)])
def test_music_import_stereo_and_mono(tmp_path, frame):
    source, metadata = music_source(tmp_path, [frame] * 2400, 24000)
    root = tmp_path / "assets"
    asset = adopt(source, metadata, root)
    verified = inspect_music(asset, root)
    assert len(verified.files) == 4
    assert (asset.audio.sample_rate, asset.audio.channels, asset.audio.total_samples) == (48000, 2, 4800)
    assert read_pcm(root / asset.audio.path)[1500] == (frame[0], frame[-1])
    assert verified.provenance.peak_dbfs is not None


def test_music_import_damaged(tmp_path):
    source, metadata = music_source(tmp_path, [(300,)] * 2400)
    root = tmp_path / "assets"
    source.write_bytes(source.read_bytes()[:-1000])
    with pytest.raises(VkfError):
        adopt(source, metadata, root)
    assert not root.exists() or list(root.iterdir()) == []


def test_import_identity_and_concurrency(tmp_path):
    source, metadata = music_source(tmp_path, [(300,)] * 2400)
    root = tmp_path / "assets"
    with ProcessPoolExecutor(2) as pool:
        one = pool.submit(adopt, source, metadata, root)
        two = pool.submit(adopt, source, metadata, root)
        first = one.result()
        assert first == two.result()
    assert len(list(root.iterdir())) == 1
    evidence = tmp_path / "evidence.html"
    evidence.write_text("New evidence")
    second = adopt(source, metadata, root)
    assert second != first
    assert inspect_music(first, root).provenance.audio.sha256 == second.audio.sha256


def test_import_changed_input_not_published(tmp_path, monkeypatch):
    source, metadata = music_source(tmp_path, [(300,)] * 2400)
    root = tmp_path / "assets"
    run = assets.subprocess.run

    def change(*args, **kwargs):
        result = run(*args, **kwargs)
        (tmp_path / "evidence.html").write_text("Changed evidence")
        return result

    monkeypatch.setattr(assets.subprocess, "run", change)
    with pytest.raises(VkfError, match="MUSIC_IMPORT"):
        adopt(source, metadata, root)
    assert list(root.iterdir()) == []


@pytest.mark.parametrize("paths", [["../outside"], ["/absolute"], ["link"], ["metadata.json"],
                                   ["original.wav"], ["evidence.html", "./evidence.html"]])
def test_music_evidence_paths(tmp_path, paths):
    source, metadata = music_source(tmp_path, [(300,)] * 2400)
    (tmp_path / "link").symlink_to(tmp_path / "evidence.html")
    metadata.write_text(json.dumps(json.loads(metadata.read_text()) | {"evidenceFiles": paths}))
    with pytest.raises(VkfError):
        adopt(source, metadata, tmp_path / "assets")


def test_music_tampered_wave(tmp_path):
    source, metadata = music_source(tmp_path, [(300,)] * 2400)
    root = tmp_path / "assets"
    asset = adopt(source, metadata, root)
    (root / asset.audio.path).write_bytes(b"corrupt")
    with pytest.raises(VkfError, match="MUSIC_ASSET"):
        inspect_music(asset, root)
