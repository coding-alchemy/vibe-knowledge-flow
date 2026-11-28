import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

from factories import make_drawing_project
from vkf.build.models import BuildOptions
from vkf.build.resume import resume_build
from vkf.build.run import build_status, run_build
from vkf.cli import main
from vkf.model.common import FrameRange, VkfError
from vkf.project.edit import read_draft, save_draft

ROOT = Path(__file__).resolve().parents[2]


def _wait_for_worker(marker, process):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if marker.is_file() and (pid := marker.read_text().strip()):
            return int(pid)
        if process.poll() is not None:
            break
        time.sleep(0.05)
    pytest.fail(f"The render process exited or timed out before writing {marker.name}")


def _browser_pid(worker_pid):
    processes = subprocess.check_output(["ps", "-axww", "-o", "pid=,ppid=,comm="], text=True)
    for line in processes.splitlines():
        pid, parent, executable = line.split(maxsplit=2)
        if int(parent) == worker_pid and "headless" in executable.lower():
            return int(pid)
    pytest.fail(f"Worker {worker_pid} did not have a live Chromium process")


def _parent_pid(pid):
    return int(subprocess.check_output(["ps", "-o", "ppid=", "-p", str(pid)], text=True))


def _wait_until_exited(pid):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
        if result.returncode or result.stdout.lstrip().startswith("Z"):
            return
        time.sleep(0.05)
    pytest.fail(f"Process {pid} survived worker termination")


def _copy_source(tmp_path):
    source = tmp_path / "source"
    for directory in ("assets", "contracts", "renderer", "scripts", "src"):
        shutil.copytree(ROOT / directory, source / directory, ignore=shutil.ignore_patterns("__pycache__"))
    for name in (".node-version", ".python-version", "package.json", "package-lock.json", "pyproject.toml",
                 "tsconfig.json", "uv.lock"):
        shutil.copyfile(ROOT / name, source / name)
    return source


def test_first_attempt_and_resume_execute_same_frozen_python(project, tmp_path):
    source = _copy_source(tmp_path)
    (source / "node_modules").symlink_to(ROOT / "node_modules", target_is_directory=True)
    program = """
import sys
from pathlib import Path
from vkf.build.run import build_status
from vkf.cli import main

project, compiler = map(Path, sys.argv[1:])
old_source = compiler.read_text()
signature = next(line for line in old_source.splitlines(keepends=True)
                 if line.startswith("def compile_timeline("))
compiler.write_text(old_source.replace(
    signature, signature + '    raise _error("FROZEN_COMPILER", "/time", "Edited compiler executed")\\n',
))
assert main(["render", str(project), "--range", "0:61"]) == 1
attempt, = build_status(project)
assert main(["resume", str(project), attempt.build_id]) == 1
"""
    process = subprocess.run(
        [sys.executable, "-c", program, str(project), str(source / "src/vkf/timeline/compile.py")],
        env={**os.environ, "PYTHONPATH": str(source / "src")}, capture_output=True, text=True, timeout=45,
    )
    assert process.returncode == 0, process.stderr
    assert process.stderr.splitlines() == ["FROZEN_COMPILER /time: Edited compiler executed ids=[]"] * 2
    (attempt,) = build_status(project)
    assert attempt.stages["timeline"].status == "failed"
    assert attempt.stages["timeline"].diagnostics[0].code == "FROZEN_COMPILER"


