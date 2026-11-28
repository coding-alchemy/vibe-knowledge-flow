import json
import math
import subprocess
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

from .common.process import stop_process_group as stop_process_group
from .model.common import VkfError
from .model.worker import (
    AnalyzeDrawingResult, ExpandDrawingsResult, FramesResult, InspectLayoutPayload, LayoutReport,
    RenderFramesPayload, WorkerRequest, WorkerResult,
)
from .project import project_error

_TRANSPORT_PREFIX = ".worker-"


def _read_result(path: Path, output: Path, request: WorkerRequest) -> WorkerResult:
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Missing or invalid result file")
        result = WorkerResult.model_validate_json(path.read_bytes(), by_alias=True, by_name=False)
        if result.request_id != request.request_id or result.protocol_version != request.protocol_version:
            raise ValueError("Result identity differs from request")
        if not result.ok:
            if result.payload is not None or result.output_refs or not result.diagnostics:
                raise ValueError("Invalid failed result")
            raise VkfError(result.diagnostics)
        expected = {
            "analyze-drawing": AnalyzeDrawingResult,
            "expand-drawings": ExpandDrawingsResult,
            "inspect-layout": LayoutReport,
            "render-frames": FramesResult,
        }[request.operation]
        if not isinstance(result.payload, expected) or result.diagnostics:
            raise ValueError("Invalid successful result")
        if isinstance(result.payload, FramesResult) and isinstance(request.payload, RenderFramesPayload):
            frames = result.payload.frames
            requested_range = request.payload.range
            if (result.payload.range != requested_range
                    or len(frames) != requested_range.end_frame - requested_range.start_frame
                    or any(item.frame != frame for frame, item in enumerate(frames, requested_range.start_frame))
                    or [item.asset for item in frames] != result.output_refs):
                raise ValueError("Frame manifest differs from request or output references")
            directory = Path(frames[0].asset.path).parent
            for index, item in enumerate(frames):
                if Path(item.asset.path) != directory / f"{index:08d}.png":
                    raise ValueError("Frame artifacts must share a directory and use zero-based PNG filenames")
        if isinstance(result.payload, LayoutReport) and isinstance(request.payload, InspectLayoutPayload):
            if (result.output_refs or result.payload.sampled_frames != request.payload.frames
                    or any(issue.frame not in request.payload.frames for issue in result.payload.diagnostics)):
                raise ValueError("Layout report differs from requested frames")
        seen: set[Path] = set()
        for ref in result.output_refs:
            artifact = output / ref.path
            actual = artifact.resolve(strict=True)
            if actual != artifact or not actual.is_relative_to(output) or not actual.is_file() or actual in seen:
                raise ValueError(f"Invalid output path: {ref.path}")
            if actual.relative_to(output).parts[0].casefold().startswith(_TRANSPORT_PREFIX):
                raise ValueError(f"Output path refers to a worker transport directory: {ref.path}")
            seen.add(actual)
            with actual.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != ref.sha256:
                    raise ValueError(f"Output hash differs: {ref.path}")
        return result
    except (OSError, ValueError, RuntimeError) as exc:
        raise project_error("WORKER_PROTOCOL", path.name, str(exc)) from exc


def call_worker(
    request: WorkerRequest, *, runtime: Path, output_dir: Path, timeout_s: float,
) -> WorkerResult:
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("Worker timeout must be positive and finite")
    runtime = runtime.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir.resolve(strict=True)
    with TemporaryDirectory(prefix=_TRANSPORT_PREFIX, dir=output) as directory:
        request_path = Path(directory) / "request.json"
        result_path = Path(directory) / "result.json"
        message = request.model_dump(by_alias=True, mode="json")
        message.update(outputDir=str(output), resultPath=str(result_path))
        try:
            data = json.dumps(message, allow_nan=False, ensure_ascii=True).encode()
            WorkerRequest.model_validate_json(data, by_alias=True, by_name=False)
        except ValueError as exc:
            raise project_error("WORKER_PROTOCOL", "request.json", str(exc)) from exc
        request_path.write_bytes(data)
        try:
            process = subprocess.Popen(
                ["node", "--import", "tsx", str(runtime / "renderer/worker/main.ts"), str(request_path)],
                cwd=runtime, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise project_error("WORKER_START", "request.json", str(exc)) from exc
        try:
            exit_code = process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            stop_process_group(process)
            raise project_error("WORKER_TIMEOUT", "request.json", f"Worker exceeded {timeout_s:g} s") from exc
        except BaseException:
            stop_process_group(process)
            raise
        if exit_code:
            stop_process_group(process)
            raise project_error("WORKER_EXIT", "request.json", f"Worker exited with status {exit_code}")
        return _read_result(result_path, output, request)
