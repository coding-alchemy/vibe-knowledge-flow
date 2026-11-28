import json
from shutil import copytree

import pytest

from music_fixtures import music_project, music_source
from test_music_assets import adopt
from test_music_review import music_review
from vkf.build.completed import build_audio_ref
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.delivery.publish import publish_build, select_export, verify_export
from vkf.delivery.review import save_review
from vkf.model.common import FrameRange, VkfError
from vkf.project.edit import read_draft, save_draft


def approve_fixture(project, build, directory, *, phrases=None):
    audio = build_audio_ref(directory, build)
    for kind in ("content", "visual", "av"):
        save_review(project, music_review(build, kind, audio=audio.sha256 if kind == "av" else None,
                                         phrases=phrases if kind == "av" else None))


def test_frozen_music_credits(tmp_path):
    project, draft = music_project(tmp_path / "project", first=0, last=4)
    second = adopt(*music_source(tmp_path / "second", [(100, -250)] * 6400, title="Second track"), project / "music")
    wire = json.loads(draft.bytes)
    first = wire["tracks"][0]
    wire["tracks"].append(first | {
        "id": "second", "asset": second.audio.model_dump(by_alias=True) | {"path": f"music/{second.audio.path}"},
        "licenseRef": second.provenance.model_dump(by_alias=True) | {"path": f"music/{second.provenance.path}"},
        "start": first["start"] | {"offsetFrames": 4}, "end": first["end"] | {"offsetFrames": 6},
    })
    saved = save_draft(project, draft.sha256, json.dumps(wire).encode())
    build = run_build(project, BuildOptions(range=FrameRange(start_frame=1, end_frame=3)))
    directory = project / "builds" / build.build_id
    raw = (directory / "music-credits.md").read_bytes()
    used, library = raw.decode().split("## 工程素材")
    assert "Fixture" in used and "Second track" not in used
    assert "Fixture" in library and "Second track" in library
    with pytest.raises(VkfError):
        publish_build(project, build.build_id)
    approve_fixture(project, build, directory)
    wire["tracks"].pop()
    save_draft(project, saved.sha256, json.dumps(wire).encode())
    export = publish_build(project, build.build_id)
    exported = project / "exports" / build.build_id
    assert (exported / "music-credits.md").read_bytes() == raw
    assert select_export(project, build.build_id).export_dir == export.export_dir
    (directory / "music-credits.md").write_bytes(b"changed")
    with pytest.raises(VkfError):
        publish_build(project, build.build_id)


