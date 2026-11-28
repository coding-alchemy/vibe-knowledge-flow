from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile, rmtree
from tempfile import TemporaryDirectory

from ..model.capabilities import audio_kind
from ..model.common import AssetRef, ContractModel, FrameRange, VkfError
from ..model.worker import FramesResult, InspectLayoutPayload, LayoutReport, RenderedFrame, RenderFramesPayload, WorkerRequest
from ..music.credits import music_credits
from ..project import project_error, resource_path
from ..project.edit import atomic_write
from ..project.locking import project_lock
from ..project.snapshot import freeze_build_input, load_snapshot
from ..themes import load_theme
from ..timeline.compile import compile_timeline
from ..timeline.music import build_music_request
from ..timeline.packet import ScenePacket, build_scene_packet
from ..worker import call_worker
from .cache import frame_name, group_directory, group_record, plan_rebuild, shot_groups, verify_group
from .media import encode_video, write_mixed_audio, write_narration, write_silence
from ..timeline.subtitles import write_srt
from .models import AUDIO_FILENAMES, BUILD_ID, MUSIC_CREDITS, BuildManifest, BuildOptions, Snapshot, StageName, StageRecord, model_bytes, read_build_manifest
from .resume import execute_frozen_runtime, verified_runtime_path
from .runtime import RUNTIME_ROOT, MediaTools
from .sampling import sample_layout_frames


def _file_ref(root: Path, path: Path) -> AssetRef:
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    return AssetRef(path=path.relative_to(root).as_posix(), sha256=digest)


def _write_model(root: Path, path: Path, model: ContractModel) -> AssetRef:
    atomic_write(path, model_bytes(model))
    return _file_ref(root, path)


@contextmanager
def _stage(directory: Path, manifest: BuildManifest, name: StageName) -> Iterator[StageRecord]:
    path = directory / "manifest.json"
    stage = manifest.stages[name]
    stage.status = "running"
    stage.output_refs = []
    stage.diagnostics = []
    atomic_write(path, model_bytes(manifest))
    try:
        yield stage
        stage.status = "succeeded"
        atomic_write(path, model_bytes(manifest))
    except (VkfError, OSError, ValueError, KeyboardInterrupt) as exc:
        interrupted = isinstance(exc, KeyboardInterrupt)
        if isinstance(exc, VkfError):
            error = exc
        elif interrupted:
            error = project_error("BUILD_INTERRUPTED", name, "Build interrupted by SIGINT")
        else:
            error = project_error("BUILD_STAGE_FAILED", name, str(exc))
        stage.status = "interrupted" if interrupted else "failed"
        stage.output_refs = []
        stage.diagnostics = error.diagnostics
        manifest.finished_at = None
        manifest.outputs = []
        manifest.media = None
        atomic_write(path, model_bytes(manifest))
        if interrupted:
            raise
        raise error from (None if error is exc else exc)


def build_status(project: Path, *, skip_invalid: bool = False) -> list[BuildManifest]:
    root = project.resolve(strict=True)
    builds = resource_path(root, Path("builds"))
    records: list[BuildManifest] = []
    if not builds.exists():
        return records
    for directory in builds.iterdir():
        if BUILD_ID.fullmatch(directory.name) and directory.is_dir():
            try:
                if manifest := read_build_manifest(resource_path(builds, Path(directory.name))):
                    records.append(manifest)
            except VkfError:
                if not skip_invalid:
                    raise
    return sorted(records, key=lambda item: (item.started_at, item.build_id), reverse=True)


def run_build(project: Path, options: BuildOptions) -> BuildManifest:
    with project_lock(project, "build") as claim:
        assert claim is not None
        snapshot, tools = freeze_build_input(project, options, RUNTIME_ROOT)
        runtime = verified_runtime_path(snapshot.build_dir)
        return execute_frozen_runtime(
            snapshot.build_dir, runtime, RUNTIME_ROOT, tools, parent_build_claim=claim.name,
        )


def _remove_generated_path(root: Path, relative: Path) -> Path:
    path = resource_path(root, relative.parent) / relative.name
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        rmtree(path)
    return path