def test_fresh_writer_keeps_lock_after_launcher_exit(project, tmp_path):
    source = _copy_source(tmp_path)
    (source / "node_modules").symlink_to(ROOT / "node_modules", target_is_directory=True)
    marker = tmp_path / "fresh.pid"
    compiler = source / "src/vkf/timeline/compile.py"
    raw = compiler.read_text()
    signature = next(line for line in raw.splitlines(keepends=True) if line.startswith("def compile_timeline("))
    compiler.write_text(raw.replace(signature, signature + """
    import os, time
    from pathlib import Path
    Path(os.environ["VKF_FRESH_MARKER"]).write_text(str(os.getpid()))
    time.sleep(60)
"""))
    env = {**os.environ, "PYTHONPATH": str(source / "src"), "VKF_FRESH_MARKER": str(marker)}
    cli = [sys.executable, "-m", "vkf"]
    with subprocess.Popen([*cli, "render", str(project), "--range", "0:1"], env=env) as launcher:
        writer = None
        try:
            writer = _wait_for_worker(marker, launcher)
            assert writer != launcher.pid and _parent_pid(writer) == launcher.pid
            (attempt,) = build_status(project)
            build = project / "builds" / attempt.build_id
            entry = build / "runtime/scripts/frozen_entry.py"
            launcher.kill()
            assert launcher.wait(timeout=10) == -signal.SIGKILL
            with pytest.raises(VkfError, match="BUILD_BUSY"):
                run_build(project, BuildOptions())
            with pytest.raises(VkfError, match="BUILD_BUSY"):
                resume_build(project, attempt.build_id)
            command = [sys.executable, "-I", str(entry), str(build)]
            direct = subprocess.run(command, capture_output=True, text=True, timeout=10)
            assert direct.returncode != 0 and "BUILD_BUSY" in direct.stdout
            claims = project / ".cache/build-lock"
            (writer_claim,) = claims.glob(f"{writer}.*")
            assert writer_claim.is_dir()
            contender = claims / f"{os.getpid()}.{uuid4()}"
            contender.mkdir()
            try:
                # A real claim from an unrelated owner and a pending claim
                # from this parent both fail to authorize a handoff.
                for claim in (writer_claim, contender):
                    direct = subprocess.run(
                        [*command, str(source), "--fresh-from", claim.name],
                        capture_output=True, text=True, timeout=10,
                    )
                    assert direct.returncode != 0 and "BUILD_BUSY" in direct.stdout
            finally:
                contender.rmdir()
            assert build_status(project) == [attempt]
        finally:
            if writer is not None and writer != launcher.pid:
                os.kill(writer, signal.SIGINT)
                _wait_until_exited(writer)
            if launcher.poll() is None:
                launcher.kill()
    (cancelled,) = build_status(project)
    assert cancelled.stages["timeline"].status == "interrupted"
    assert cancelled.stages["timeline"].diagnostics[0].code == "BUILD_INTERRUPTED"


