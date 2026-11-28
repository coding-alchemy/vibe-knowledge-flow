import os
import signal
import subprocess
import sys
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from ..model.common import Diagnostic, VkfError
from ..project import project_error, resource_path
from ..project.locking import project_lock
from ..project.snapshot import load_snapshot, read_frozen_ref
from ..worker import stop_process_group
from .models import BUILD_ID, BuildManifest, RuntimeManifest, read_build_manifest
from .runtime import RUNTIME_ROOT, MediaTools, verify_runtime_files


def frozen_build_runtime(directory: Path) -> tuple[Path, RuntimeManifest]:
    manifest = read_build_manifest(directory)
    if manifest is None:
        raise project_error("BUILD_VERSION_UNSUPPORTED", directory, "Use the original v1 runtime for this build")
    snapshot = load_snapshot(directory, manifest)
    try:
        raw = read_frozen_ref(directory, "runtime.json", manifest.runtime_ref)
        expected = RuntimeManifest.model_validate_json(raw, by_alias=True, by_name=False)
        if expected.model_dump(exclude={"files"}) != snapshot.toolchain.model_dump(
            exclude={"theme_ref", "font_refs"},
        ):
            raise ValueError("Runtime manifest differs from frozen toolchain")
    except (OSError, ValueError, VkfError) as exc:
        raise project_error("RUNTIME_CORRUPT", directory, str(exc)) from exc
    runtime = resource_path(directory, Path("runtime"))
    if not runtime.is_dir():
        raise project_error("RUNTIME_CORRUPT", runtime, "Frozen runtime directory is missing")
    return runtime, expected


def verified_runtime_path(directory: Path) -> Path:
    runtime, expected = frozen_build_runtime(directory)
    verify_runtime_files(runtime, expected)
    return runtime


def resume_build(project: Path, build_id: str) -> BuildManifest:
    if not BUILD_ID.fullmatch(build_id):
        raise project_error("BUILD_ID_INVALID", "/buildId", "Expected a build attempt ID")
    project = project.resolve(strict=True)
    # The launcher performs read-only preflight. The isolated writer must
    # acquire its own claim before rechecking inputs or preparing dependencies.
    with project_lock(project, "build"):
        directory = resource_path(project, Path("builds") / build_id)
        runtime = verified_runtime_path(directory)

    return execute_frozen_runtime(directory, runtime, RUNTIME_ROOT, MediaTools.resolve())


def execute_frozen_runtime(
    directory: Path, runtime: Path, local_dependencies: Path, tools: MediaTools, *,
    parent_build_claim: str | None = None,
) -> BuildManifest:
    environment = {
        **os.environ, "FFMPEG_PATH": str(tools.ffmpeg), "FFPROBE_PATH": str(tools.ffprobe),
    }
    entry = runtime / "scripts/frozen_entry.py"
    command = [sys.executable, "-I", str(entry), str(directory), str(local_dependencies)]
    operation = "RESUME"
    if parent_build_claim is not None:
        command.extend(["--fresh-from", parent_build_claim])
        operation = "BUILD"
    try:
        process = subprocess.Popen(
            command, cwd=runtime, env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, start_new_session=True,
        )
    except OSError as exc:
        raise project_error(f"{operation}_START", entry, str(exc)) from exc
    with process:
        try:
            raw, _ = process.communicate()
        except BaseException:
            # Give the writer time to stop its worker, save the stage, and release its claim.
            stop_process_group(process, signal.SIGINT, grace_s=15)
            raise

    # Use the writer's own result. A later resume may already have acquired
    # the lock and started updating the on-disk manifest.
    try:
        if process.returncode == 0:
            manifest = BuildManifest.model_validate_json(raw, by_alias=True, by_name=False)
            if (manifest.build_id == directory.name and manifest.finished_at is not None
                    and manifest.stages["checks"].status == "succeeded"):
                return manifest
        else:
            diagnostics = TypeAdapter(list[Diagnostic]).validate_json(raw, by_alias=True, by_name=False)
            if diagnostics:
                raise VkfError(diagnostics)
    except (KeyError, ValidationError):
        pass
    raise project_error(f"{operation}_FAILED", directory, f"Frozen entry exited with status {process.returncode}")
