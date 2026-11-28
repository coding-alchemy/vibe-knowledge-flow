"""A synthetic test of the public silent authoring and delivery workflow."""

import json
import os
import selectors
import subprocess
import sys
import wave
from hashlib import file_digest, sha256
from http.client import HTTPConnection
from pathlib import Path
from shutil import copyfile, copytree, rmtree
from urllib.parse import quote, urlsplit

from factories import FIXTURES, film_data
from vkf.build.models import read_build_manifest
from vkf.delivery.publish import verify_export
from vkf.delivery.review import review_status
from vkf.model.capabilities import capabilities
from vkf.model.common import FrameRange
from vkf.project.snapshot import load_snapshot


def _hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _png_hashes(directory):
    return {path.name: _hash(path) for path in sorted((directory / "stages/frames/sequence").glob("*.png"))}


def _cli(*args, expected=0):
    result = subprocess.run(
        [str(Path(sys.executable).with_name("vkf")), *map(str, args)],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == expected, result.stderr
    return result


def _check_preview(project, build_id, revision, frame_sha, snapshot_path, source_bytes):
    command = [str(Path(sys.executable).with_name("vkf")), "preview", str(project)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as preview:
        try:
            assert preview.stdout is not None
            with selectors.DefaultSelector() as selector:
                selector.register(preview.stdout, selectors.EVENT_READ)
                assert selector.select(timeout=15), "Preview failed to announce a loopback address"
            url = urlsplit(preview.stdout.readline().strip())
            assert url.hostname == "127.0.0.1"
            connection = HTTPConnection(url.hostname, url.port, timeout=10)
            try:
                base = f"/api/build/{build_id}"
                for route, check in (
                    (base + "/frame/0", lambda raw: sha256(raw).hexdigest() == frame_sha),
                    (base + "/resource/" + quote(snapshot_path), lambda raw: raw == source_bytes),
                ):
                    connection.request("GET", route)
                    response = connection.getresponse()
                    assert response.status == 200 and response.getheader("X-VKF-Revision") == revision
                    assert check(response.read()), route
            finally:
                connection.close()
        finally:
            preview.terminate()
            preview.communicate(timeout=15)


def test_clean_silent_workflow(tmp_path):
    origin = tmp_path / "author"
    origin.mkdir()
    project = origin / "project"
    source_file = origin / "source.md"
    copyfile(FIXTURES / "source.md", source_file)

    _cli("init", project)
    _cli("import", project, source_file)
    imported = json.loads((project / "film.json").read_bytes())["sources"][0]
    assert imported["sha256"] == _hash(source_file)
    assert (project / imported["snapshotPath"]).read_bytes() == source_file.read_bytes()
    film = film_data("silent")
    old_source_id = film["sources"][0]["id"]
    film["sources"] = [imported]
    for item in film["units"] + film["entities"]:
        for ref in item["sourceRefs"]:
            assert ref["sourceId"] == old_source_id and ref["sha256"] == imported["sha256"]
            ref["sourceId"] = imported["id"]
    candidate = origin / "candidate.json"
    candidate.write_text(json.dumps(film), encoding="utf-8")
    draft_hash = _hash(project / "film.json")
    _cli("save", project, "--from", candidate, "--expected", draft_hash)
    assert "DRAFT_CONFLICT" in _cli("save", project, "--from", candidate, "--expected", draft_hash, expected=1).stderr
    _cli("validate", project)
    storyboard = json.loads(_cli("storyboard", project).stdout)
    assert Path(storyboard["storyboardPath"]).is_file()
    outline = Path(storyboard["outlinePath"]).read_text()
    assert "圆片" in outline
    timeline = json.loads(_cli("timeline", project).stdout)
    assert timeline["totalFrames"] == 60
    assert Path(timeline["subtitlePath"]).read_bytes() == b""
    assert json.loads(Path(timeline["timelinePath"]).read_bytes())["cues"] == []

    build = json.loads(_cli("render", project).stdout)
    build_id = build["buildId"]
    directory = Path(build["buildDir"])
    manifest = read_build_manifest(directory)
    assert manifest is not None and manifest.media is not None
    assert manifest.range == FrameRange(start_frame=0, end_frame=60)
    assert not review_status([], manifest, manifest.range).covered_ranges
    assert manifest.media.frame_count == 60
    assert Path(build["subtitlePath"]).read_bytes() == b""
    with wave.open(str(directory / "silence.wav"), "rb") as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getnframes()) == (1, 2, 48000, 96000)
        assert audio.readframes(96000) == bytes(192000)
    snapshot = load_snapshot(directory, manifest)
    assert snapshot.film.units[0].source_refs[0].source_id == imported["id"]
    assert snapshot.film.units[0].source_refs[0].sha256 == imported["sha256"]
    source_png_hashes = _png_hashes(directory)
    assert len(source_png_hashes) == 60
    _check_preview(project, build_id, manifest.revision_id, next(iter(source_png_hashes.values())),
                   imported["snapshotPath"], source_file.read_bytes())
    media_hashes = {name: _hash(directory / name) for name in ("video.mp4", "silence.wav", "subtitles.srt")}

    record_path = origin / "review.json"
    kinds = ["content", "visual", "av"]
    for index, kind in enumerate(kinds):
        denied = _cli("export", project, build_id, expected=1).stderr.strip()
        assert denied.startswith("REVIEW_REQUIRED /review:")
        assert json.loads(denied.rsplit(" ids=", 1)[1]) == kinds[index:]
        record_path.write_text(json.dumps({
            "buildId": build_id, "revisionId": manifest.revision_id, "range": build["range"], "kind": kind,
            "decision": "pass", "entityIds": [], "phraseIds": [], "reviewer": "synthetic-fixture",
            "notes": "Synthetic test of export gates only", "reviewedAt": "2026-11-08T00:00:00Z",
        }), encoding="utf-8")
        _cli("review", project, "--from", record_path)
    exported = json.loads(_cli("export", project, build_id).stdout)
    export_dir = Path(exported["exportDir"])
    verified = verify_export(export_dir)
    assert verified.origin_build_id == manifest.build_id
    assert exported["current"]
    assert _hash(export_dir / "video.mp4") == media_hashes["video.mp4"]
    assert _hash(export_dir / "subtitles.srt") == media_hashes["subtitles.srt"]

    portable = tmp_path / "delivery-copy"
    copytree(export_dir, portable)
    rmtree(origin)
    runtime = portable / "runtime"
    for command in (
        ["uv", "sync", "--locked", "--offline", "--no-dev", "--no-install-project"],
        ["npm", "ci", "--offline", "--no-audit", "--no-fund"],
    ):
        subprocess.run(command, cwd=runtime, check=True, timeout=120)
    rerender = subprocess.run([
        str(runtime / ".venv/bin/python"), "-I", str(runtime / "launch.py"),
        "--project", str(portable / "project"), "--range", "0:60",
    ], cwd=portable, capture_output=True, text=True, timeout=120, check=True)
    portable_build_id = json.loads(rerender.stdout)["buildId"]
    portable_build = portable / "project/builds" / portable_build_id
    portable_manifest = read_build_manifest(portable_build)
    assert portable_manifest is not None and portable_build_id != build_id
    assert portable_manifest.range == manifest.range and portable_manifest.media == manifest.media
    portable_png_hashes = _png_hashes(portable_build)
    assert portable_png_hashes == source_png_hashes
    portable_media_hashes = {name: _hash(portable_build / name) for name in media_hashes}
    assert portable_media_hashes == media_hashes
    assert capabilities().background_music is True
    assert capabilities().sound_effects is False
    assert capabilities().speech_synthesis is True
    assert json.loads(_cli("capabilities").stdout) == capabilities().model_dump(by_alias=True)

    if evidence := os.getenv("VKF_VERIFY_EVIDENCE"):
        (Path(evidence) / "workflow.json").write_text(json.dumps({
            "syntheticOnly": True, "buildId": build_id, "portableBuildId": portable_build_id,
            "revisionId": manifest.revision_id, "range": build["range"], "toolchain": verified.toolchain.model_dump(by_alias=True),
            "mediaReport": manifest.media.model_dump(by_alias=True), "sourceSha256": imported["sha256"],
            "sourceMedia": media_hashes, "portableMedia": portable_media_hashes,
            "sourcePngs": source_png_hashes, "portablePngs": portable_png_hashes,
            "exportArtifacts": {artifact.path: artifact.sha256 for artifact in verified.artifacts},
        }, indent=2) + "\n", encoding="utf-8")