def test_resume_uses_frozen_runtime(tmp_path, monkeypatch):
    project = make_drawing_project(tmp_path / "project")
    source = _copy_source(tmp_path)
    shutil.copytree(ROOT / "node_modules", source / "node_modules", symlinks=True)
    resources = source / "src/vkf/project/resources.py"
    expand = "def expand_film(film: Film, graph: ResourceGraph, runtime: Path, output: Path) -> Film:\n"
    assert expand in resources.read_text()
    resources.write_text("import os\n" + resources.read_text().replace(expand, expand + """
    if os.environ.get("VKF_TEST_DISALLOW_EXPAND"):
        raise RuntimeError("Resume tried to expand drawings again")
"""))

    worker = source / "renderer/worker/frames.ts"
    before = "const bytes = await page.screenshot({path});"
    assert before in worker.read_text()
    worker.write_text("import { writeFileSync } from 'node:fs';\n" + worker.read_text().replace(before, before + """
      if (frame === 30 && process.env.VKF_TEST_FREEZE_WORKER) {
        writeFileSync(process.env.VKF_TEST_FREEZE_WORKER, String(process.pid));
        await new Promise<void>(resolve => setTimeout(resolve, 60000));
      }
"""))
    marker = tmp_path / "worker.pid"
    monkeypatch.chdir(tmp_path)
    for tool in ("ffmpeg", "ffprobe"):
        executable = os.environ.get(tool.upper() + "_PATH") or shutil.which(tool)
        assert executable
        wrapper = tmp_path / tool
        wrapper.write_text(f"#!/bin/sh\nexec {shlex.quote(executable)} \"$@\"\n")
        wrapper.chmod(0o755)
        monkeypatch.setenv(tool.upper() + "_PATH", "./" + tool)

    pythonpath = str(source / "src")
    cli = [sys.executable, "-m", "vkf"]
    with subprocess.Popen(
        [*cli, "render", str(project), "--range", "0:34", "--draft"],
        env={**os.environ, "PYTHONPATH": pythonpath, "VKF_TEST_FREEZE_WORKER": str(marker)},
    ) as process:
        try:
            worker_pid = _wait_for_worker(marker, process)
            browser_pid = _browser_pid(worker_pid)
            os.kill(worker_pid, signal.SIGKILL)
            assert process.wait(timeout=15) != 0
            _wait_until_exited(browser_pid)
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)

    (interrupted,) = build_status(project)
    assert interrupted.stages["frames"].status == "failed"
    assert interrupted.stages["frames"].diagnostics[0].code == "WORKER_EXIT"
    assert interrupted.groups[0].cache and interrupted.groups[1].cache is None
    build = project / "builds" / interrupted.build_id
    frozen = build / "runtime"
    manifest_bytes = (build / "manifest.json").read_bytes()

    # Invalid frozen bytes and mismatched tools both fail before stages restart.
    entry = frozen / "scripts/frozen_entry.py"
    original_entry = entry.read_bytes()
    entry.write_text("raise RuntimeError('invalid frozen entry executed')\n")
    with pytest.raises(VkfError, match="RUNTIME_CORRUPT"):
        resume_build(project, interrupted.build_id)
    entry.write_bytes(original_entry)
    resource = build / "input/draw/data.json"
    original_resource = resource.read_bytes()
    resource.write_bytes(b"damaged source")
    with pytest.raises(VkfError, match="BUILD_INPUT_INVALID"):
        resume_build(project, interrupted.build_id)
    resource.write_bytes(original_resource)
    probe = tmp_path / "ffprobe"
    original_probe = probe.read_bytes()
    probe.write_text("#!/bin/sh\necho 'ffprobe version mismatch'\n")
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT"):
        resume_build(project, interrupted.build_id)
    probe.write_bytes(original_probe)
    assert (build / "manifest.json").read_bytes() == manifest_bytes

    # Change the current code and content after the frozen worker has failed.
    live_python = source / "src/vkf/build/run.py"
    live_python.write_text('raise RuntimeError("development Python imported");\n')
    worker.write_text('throw new Error("development TypeScript executed");\n')
    draft = read_draft(project)
    data = json.loads(draft.bytes)
    data["settings"]["background"] = "#cc3300"
    edited = save_draft(project, draft.sha256, json.dumps(data).encode())
    monkeypatch.setenv("PYTHONPATH", pythonpath)
    monkeypatch.setenv("VKF_TEST_DISALLOW_EXPAND", "1")
    marker.unlink()

    # Cancel the resumed process while Chromium is active. The current Python
    # process owns the lock, so successful later resume also proves release.
    with subprocess.Popen(
        [*cli, "resume", str(project), interrupted.build_id],
        env={**os.environ, "VKF_TEST_FREEZE_WORKER": str(marker)},
    ) as process:
        try:
            worker_pid = _wait_for_worker(marker, process)
            browser_pid = _browser_pid(worker_pid)
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=20) != 0
            _wait_until_exited(worker_pid)
            _wait_until_exited(browser_pid)
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
    (cancelled,) = build_status(project)
    assert cancelled.stages["frames"].status == "interrupted"
    assert cancelled.groups[0].outcome == "reused"

    # The frozen writer outlives an abruptly killed launcher and must keep
    # competing CLI launches and direct frozen entry invocations out.
    marker.unlink()
    with subprocess.Popen(
        [*cli, "resume", str(project), interrupted.build_id],
        env={**os.environ, "VKF_TEST_FREEZE_WORKER": str(marker)},
    ) as launcher:
        writer_pid = None
        try:
            worker_pid = _wait_for_worker(marker, launcher)
            writer_pid = _parent_pid(worker_pid)
            assert _parent_pid(writer_pid) == launcher.pid
            browser_pid = _browser_pid(worker_pid)
            launcher.kill()
            assert launcher.wait(timeout=10) == -signal.SIGKILL
            os.kill(writer_pid, 0)
            active_manifest = (build / "manifest.json").read_bytes()
            with pytest.raises(VkfError, match="BUILD_BUSY"):
                resume_build(project, interrupted.build_id)
            with pytest.raises(VkfError, match="BUILD_BUSY"):
                run_build(project, BuildOptions())
            direct = subprocess.run(
                [sys.executable, "-I", str(entry), str(build)], capture_output=True, text=True, timeout=10,
            )
            assert direct.returncode != 0 and "BUILD_BUSY" in direct.stdout + direct.stderr
            assert (build / "manifest.json").read_bytes() == active_manifest
        finally:
            if writer_pid is not None:
                os.kill(writer_pid, signal.SIGINT)
                _wait_until_exited(writer_pid)
                _wait_until_exited(worker_pid)
                _wait_until_exited(browser_pid)
            if launcher.poll() is None:
                launcher.kill()

    # Prepare only dependencies beside frozen code, then remove the live repo.
    dependencies = frozen / "node_modules"
    assert not dependencies.exists()
    (source / "node_modules").rename(dependencies)
    shutil.rmtree(source)
    resumed = resume_build(project, interrupted.build_id)
    assert (resumed.build_id, resumed.revision_id, resumed.range) == (
        interrupted.build_id, interrupted.revision_id, FrameRange(start_frame=0, end_frame=34),
    )
    assert resumed.stages["checks"].status == "succeeded"
    assert resumed.media.frame_count == 34 and resumed.media.decode_errors == []
    assert read_draft(project).sha256 == edited.sha256
    assert resumed.rebuild_plan.reused_group_ids == ["opening"]
    assert resumed.rebuild_plan.rebuilt_group_ids == ["result"]
    assert resumed.groups[0].cache.output_refs == interrupted.groups[0].cache.output_refs
    assert not (frozen / "src/vkf/__pycache__").exists()


