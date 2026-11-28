import json
import socket
import os
import shlex
import shutil
import subprocess
import wave
from hashlib import sha256
from pathlib import Path
from shutil import copyfile

import pytest

from factories import FIXTURES, film_data
from vkf.build.models import STAGES, BuildOptions
from vkf.build.run import build_status, run_build
from vkf.cli import main
from vkf.model.common import FrameRange, VkfError
from vkf.project.edit import read_draft
from vkf.project.locking import project_lock


def test_silent_full_and_partial(project, monkeypatch, tmp_path, capsys):
    root = FIXTURES.parents[2]
    for path in (project / "assets/fonts").iterdir():
        copyfile(root / "assets/fonts" / path.name, path)
    for key in ("MINIMAX_API_KEY", "MINIMAX_GROUP_ID", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    def block_python_network(*args, **kwargs):
        pytest.fail("The Python build must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", block_python_network)
    monkeypatch.setattr(socket.socket, "connect_ex", block_python_network)
    # Block model/network requests at the process boundary. Playwright's pipes
    # and its local scene server remain available.
    guard = tmp_path / "deny-remote.cjs"
    guard.write_text("""
const { Socket } = require('node:net');
const original = Socket.prototype.connect;
Socket.prototype.connect = function (...args) {
    const first = Array.isArray(args[0]) ? args[0][0] : args[0];
    const host = typeof first === 'object' ? first.host : args[1];
    if (typeof host === 'string' && !['localhost', '127.0.0.1', '::1'].includes(host)) {
        throw new Error('Non-local network access: ' + host);
    }
    return original.apply(this, args);
};
""")
    monkeypatch.setenv("NODE_OPTIONS", f"--require={guard}")
    # Resolve relative overrides once against the caller's CWD. Both the
    # runtime probes and the media commands must use these exact wrappers.
    for tool in ("ffmpeg", "ffprobe"):
        actual = os.environ.get(tool.upper() + "_PATH") or shutil.which(tool)
        assert actual
        executable = tmp_path / tool
        executable.write_text(
            f"#!/bin/sh\nprintf '%s\\n' \"$1\" >> {shlex.quote(str(executable) + '.log')}\n"
            f"exec {shlex.quote(actual)} \"$@\"\n"
        )
        executable.chmod(0o755)
        monkeypatch.setenv(tool.upper() + "_PATH", "./" + tool)
    monkeypatch.chdir(tmp_path)
    for start, end in ((0, 60), (8, 16)):
        argv = ["render", str(project)]
        if start:
            argv += ["--range", f"{start}:{end}", "--draft"]
        assert main(argv) == 0
        result = json.loads(capsys.readouterr().out)
        build_dir = project / "builds" / result["buildId"]
        manifest = next(item for item in build_status(project) if item.build_id == build_dir.name)
        assert manifest.range == FrameRange(start_frame=start, end_frame=end)
        assert manifest.draft == bool(start)
        assert manifest.finished_at
        assert manifest.toolchain.ffmpeg_version.startswith("ffmpeg version ")
        assert manifest.toolchain.ffprobe_version.startswith("ffprobe version ")
        assert tuple(manifest.stages) == tuple(sorted(STAGES))
        assert all(stage.status == "succeeded" for stage in manifest.stages.values())
        assert all(sha256((build_dir / ref.path).read_bytes()).hexdigest() == ref.sha256
                   for stage in manifest.stages.values() for ref in stage.output_refs)
        count = end - start
        with wave.open(str(build_dir / manifest.stages["silence"].output_refs[0].path)) as wav:
            assert (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) == (1, 48000, 2)
            assert wav.getnframes() == count * 1600
            assert set(wav.readframes(count * 1600)) == {0}
        report = manifest.media
        assert report is not None
        assert report.frame_count == count and report.fps == 30
        assert report.has_audio and report.decode_errors == []
        assert abs(report.duration_samples - count * 1600) <= 48
        assert report.true_peak_dbtp == -120
        assert Path(result["subtitlePath"]).read_bytes() == b""
        frames_ref = next(ref for ref in manifest.stages["frames"].output_refs if ref.path.endswith(".json"))
        frames = json.loads((build_dir / frames_ref.path).read_bytes())["frames"]
        assert [item["frame"] for item in frames] == list(range(start, end))
        assert [Path(item["asset"]["path"]).name for item in frames] == [f"{i:08d}.png" for i in range(count)]
        assert Path(result["videoPath"]).is_file()
    assert main(["status", str(project)]) == 0
    status = json.loads(capsys.readouterr().out)
    assert {item["buildId"] for item in status} == {item.build_id for item in build_status(project)}
    for item in status:
        assert Path(item["buildDir"]).is_dir()
        assert Path(item["videoPath"]).is_file()
        assert Path(item["subtitlePath"]).is_file()
    for tool in ("ffmpeg", "ffprobe"):
        calls = (tmp_path / f"{tool}.log").read_text().splitlines()
        assert calls[0] == "-version" and any(arg != "-version" for arg in calls)
    assert not (project / "exports").exists()
    assert not (project / "reviews").exists()


@pytest.mark.parametrize("args", [["--range", "8:8"], ["--range", "16:8"], ["--range=-1:8"],
                                  ["--range", "1:2", "--range", "3:4"], ["--draft", "--draft"]])
def test_invalid_cli_options(project, args):
    assert main(["render", str(project), *args]) == 1
    assert not (project / "builds").exists()


def test_build_busy(project):
    with project_lock(project, "build"):
        with pytest.raises(VkfError, match="BUILD_BUSY"):
            run_build(project, BuildOptions())
    assert build_status(project) == []


@pytest.mark.parametrize(("width", "height", "dimension"), [(319, 180, "width"), (320, 179, "height")])
def test_render_rejects_odd_dimensions_before_freezing(project, width, height, dimension, capsys):
    draft = json.loads((project / "film.json").read_bytes())
    draft["settings"].update(width=width, height=height)
    raw = json.dumps(draft).encode()
    (project / "film.json").write_bytes(raw)
    assert main(["render", str(project)]) == 1
    assert f"RENDER_DIMENSION_UNSUPPORTED /settings/{dimension}" in capsys.readouterr().err
    assert read_draft(project).bytes == raw
    assert not (project / "builds").exists()


def test_render_preserves_supported_dimensions(project):
    for path in (project / "assets/fonts").iterdir():
        copyfile(FIXTURES.parents[2] / "assets/fonts" / path.name, path)
    draft = json.loads((project / "film.json").read_bytes())
    draft["settings"].update(width=320, height=180)
    (project / "film.json").write_text(json.dumps(draft))
    build = run_build(project, BuildOptions(range=FrameRange(start_frame=0, end_frame=2)))
    assert build.media and (build.media.width, build.media.height) == (320, 180)


@pytest.mark.parametrize("case", ["speech", "recording", "sfx", "action-sfx"])
def test_reject_audio_before_starting_process(project, monkeypatch, case):
    raw = json.dumps(film_data(case)).encode()
    (project / "film.json").write_bytes(raw)

    def unexpected(*args, **kwargs):
        pytest.fail("Audio capability check must precede worker/toolchain execution")

    monkeypatch.setattr(subprocess, "Popen", unexpected)
    expected = {"speech": "ALIGNMENT_REQUIRED", "recording": "RECORDING_STALE"}.get(case, "AUDIO_FEATURE_NOT_IMPLEMENTED")
    with pytest.raises(VkfError, match=expected):
        run_build(project, BuildOptions())
    assert read_draft(project).bytes == raw
    assert not (project / "builds").exists()


def test_out_of_bounds_range_records_timeline_failure(project):
    with pytest.raises(VkfError, match="RENDER_RANGE_INVALID"):
        run_build(project, BuildOptions(range=FrameRange(start_frame=8, end_frame=61)))
    (manifest,) = build_status(project)
    assert manifest.finished_at is None and manifest.outputs == []
    assert manifest.stages["timeline"].status == "failed"
    assert manifest.stages["timeline"].diagnostics[0].code == "RENDER_RANGE_INVALID"
    assert manifest.stages["layout"].status == "pending"


def test_status_does_not_read_legacy_attempt_as_v2(project):
    attempt_id = "12345678-1234-1234-1234-123456789abc"
    build_id = f"{'a' * 24}-{attempt_id}"
    legacy = project / "builds" / build_id
    legacy.mkdir(parents=True)
    raw = json.dumps({"buildId": build_id, "attemptId": attempt_id}).encode()
    (legacy / "manifest.json").write_bytes(raw)
    assert build_status(project) == []
    assert (legacy / "manifest.json").read_bytes() == raw

def test_invalid_ffprobe_fails_before_freezing(project, monkeypatch, tmp_path):
    invalid = tmp_path / "missing-ffprobe"
    monkeypatch.setenv("FFPROBE_PATH", str(invalid))
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT") as error:
        run_build(project, BuildOptions())
    assert error.value.diagnostics[0].path == str(invalid)
    assert not (project / "builds").exists()


def test_unsupported_audio_precedes_malformed_tool_path(project, monkeypatch, tmp_path):
    raw = json.dumps(film_data("speech")).encode()
    (project / "film.json").write_bytes(raw)
    loop = tmp_path / "ffprobe"
    loop.symlink_to(loop)
    monkeypatch.setenv("FFPROBE_PATH", str(loop))

    def unexpected(*args, **kwargs):
        pytest.fail("An unsupported audio build must not start a worker or media tool")

    monkeypatch.setattr(subprocess, "Popen", unexpected)
    with pytest.raises(VkfError, match="ALIGNMENT_REQUIRED"):
        run_build(project, BuildOptions())
    assert (project / "film.json").read_bytes() == raw
    assert not (project / "builds").exists()
