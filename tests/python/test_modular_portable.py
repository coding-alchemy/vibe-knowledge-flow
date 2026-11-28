import json
import os
import subprocess
from pathlib import Path
from shutil import copytree, rmtree

import pytest

from factories import make_audio_project
from modular_fixtures import storyboard_data, write_result
from test_materialize import materials
from test_music_portable import approve_fixture
from test_workflow import _hash, _png_hashes
from vkf.audio.models import phrase_fingerprint
from vkf.audio.speech import prepare_speech
from vkf.audio.task_models import SpeechOptions, SpeechTaskRequest, SpokenPhrase
from vkf.authoring.export import export_authoring
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.build.runtime import RUNTIME_ROOT, MediaTools
from vkf.delivery.publish import publish_build, verify_export
from vkf.model.common import FrameRange, VkfError
from vkf.project.audio import adopt_speech
from vkf.project.edit import read_draft, save_draft
from vkf.project.materialize import materialize_music, materialize_sources, materialize_visual
from vkf.project.snapshot import load_snapshot


def _assembled(origin):
    donor, _, bundle, visual, music = materials(origin)
    project = make_audio_project(origin / "project", total_samples=92800)
    draft = read_draft(project)
    film = json.loads(draft.bytes)
    segment = film["segments"][0]
    voice = segment.pop("recording")
    authored = storyboard_data()
    authored["segments"][0]["phrases"] = segment["phrases"]
    authored["shots"][0]["phraseRefs"] = ["spoken"]
    authoring_file = write_result(origin / "script", authored)
    assert export_authoring(authoring_file, origin / "views", audience_only=True)
    request = SpeechTaskRequest(request_id="standalone", language="zh-CN",
                                phrases=[SpokenPhrase(id="outside", speech_text="两个圆片")])
    evidence = json.loads((project / voice["anchors"]["provenance"]["path"]).read_bytes())
    evidence["phraseContentSha256"] = phrase_fingerprint(request.speech_request().phrases)
    evidence["items"] = [{"phraseId": "outside", "startSample": 800, "endSample": 92800}]
    evidence["dependencies"] = []
    path = origin / "manual.json"
    path.write_text(json.dumps(evidence))
    task = origin / "voice"
    speech = prepare_speech(task, request, SpeechOptions(audio_file=project / voice["audio"]["path"], evidence_file=path))
    assert speech.timing_ready

    sources = materialize_sources(project, donor, bundle)
    graphics = materialize_visual(project, donor, visual)
    adopted_music = materialize_music(project, donor, music).asset
    film["sources"] = [item.model_dump(by_alias=True) for item in sources.sources]
    film["units"][0]["sourceRefs"] = []
    entity = graphics.entities[0].model_dump(by_alias=True)
    film["entities"] = [entity | {"visible": film["entities"][0]["visible"]}]
    first = film["shots"][0]
    start, stop = first["start"], first["end"]
    split = start | {"offsetFrames": 30}
    second = first | {"id": "detail", "start": split, "transitionFrames": 2,
                      "camera": {"x": 12, "y": 0, "zoom": 1.03}}
    first["end"] = split
    film["shots"].append(second)
    film["tracks"] = [{"kind": "bgm", "id": "bed", "asset": adopted_music.audio.model_dump(by_alias=True),
                       "licenseRef": adopted_music.provenance.model_dump(by_alias=True),
                       "gainDb": -4, "start": start, "end": stop, "loop": True, "duckingDb": -8}]
    saved = save_draft(project, draft.sha256, json.dumps(film).encode())
    draft = adopt_speech(project, task, speech.candidate_id, "first", {"outside": "spoken"}, saved.sha256)
    rmtree(donor)
    rmtree(task)
    return project, draft, donor, task


def _appearances(project, original, first, span, output):
    output.mkdir(parents=True, exist_ok=True)
    builds = [(first, "warm-paper", "#f5eddf")]
    draft = original
    for theme, background in (("clear-diagram", None), ("warm-paper", "#E8F0F8")):
        film = json.loads(original.bytes)
        film["settings"]["themeId"] = theme
        if background:
            film["settings"]["background"] = background
        draft = save_draft(project, draft.sha256, json.dumps(film).encode())
        builds.append((run_build(project, BuildOptions(range=span, draft=True)), theme, background or "#ffffff"))
    ffmpeg = MediaTools.resolve().ffmpeg
    records = []
    for build, theme, background in builds:
        directory = project / "builds" / build.build_id
        assert build.media and build.media.frame_count == 60 and not build.media.decode_errors
        for frame in (0, 15, 29, 59):
            ref = next(item for item in build.stages["frames"].output_refs if item.path.endswith(f"/{frame:08d}.png"))
            for width in (390, 1280):
                path = output / f"{theme}-{background[1:]}-{frame}-{width}.png"
                subprocess.run([str(ffmpeg), "-v", "error", "-i", str(directory / ref.path),
                                "-vf", f"scale={width}:-1", "-frames:v", "1", str(path)],
                               check=True, timeout=20)
                records.append({"theme": theme, "background": background, "frame": frame, "width": width,
                                "buildId": build.build_id, "file": path.name, "sha256": _hash(path)})
    return records


