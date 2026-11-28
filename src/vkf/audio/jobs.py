import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from ..common.serialization import asset_ref, model_bytes
from ..model.common import AssetRef, Diagnostic, VkfError
from ..common.errors import error as project_error
from ..common.files import atomic_write, resource_path
from ..common.locking import write_lock
from .models import AudioJobResult, JobRecord

_JOB_ID = re.compile(r"[a-f0-9]{32}")


def _job_root(project: Path) -> Path:
    return resource_path(project, Path("audio/jobs"))


def job_path(project: Path, job_id: str) -> Path:
    if not _JOB_ID.fullmatch(job_id):
        raise project_error("AUDIO_JOB_INVALID", job_id, "Invalid job identifier")
    return resource_path(_job_root(project), Path(job_id))


def _read_job(path: Path) -> tuple[JobRecord, bytes]:
    try:
        raw = resource_path(path, Path("job.json")).read_bytes()
        job = JobRecord.model_validate_json(raw)
        if job.job_id != path.name:
            raise ValueError("Job ID differs from its directory")
        return job, raw
    except (OSError, ValueError) as exc:
        raise project_error("AUDIO_JOB_INVALID", path, "Cannot read recorded audio job") from exc


def read_audio_job(project: Path, job_id: str) -> JobRecord | None:
    directory = job_path(project, job_id)
    if not resource_path(directory, Path("job.json")).exists():
        return None
    job, _ = _read_job(directory)
    return job


def _live(job: JobRecord) -> JobRecord:
    if job.state not in ("reserved", "running"):
        return job
    try:
        os.kill(job.owner_pid, 0)
    except ProcessLookupError:
        return job.model_copy(update={"state": "unknown", "diagnostics": [Diagnostic(
            code="AUDIO_JOB_UNKNOWN", path=job.job_id, message="Job owner exited; submission outcome is unknown", ids=[],
        )]})
    except PermissionError:
        pass
    return job


def list_audio_jobs(project: Path) -> list[JobRecord]:
    root = _job_root(project)
    if not root.exists():
        return []
    jobs = [_live(_read_job(path.parent)[0]) for path in root.glob("*/job.json")
            if not path.parent.is_symlink() and _JOB_ID.fullmatch(path.parent.name)]
    return sorted(jobs, key=lambda job: (job.created_at, job.job_id))


def _record_unknown(directory: Path, job: JobRecord) -> None:
    # Caller holds the write lock. Keep terminal records immutable.
    if job.state == "unknown" and _read_job(directory)[0].state in ("reserved", "running"):
        atomic_write(resource_path(directory, Path("job.json")), model_bytes(job))


def terminal_job_files(project: Path, jobs: list[JobRecord]) -> list[tuple[JobRecord, AssetRef]]:
    """Pair each terminal record with the hash of the bytes it was read from."""
    snapshots = []
    with write_lock(project):
        for entry in jobs:
            directory = job_path(project, entry.job_id)
            stored, raw = _read_job(directory)
            job = _live(stored)
            if job.state not in ("succeeded", "failed", "unknown"):
                continue
            path = resource_path(directory, Path("job.json"))
            if job.state != stored.state:
                raw = model_bytes(job)
                atomic_write(path, raw)
            snapshots.append((job, asset_ref(path.relative_to(project).as_posix(), raw)))
    return snapshots


def run_job(
    project: Path, operation: Literal["generate", "align", "import"], key: str, request: bytes,
    execute: Callable[[Path], AudioJobResult], *, fresh: bool = False, retry: str | None = None,
    reuse_only: bool = False, accept_cached: Callable[[AudioJobResult], bool] | None = None,
) -> JobRecord:
    with write_lock(project):
        matching = [job for job in list_audio_jobs(project) if job.operation == operation and job.request_key == key]
        existing = matching[-1] if matching else None
        if retry is not None and (existing is None or existing.job_id != retry or existing.state != "unknown"):
            raise project_error("AUDIO_RETRY_INVALID", retry, "Retry requires the current matching unknown job")
        if existing is not None and retry is None:
            if existing.state in ("reserved", "running", "unknown") or (
                not fresh and existing.state == "succeeded" and (
                    accept_cached is None or (existing.result is not None and accept_cached(existing.result))
                )
            ):
                _record_unknown(job_path(project, existing.job_id), existing)
                return existing
        if reuse_only:
            raise project_error("AUDIO_RETRY_INVALID", operation, "Alignment retry requires existing source audio")
        id = uuid4().hex
        directory = job_path(project, id)
        directory.mkdir(parents=True)
        snapshot = directory / "request.json"
        atomic_write(snapshot, request)
        job = JobRecord(job_id=id, operation=operation, request_key=key, attempt_id=id, state="running",
                        owner_pid=os.getpid(), created_at=datetime.now(UTC).isoformat(), request=asset_ref(snapshot.relative_to(project).as_posix(), request))
        atomic_write(directory / "job.json", model_bytes(job))
    try:
        result = execute(directory)
        job = job.model_copy(update={"state": "succeeded", "result": result})
    except VkfError as exc:
        unknown = any(item.code in ("ADAPTER_UNKNOWN", "ADAPTER_INVALID") for item in exc.diagnostics)
        job = job.model_copy(update={"state": "unknown" if unknown else "failed", "diagnostics": exc.diagnostics})
    except OSError:
        job = job.model_copy(update={"state": "unknown", "diagnostics": [Diagnostic(
            code="AUDIO_JOB_UNKNOWN", path=id, message="Job output could not be saved; submission outcome is unknown",
            ids=[],
        )]})
    with write_lock(project):
        atomic_write(directory / "job.json", model_bytes(job))
    return job