def test_legacy_resume_and_retry_unknown_are_explicit(project, capsys):
    attempt = "12345678-1234-1234-1234-123456789abc"
    build_id = f"{'a' * 24}-{attempt}"
    legacy = project / "builds" / build_id
    legacy.mkdir(parents=True)
    raw = json.dumps({"buildId": build_id, "attemptId": attempt}).encode()
    (legacy / "manifest.json").write_bytes(raw)
    assert main(["resume", str(project), build_id, "--retry-unknown"]) == 1
    assert "AUDIO_FEATURE_NOT_IMPLEMENTED" in capsys.readouterr().err
    assert main(["resume", str(project), build_id]) == 1
    assert "BUILD_VERSION_UNSUPPORTED" in capsys.readouterr().err
    assert (legacy / "manifest.json").read_bytes() == raw


def test_new_attempt_reuses_verified_frames(project):
    for path in (project / "assets/fonts").iterdir():
        shutil.copyfile(ROOT / "assets/fonts" / path.name, path)
    options = BuildOptions(range=FrameRange(start_frame=24, end_frame=34), draft=True)
    original = run_build(project, options)
    original_dir = project / "builds" / original.build_id
    bad = original_dir / original.groups[1].cache.output_refs[0].path
    bad.write_bytes(b"damaged cached PNG")

    rebuilt = run_build(project, options)
    assert (rebuilt.revision_id, rebuilt.range) == (original.revision_id, original.range)
    assert rebuilt.build_id != original.build_id
    assert rebuilt.rebuild_plan.reused_group_ids == ["opening"]
    assert rebuilt.rebuild_plan.rebuilt_group_ids == ["result"]
    assert rebuilt.rebuild_plan.reasons[0].code == "CACHE_INVALID"
    assert rebuilt.groups[0].source_build_id == original.build_id
    assert [group.cache.output_refs for group in rebuilt.groups] == [group.cache.output_refs for group in original.groups]
    assert bad.read_bytes() == b"damaged cached PNG"
    assert all(stage.status == "succeeded" for stage in rebuilt.stages.values())
    assert rebuilt.media == original.media


def test_drawing_alias_invalidates_with_identical_expansion(tmp_path):
    project = make_drawing_project(tmp_path / "drawing-alias")
    draft = read_draft(project)
    film = json.loads(draft.bytes)
    film["entities"][0]["drawingPath"] = "./draw/main.ts"
    save_draft(project, draft.sha256, json.dumps(film).encode())
    options = BuildOptions(range=FrameRange(start_frame=0, end_frame=2), draft=True)
    original = run_build(project, options)

    dependency = project / "draw/data.json"
    dependency.write_text(json.dumps(json.loads(dependency.read_bytes()), indent=2) + "\n")
    rebuilt = run_build(project, options)
    assert rebuilt.revision_id != original.revision_id
    assert rebuilt.rebuild_plan.reused_group_ids == []
    assert rebuilt.rebuild_plan.reasons[0].code == "GROUP_RESOURCES_CHANGED"
    assert rebuilt.groups[0].cache.output_refs == original.groups[0].cache.output_refs