def test_modular_portable_without_origin(tmp_path):
    origin = tmp_path / "author"
    project, draft, donor, task = _assembled(origin)
    span = FrameRange(start_frame=0, end_frame=60)
    build = run_build(project, BuildOptions(range=span))
    assert build.media and build.media.frame_count == 60 and build.media.duration_samples == 96000
    directory = project / "builds" / build.build_id
    snapshot = load_snapshot(directory, build)
    timeline = json.loads((directory / "timeline.json").read_bytes())
    assert timeline["totalFrames"] == 60
    assert not build.media.decode_errors
    assert any(entity.geometry.width == 55 for entity in snapshot.film.entities if entity.id == "owner-child")
    with pytest.raises(VkfError):
        publish_build(project, build.build_id)
    approve_fixture(project, build, directory, phrases=["spoken"])
    exported = publish_build(project, build.build_id).export_dir
    verify_export(exported)
    media = ("video.mp4", "mix.wav", "subtitles.srt", "music-credits.md")
    source_media = {name: _hash(directory / name) for name in media}
    source_pngs = _png_hashes(directory)
    source_assets = {ref.path: ref.sha256 for ref in snapshot.resources}

    portable = tmp_path / "independent-package"
    copytree(exported, portable)
    runtime = portable / "runtime"
    names = {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "UV_CACHE_DIR", "npm_config_cache",
             "FFMPEG_PATH", "FFPROBE_PATH", "PLAYWRIGHT_BROWSERS_PATH"}
    env = {key: value for key, value in os.environ.items() if key in names}
    env["UV_OFFLINE"] = "1"
    subprocess.run(["uv", "sync", "--locked", "--offline", "--no-dev", "--no-install-project"],
                   cwd=runtime, env=env, check=True, timeout=120)
    subprocess.run(["npm", "ci", "--offline", "--no-audit", "--no-fund"],
                   cwd=runtime, env=env, check=True, timeout=120)
    isolated_home = tmp_path / "isolated-home"
    private = isolated_home / ".config/vibe_config"
    private.mkdir(parents=True)
    (private / "config").write_text('{"credentials":{"TEST":"synthetic-only"}}')
    env["HOME"] = str(isolated_home)
    blocked = [origin, donor, task, RUNTIME_ROOT, private, Path.home() / ".config/vibe_config", Path.home() / ".codex/skills"]
    if author_checkout := os.getenv("VKF_VERIFY_ORIGIN"):
        blocked.append(Path(author_checkout))
    clauses = " ".join(f"(subpath {json.dumps(str(path.resolve()))})" for path in blocked)
    profile = tmp_path / "isolated.sb"
    profile.write_text(f"""(version 1)
(allow default)
(deny file-read* {clauses})
(deny network*)
(allow network-bind (local ip "localhost:*"))
(allow network-inbound (local ip "localhost:*"))
(allow network-outbound (remote ip "localhost:*"))
""")
    prefix = ["/usr/bin/sandbox-exec", "-f", str(profile), str(runtime / ".venv/bin/python"), "-I"]
    probe = """
from pathlib import Path
import sys
for value in sys.argv[1:]:
    try:
        Path(value).read_bytes()
    except PermissionError:
        continue
    raise AssertionError(value)
"""
    subprocess.run([*prefix, "-c", probe, str(project / "film.json"), str(RUNTIME_ROOT / "pyproject.toml"),
                    str(private / "config")], cwd=portable, env=env, check=True)
    command = [*prefix, str(runtime / "launch.py"), "--project", str(portable / "project"), "--range", "0:60"]
    shared = runtime / "src/vkf/common/files.py"
    original_shared = shared.read_bytes()
    shared.write_bytes(original_shared + b"\n# tampered")
    try:
        rejected = subprocess.run(command, cwd=portable, env=env, capture_output=True, text=True, timeout=30)
        assert rejected.returncode != 0 and "RUNTIME_CORRUPT" in rejected.stderr
    finally:
        shared.write_bytes(original_shared)
    completed = subprocess.run(command, cwd=portable, env=env, capture_output=True, text=True, timeout=150)
    assert completed.returncode == 0, completed.stderr
    portable_project = portable / "project"
    portable_draft = read_draft(portable_project)
    source = portable_draft.film.sources[0]
    reimport = subprocess.run([*prefix, "-c", """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from vkf.project.importer import import_markdown
print(import_markdown(Path(sys.argv[2]), Path(sys.argv[3])).model_dump_json(by_alias=True))
""", str(runtime / "src"), str(portable_project), str(portable_project / source.original_path)],
                              cwd=portable, env=env, capture_output=True, text=True, timeout=30)
    assert reimport.returncode == 0, reimport.stderr
    assert json.loads(reimport.stdout) == {
        "sourceId": source.id, "snapshotPath": source.snapshot_path,
        "staleUnitIds": [], "draftHash": portable_draft.sha256,
    }
    assert read_draft(portable_project).bytes == portable_draft.bytes
    rendered = portable / "project/builds" / json.loads(completed.stdout)["buildId"]
    portable_pngs = _png_hashes(rendered)
    portable_media = {name: _hash(rendered / name) for name in media}
    assert portable_pngs == source_pngs and len(portable_pngs) == 60
    assert portable_media == source_media
    portable_assets = {}
    for name, digest in source_assets.items():
        target = rendered / "input/portable-assets" / name
        if not target.exists():
            target = rendered / "input" / name
        portable_assets[name] = _hash(target)
        assert portable_assets[name] == digest
    if target := os.getenv("VKF_VERIFY_EVIDENCE"):
        appearances = _appearances(project, draft, build, span, Path(target) / "modular-appearances")
        (Path(target) / "modular-portable.json").write_text(json.dumps({
            "range": span.model_dump(by_alias=True), "sourceBuildId": build.build_id, "portableBuildId": rendered.name,
            "sourcePngs": source_pngs, "portablePngs": portable_pngs, "sourceMedia": source_media,
            "portableMedia": portable_media, "sourceAssets": source_assets, "portableAssets": portable_assets,
            "sourceReimport": json.loads(reimport.stdout), "appearances": appearances, "isolated": True, "synthetic": True,
        }, indent=2) + "\n")