def test_music_portable_and_tamper(tmp_path):
    import os
    import subprocess
    from pathlib import Path

    from music_fixtures import music_transition_project
    from test_workflow import _hash, _png_hashes
    from vkf.build.runtime import RUNTIME_ROOT
    from vkf.music.assets import inspect_music
    from vkf.music.models import MusicAsset
    from vkf.project.snapshot import load_snapshot

    origin = tmp_path / "author"
    project, draft = music_transition_project(origin / "project")
    span = FrameRange(start_frame=1, end_frame=4)
    build = run_build(project, BuildOptions(range=span))
    directory = project / "builds" / build.build_id
    assert build.media and build.media.audio_channels == 2 and not build.media.decode_errors
    packet = json.loads((directory / "scene.json").read_bytes())
    assert packet["shots"][-1]["transitionStartFrame"] == 2
    assert any(item["id"] == "owner-child" for item in packet["entities"])
    approve_fixture(project, build, directory, phrases=["spoken"])
    exported = publish_build(project, build.build_id).export_dir
    assert publish_build(project, build.build_id).export_dir == select_export(project, build.build_id).export_dir
    portable = tmp_path / "delivery-copy"
    copytree(exported, portable)
    track = draft.film.tracks[0]
    music = inspect_music(MusicAsset(audio=track.asset, provenance=track.license_ref), project)
    snapshot = load_snapshot(directory, build)
    media_names = ("mix.wav", "video.mp4", "subtitles.srt", "music-credits.md")
    source_media = {name: _hash(directory / name) for name in media_names}
    source_pngs = _png_hashes(directory)
    source_assets = {ref.path: _hash(snapshot.input_dir / ref.path) for ref in music.files}
    copied_assets = {name: _hash(portable / "project/portable-assets" / name) for name in source_assets}
    assert source_assets == copied_assets
    for name in ("project/film.json", "expanded-film.json"):
        item = json.loads((portable / name).read_bytes())["tracks"][0]
        assert item["asset"]["path"] == f"portable-assets/{track.asset.path}"
        assert item["licenseRef"]["path"] == f"portable-assets/{track.license_ref.path}"
    assert all(_hash(portable / name) == digest for name, digest in source_media.items())
    for relative in ["music-credits.md", "mix.wav", *(f"project/portable-assets/{name}" for name in source_assets)]:
        path = portable / relative
        raw = path.read_bytes()
        path.write_bytes(raw + b"tampered")
        with pytest.raises(VkfError, match="EXPORT_INVALID"):
            verify_export(portable)
        path.write_bytes(raw)
    historical = {path.relative_to(exported): _hash(path) for path in exported.rglob("*") if path.is_file()}
    edited = json.loads(draft.bytes)
    edited["tracks"][0]["gainDb"] = -10
    save_draft(project, draft.sha256, json.dumps(edited).encode())
    updated = run_build(project, BuildOptions(range=span))
    assert updated.revision_id != build.revision_id
    assert not (project / "reviews" / (updated.build_id + ".json")).exists()
    assert historical == {path.relative_to(exported): _hash(path) for path in exported.rglob("*") if path.is_file()}

    runtime = portable / "runtime"
    names = {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "UV_CACHE_DIR", "npm_config_cache",
             "FFMPEG_PATH", "FFPROBE_PATH", "PLAYWRIGHT_BROWSERS_PATH"}
    env = {key: value for key, value in os.environ.items() if key in names}
    env["UV_OFFLINE"] = "1"
    for command in (
        ["uv", "sync", "--locked", "--offline", "--no-dev", "--no-install-project"],
        ["npm", "ci", "--offline", "--no-audit", "--no-fund"],
    ):
        subprocess.run(command, cwd=runtime, env=env, check=True, timeout=120)
    private = tmp_path / "private"
    private.mkdir()
    env["HOME"] = str(private)
    # Chromium and uv may still use the installed executable, browser and runtime caches.
    config = private / ".config/vibe_config"
    config.mkdir(parents=True)
    marker = tmp_path / "adapter-called"
    adapter = tmp_path / "must-not-run"
    adapter.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n")
    adapter.chmod(0o755)
    (config / "config").write_text(json.dumps({"audio": {"adapters": [{"command": [str(adapter)]}]}}))
    blocked = [origin, RUNTIME_ROOT.resolve(), Path.home() / ".config/vibe_config", Path.home() / ".codex/skills", config]
    if author_checkout := os.getenv("VKF_VERIFY_ORIGIN"):
        blocked.append(Path(author_checkout))
    profile = tmp_path / "portable.sb"
    clauses = " ".join(f"(subpath {json.dumps(str(path))})" for path in blocked)
    profile.write_text(f"""(version 1)
(allow default)
(deny file-read* {clauses})
(deny network*)
(allow network-bind (local ip "localhost:*"))
(allow network-inbound (local ip "localhost:*"))
(allow network-outbound (remote ip "localhost:*"))
""")
    isolate = ["/usr/bin/sandbox-exec", "-f", str(profile)]
    python = str(runtime / ".venv/bin/python")
    denied_paths = [project / "film.json", RUNTIME_ROOT / "pyproject.toml", config / "config"]
    probe = """import sys
from pathlib import Path
for value in sys.argv[1:]:
    try:
        Path(value).read_bytes()
    except PermissionError:
        continue
    raise AssertionError(value)
"""
    subprocess.run([*isolate, python, "-I", "-c", probe, *map(str, denied_paths)], cwd=portable, env=env, check=True)
    command = [*isolate, python, "-I", str(runtime / "launch.py"), "--project", str(portable / "project"),
               "--range", "1:4"]
    rerender = subprocess.run(command, cwd=portable, env=env, capture_output=True, text=True, timeout=120)
    assert rerender.returncode == 0, rerender.stderr
    rerendered = portable / "project/builds" / json.loads(rerender.stdout)["buildId"]
    portable_pngs = _png_hashes(rerendered)
    portable_media = {name: _hash(rerendered / name) for name in media_names}
    assert portable_pngs == source_pngs and len(source_pngs) == 3
    assert portable_media == source_media and not marker.exists()
    tampered = portable / "project/portable-assets" / music.files[-1].path
    tampered.write_bytes(b"changed")
    rejected = subprocess.run(command, cwd=portable, env=env, capture_output=True, text=True, timeout=120)
    assert rejected.returncode != 0 and "MUSIC_ASSET" in rejected.stderr
    if target := os.getenv("VKF_VERIFY_EVIDENCE"):
        (Path(target) / "music-workflow.json").write_text(json.dumps({
            "range": build.range.model_dump(by_alias=True), "sourceBuildId": build.build_id,
            "portableBuildId": rerendered.name, "sourcePngs": source_pngs, "portablePngs": portable_pngs,
            "sourceMedia": source_media, "portableMedia": portable_media,
            "sourceAssets": source_assets, "portableAssets": copied_assets, "decoded": True,
            "audioChannels": build.media.audio_channels, "providerCalls": 0, "isolated": True,
            "sandbox": profile.read_text(),
        }, indent=2) + "\n")