def _render_groups(
    snapshot: Snapshot, manifest: BuildManifest, previous: BuildManifest | None, packet: ScenePacket,
    frame_range: FrameRange,
) -> tuple[FramesResult, Path]:
    build_dir = snapshot.build_dir
    sequence_dir = _remove_generated_path(build_dir, Path("stages/frames/sequence"))
    sequence_dir.mkdir(parents=True)
    pending = resource_path(build_dir, Path("stages/frame-cache"))
    pending.mkdir(parents=True, exist_ok=True)
    # Save each completed group's evidence before beginning the next worker.
    assert manifest.rebuild_plan is not None
    reuse_count = len(manifest.rebuild_plan.reused_group_ids)
    frames: list[RenderedFrame] = []
    for index, group in enumerate(manifest.groups):
        relative = group_directory(index)
        cache_dir = pending / str(index)
        expected = group_record(snapshot, packet, group)
        reuse = index < reuse_count
        if reuse:
            assert previous is not None
            old = previous.groups[index].cache
            assert old is not None
            source_dir = build_dir.parent / previous.build_id
            if source_dir != build_dir:
                _remove_generated_path(build_dir, relative).mkdir()
                for ref in old.output_refs:
                    source = resource_path(source_dir, Path(ref.path))
                    copyfile(source, cache_dir / source.name)
            expected.output_refs = old.output_refs
        else:
            with TemporaryDirectory(dir=pending, prefix=".group-") as output:
                result = call_worker(WorkerRequest(
                    protocol_version=1, request_id=f"frames-{index}", operation="render-frames",
                    payload=RenderFramesPayload(packet_path=str(build_dir / "scene.json"),
                                                resources_root=str(snapshot.input_dir), range=group.range),
                ), runtime=snapshot.runtime_dir, output_dir=Path(output),
                    timeout_s=60 + (group.range.end_frame - group.range.start_frame))
                assert isinstance(result.payload, FramesResult)
                worker_frames = Path(output) / Path(result.payload.frames[0].asset.path).parent
                for artifact in result.payload.frames:
                    artifact.asset.path = (relative / Path(artifact.asset.path).name).as_posix()
                _remove_generated_path(build_dir, relative)
                worker_frames.rename(cache_dir)
                expected.output_refs = [frame.asset for frame in result.payload.frames]

        if not verify_group(expected, build_dir, directory=relative):
            raise project_error("CACHE_INVALID", relative, "Frame artifacts differ from the expected group")
        group.cache = expected
        group.outcome = "reused" if reuse else "rebuilt"
        group.source_build_id = previous.build_id if reuse and previous else None
        atomic_write(build_dir / "manifest.json", model_bytes(manifest))
        for frame, ref in enumerate(expected.output_refs, group.range.start_frame):
            target = sequence_dir / frame_name(frame - frame_range.start_frame)
            copyfile(build_dir / ref.path, target)
            copied = _file_ref(build_dir, target)
            if copied.sha256 != ref.sha256:
                raise project_error("CACHE_INVALID", target, "Frame bytes changed during materialization")
            frames.append(RenderedFrame(frame=frame, asset=copied))
    return FramesResult(range=frame_range, frames=frames), sequence_dir


