import json
import os
import subprocess
from pathlib import Path
from shutil import copytree, rmtree

import pytest

from factories import make_audio_project
from test_workflow import _cli, _hash, _png_hashes
from vkf.delivery.publish import verify_export
from vkf.model.common import VkfError
from vkf.project.edit import read_draft


def test_portable_narration_without_provider(tmp_path):
    origin = tmp_path / "author"
    project = make_audio_project(origin / "project")
    draft = read_draft(project)
    film = json.loads(draft.bytes)
    recording = film["segments"][0].pop("recording")
    (project / "film.json").write_text(json.dumps(film))
    voice = project / recording["audio"]["path"]
    evidence = project / recording["anchors"]["provenance"]["path"]
    prepared = json.loads(_cli("audio", "prepare", project, "--segment", "first", "--file", voice,
                               "--config", _empty_config(tmp_path), "--evidence", evidence).stdout)
    item = prepared["items"][0]
    assert item["state"] == "ready"
    _cli("audio", "bind", project, "--candidate", item["candidateId"], "--expected", prepared["draftHash"])
    build = json.loads(_cli("render", project, "--range", "1:4").stdout)
    directory = project / "builds" / build["buildId"]
    wav = directory / "narration.wav"
    assert (directory / "subtitles.srt").read_text() == "1\n00:00:00,000 --> 00:00:00,017\n两个圆片\n"
    for kind in ("content", "visual", "av"):
        review = {
            "buildId": build["buildId"], "revisionId": build["revisionId"], "kind": kind, "range": build["range"],
            "entityIds": [], "phraseIds": ["spoken"] if kind == "av" else [], "reviewedAt": "2026-11-10T00:00:00Z",
            "decision": "pass", "notes": "Synthetic workflow fixture", "reviewer": "fixture",
        }
        if kind == "av":
            review["audioSha256"] = _hash(wav)
        path = tmp_path / "review.json"
        path.write_text(json.dumps(review))
        _cli("review", project, "--from", path)
    export = json.loads(_cli("export", project, build["buildId"]).stdout)
    exported = Path(export["exportDir"])
    verified = verify_export(exported)
    portable = tmp_path / "delivery-copy"
    copytree(exported, portable)
    source_media = {name: _hash(directory / name) for name in ("video.mp4", "narration.wav", "subtitles.srt")}
    source_pngs = _png_hashes(directory)
    assert _hash(exported / "narration.wav") == source_media["narration.wav"]
    for ref in verified.artifacts:
        if ref.path.startswith("project/") and (
            ref.path.endswith(("/evidence.json", "/raw/timing.json")) or ref.path.endswith(".wav")
        ):
            path = portable / ref.path
            raw = path.read_bytes()
            path.write_bytes(b"tampered")
            with pytest.raises(VkfError, match="EXPORT_INVALID"):
                verify_export(portable)
            path.write_bytes(raw)
    rmtree(origin)
    runtime = portable / "runtime"
    env = {key: value for key, value in os.environ.items() if not key.endswith(("_API_KEY", "_TOKEN"))}
    for command in (
        ["uv", "sync", "--locked", "--offline", "--no-dev", "--no-install-project"],
        ["npm", "ci", "--offline", "--no-audit", "--no-fund"],
    ):
        subprocess.run(command, cwd=runtime, env=env, check=True, timeout=120)
    rerender = subprocess.run([
        str(runtime / ".venv/bin/python"), "-I", str(runtime / "launch.py"),
        "--project", str(portable / "project"), "--range", "1:4",
    ], cwd=portable, env=env, capture_output=True, text=True, timeout=120, check=True)
    portable_build = portable / "project/builds" / json.loads(rerender.stdout)["buildId"]
    portable_pngs = _png_hashes(portable_build)
    portable_media = {name: _hash(portable_build / name) for name in source_media}
    assert portable_pngs == source_pngs and len(portable_pngs) == 3
    assert portable_media == source_media
    if target := os.getenv("VKF_VERIFY_EVIDENCE"):
        (Path(target) / "audio-workflow.json").write_text(json.dumps({
            "sourcePngs": source_pngs, "portablePngs": portable_pngs, "sourceMedia": source_media,
            "portableMedia": portable_media, "sourceBuildId": build["buildId"], "portableBuildId": portable_build.name,
            "range": build["range"],
        }, indent=2) + "\n")


def _empty_config(tmp_path):
    config = tmp_path / "audio.json"
    config.write_text('{"adapters":[]}')
    return config