def execute_frozen_build(build_dir: Path, *, fresh: bool = False) -> BuildManifest:
    """Execute with verified runtime files and the project build lock held."""
    build_dir = build_dir.resolve(strict=True)
    manifest = read_build_manifest(build_dir)
    if manifest is None:
        raise project_error("BUILD_VERSION_UNSUPPORTED", build_dir, "Expected a v2 frozen build")

    tools = MediaTools.resolve()
    if tools.versions() != (manifest.toolchain.ffmpeg_version, manifest.toolchain.ffprobe_version):
        raise project_error("RUNTIME_ENVIRONMENT", build_dir, "Media tool versions differ from the frozen runtime")

    # A resumed attempt compares its own verified group records. A new attempt
    # may instead use records from a previous build of the same project.
    resuming = not fresh and bool(manifest.groups)
    previous = None
    if resuming:
        previous = manifest.model_copy(deep=True)
    elif fresh:
        previous = next((item for item in build_status(build_dir.parent.parent, skip_invalid=True)
                         if item.build_id != manifest.build_id and any(group.cache for group in item.groups)), None)
    manifest.finished_at = None
    manifest.outputs = []
    manifest.media = None
    manifest.compiled = None
    manifest.rebuild_plan = None
    manifest.stages = {
        name: StageRecord(input_hash=stage.input_hash, output_refs=[], diagnostics=[])
        for name, stage in manifest.stages.items()
    }
    with _stage(build_dir, manifest, "timeline") as stage:
        snapshot = load_snapshot(build_dir, manifest)
        settings = snapshot.film.settings
        theme = load_theme(settings.theme_id, settings.background, assets=snapshot.runtime_dir / "assets")
        timeline = compile_timeline(snapshot.film, theme)
        frame_range = snapshot.options.range
        if not timeline.total_frames or (frame_range is not None and frame_range.end_frame > timeline.total_frames):
            raise project_error("RENDER_RANGE_INVALID", "/range", "Expected a nonempty range within the timeline")
        if frame_range is None:
            frame_range = FrameRange(start_frame=0, end_frame=timeline.total_frames)
        if manifest.range is not None and manifest.range != frame_range:
            raise project_error("BUILD_INPUT_INVALID", build_dir, "Manifest range differs from the frozen timeline")
        manifest.range = frame_range
        if not resuming:
            manifest.groups = shot_groups(snapshot, timeline)
        packet = build_scene_packet(snapshot.film, timeline, theme, snapshot.resources,
                                    snapshot.build_id, snapshot.revision_id)
        packet_path = build_dir / "scene.json"
        subtitle_path = build_dir / "subtitles.srt"
        atomic_write(subtitle_path, write_srt(timeline.cues, frame_range))
        subtitle_ref = _file_ref(build_dir, subtitle_path)
        compiled = {
            "timeline": _write_model(build_dir, build_dir / "timeline.json", timeline),
            "scene": _write_model(build_dir, packet_path, packet),
        }
        manifest.compiled = compiled
        stage.output_refs = [*compiled.values(), subtitle_ref]

    with _stage(build_dir, manifest, "layout") as stage:
        result = call_worker(WorkerRequest(
            protocol_version=1, request_id="layout", operation="inspect-layout",
            payload=InspectLayoutPayload(packet_path=str(packet_path), resources_root=str(snapshot.input_dir),
                                         frames=sample_layout_frames(packet, frame_range)),
        ), runtime=snapshot.runtime_dir, output_dir=build_dir / "stages/layout", timeout_s=120)
        assert isinstance(result.payload, LayoutReport)
        compiled["layout"] = _write_model(build_dir, build_dir / "layout.json", result.payload)
        stage.output_refs = [compiled["layout"]]

    with _stage(build_dir, manifest, "frames") as stage:
        manifest.rebuild_plan = plan_rebuild(previous, snapshot, timeline, packet=packet)
        manifest.groups = shot_groups(snapshot, timeline)
        if resuming and previous is not None:
            prefix = len(manifest.rebuild_plan.reused_group_ids)
            # Keep the verified prefix durable if interrupted during materialization.
            for group, old in zip(manifest.groups[:prefix], previous.groups):
                group.cache = old.cache
        atomic_write(build_dir / "manifest.json", model_bytes(manifest))
        rendered, frames_dir = _render_groups(snapshot, manifest, previous, packet, frame_range)
        stage.output_refs = [
            _write_model(build_dir, build_dir / "frames.json", rendered),
            *(frame.asset for frame in rendered.frames),
        ]

    kind = audio_kind(snapshot.film)
    with _stage(build_dir, manifest, "silence" if kind == "silent" else "audio") as stage:
        audio_path = build_dir / AUDIO_FILENAMES[kind]
        if kind == "mixed":
            audio = write_mixed_audio(audio_path, timeline, snapshot.input_dir, frame_range)
            credits_path = build_dir / MUSIC_CREDITS
            request = build_music_request(timeline, frame_range)
            atomic_write(credits_path, music_credits(request, snapshot.input_dir).encode())
            stage.output_refs = [_file_ref(build_dir, audio_path), _file_ref(build_dir, credits_path)]
        elif kind == "narration":
            audio = write_narration(audio_path, timeline, snapshot.input_dir, frame_range)
            stage.output_refs = [_file_ref(build_dir, audio_path)]
        else:
            audio = write_silence(audio_path, frame_range)
            stage.output_refs = [_file_ref(build_dir, audio_path)]

    with _stage(build_dir, manifest, "encode") as stage:
        video_path = build_dir / "video.mp4"
        report = encode_video(frames_dir, audio, frame_range, video_path, tools=tools, audio_mode=kind)
        video_ref = _file_ref(build_dir, video_path)
        stage.output_refs = [video_ref]

    with _stage(build_dir, manifest, "checks") as stage:
        if (report.width, report.height) != (packet.width, packet.height):
            raise project_error("MEDIA_PROBE", video_path, "Encoded size differs from the scene packet")
        stage.output_refs = [_write_model(build_dir, build_dir / "media.json", report)]
        manifest.media = report
        manifest.outputs = [video_ref, subtitle_ref]
        manifest.finished_at = datetime.now(UTC).isoformat()
    return manifest
