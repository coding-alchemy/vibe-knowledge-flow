from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from typing import Literal

from ..build.completed import build_music_credits_ref, completed_build
from ..build.media import probe_media
from ..build.models import AUDIO_FILENAMES, BUILD_ID, MUSIC_CREDITS, BuildManifest, MediaReport, RuntimeManifest, Snapshot, Toolchain, asset_ref, model_bytes
from ..build.resume import frozen_build_runtime
from ..build.runtime import RUNTIME_ROOT, verify_runtime_files
from ..model.capabilities import audio_kind, require_supported_audio
from ..model.common import AssetRef, ContractModel, FrameRange, Omittable, ResourcePath, Sha256, VkfError
from ..model.film import parse_film
from ..model.worker import LayoutReport
from ..project import project_error, resource_path
from ..project.edit import Draft, atomic_write, read_draft
from ..project.locking import project_lock
from ..project.resources import ResourceGraph, collect_resources, verify_live_resources
from ..project.snapshot import input_revision, load_snapshot, read_frozen_ref
from ..timeline.packet import ScenePacket
from ..timeline.subtitles import write_srt
from .portable import make_portable, portable_files, portable_refs
from .review import (
    NarrationReviewContext, ReviewRecord, ReviewStatus, narration_review_context, read_reviews, review_status,
)

type DeliveryStatus = Literal["current", "historical", "unverifiable", "none"]
_POINTER = Path("current-export.json")
_OUTPUTS = ("video.mp4", "subtitles.srt")
_EXPORT_METADATA = {"manifest.json", "quality.json"}
_REQUIRED_PAYLOAD = {*_OUTPUTS, "README.md", "project/film.json", "expanded-film.json",
                     "runtime.json", "runtime/launch.py"}


class ExportPointer(ContractModel):
    build_id: str
    revision_id: Sha256
    export_dir: ResourcePath


class DeliveryState(ContractModel):
    state: DeliveryStatus
    pointer: ExportPointer | None = None


class ExportResult(ContractModel):
    build_id: str
    revision_id: Sha256
    export_dir: Path
    current: bool


class ExportManifest(ContractModel):
    export_version: Literal[1]
    origin_build_id: str
    revision_id: Sha256
    range: FrameRange
    full_delivery: bool
    state_at_export: Literal["current", "historical", "unverifiable"]
    toolchain: Toolchain
    media: MediaReport
    artifacts: list[AssetRef]


class ExportQuality(ContractModel):
    origin_build_id: str
    revision_id: Sha256
    range: FrameRange
    media: MediaReport
    layout: LayoutReport
    reviews: list[ReviewRecord]
    review_status: ReviewStatus
    audio_sha256: Omittable[Sha256] = None


@dataclass(frozen=True)
class _Target:
    directory: Path
    build: BuildManifest
    snapshot: Snapshot
    runtime: RuntimeManifest
    range: FrameRange
    full_delivery: bool
    layout: LayoutReport
    media: MediaReport
    outputs: list[AssetRef]
    narration: NarrationReviewContext | None


@dataclass(frozen=True)
class _LiveInput:
    draft: Draft
    graph: ResourceGraph

    @property
    def revision_id(self) -> str:
        return input_revision(self.draft.sha256, self.graph.refs)


def _capture_live_input(project: Path) -> _LiveInput | None:
    try:
        resource_path(project, Path("film.json"))
        draft = read_draft(project)
        require_supported_audio(draft.film)
        return _LiveInput(draft, collect_resources(project, draft.film, RUNTIME_ROOT))
    except (OSError, ValueError, VkfError):
        return None


def _live_revision(project: Path, live: _LiveInput | None) -> str | None:
    if live is None:
        return None
    try:
        verify_live_resources(project, live.draft.film, live.graph)
        if resource_path(project, Path("film.json")).read_bytes() == live.draft.bytes:
            return live.revision_id
    except (OSError, ValueError, VkfError):
        pass
    return None


def _status(revision: str | None, target_revision: str, full_delivery: bool) -> Literal[
    "current", "historical", "unverifiable",
]:
    if revision is None:
        return "unverifiable"
    return "current" if full_delivery and revision == target_revision else "historical"


def _export_path(project: Path, build_id: str) -> Path:
    if not BUILD_ID.fullmatch(build_id):
        raise project_error("BUILD_ID_INVALID", "/buildId", "Expected a v2 build ID")
    return resource_path(project, Path("exports") / build_id)


def _verify_asset(directory: Path, ref: AssetRef) -> None:
    relative = Path(ref.path)
    if relative.as_posix() != ref.path:
        raise ValueError(f"Noncanonical artifact path: {ref.path}")
    path = resource_path(directory, relative)
    if not path.is_file():
        raise ValueError(f"Missing artifact: {ref.path}")
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != ref.sha256:
            raise ValueError(f"Artifact hash differs: {ref.path}")


def _verify_payload(directory: Path, artifacts: list[AssetRef], *, has_metadata: bool = False) -> None:
    paths = {ref.path for ref in artifacts}
    folded = {path.casefold() for path in paths}
    if len(folded) != len(artifacts) or folded & _EXPORT_METADATA or _REQUIRED_PAYLOAD - paths:
        raise ValueError("Export has missing, reserved or colliding artifact paths")
    files = set()
    for path in directory.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"Unexpected export entry: {path}")
        if path.is_file():
            files.add(path.relative_to(directory).as_posix())
    expected = paths | _EXPORT_METADATA if has_metadata else paths
    if files != expected:
        raise ValueError("Export files differ from the manifest")
    for ref in artifacts:
        _verify_asset(directory, ref)


def _read_export(directory: Path) -> tuple[ExportManifest, ExportQuality]:
    try:
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("Expected an export directory")
        manifest_path = resource_path(directory, Path("manifest.json"))
        manifest = ExportManifest.model_validate_json(manifest_path.read_bytes(), by_alias=True, by_name=False)
        if not BUILD_ID.fullmatch(manifest.origin_build_id):
            raise ValueError("Invalid origin build ID")
        quality_ref, = (ref for ref in manifest.artifacts if ref.path == "quality.json")
        _verify_payload(directory, [ref for ref in manifest.artifacts if ref.path != "quality.json"],
                        has_metadata=True)
        _verify_asset(directory, quality_ref)

        runtime = RuntimeManifest.model_validate_json((directory / "runtime.json").read_bytes(),
                                                      by_alias=True, by_name=False)
        if runtime.model_dump(exclude={"files"}) != manifest.toolchain.model_dump(exclude={"theme_ref", "font_refs"}):
            raise ValueError("Export runtime differs from its toolchain")
        verify_runtime_files(directory / "runtime", runtime, portable=True)
        quality = ExportQuality.model_validate_json((directory / "quality.json").read_bytes(),
                                                   by_alias=True, by_name=False)
        if ((quality.origin_build_id, quality.revision_id, quality.range, quality.media) !=
                (manifest.origin_build_id, manifest.revision_id, manifest.range, manifest.media)
                or quality.review_status.blocking_issues or quality.review_status.covered_ranges != [manifest.range]
                or manifest.media.frame_count != manifest.range.end_frame - manifest.range.start_frame
                or manifest.media.decode_errors or not manifest.media.has_audio
                or (manifest.state_at_export == "current" and not manifest.full_delivery)):
            raise ValueError("Quality evidence does not describe the delivered range")
        film = parse_film((directory / "project/film.json").read_bytes())
        kind = audio_kind(film)
        audio_outputs = {ref.path: ref for ref in manifest.artifacts
                         if ref.path in {*AUDIO_FILENAMES.values(), MUSIC_CREDITS}}
        required_audio = {AUDIO_FILENAMES[kind]} if kind != "silent" else set()
        if kind == "mixed":
            required_audio.add(MUSIC_CREDITS)
        wav = audio_outputs.get(AUDIO_FILENAMES[kind])
        if (set(audio_outputs) != required_audio or (manifest.media.audio_channels == 2) != (kind == "mixed")
                or quality.audio_sha256 != (wav.sha256 if wav is not None else None)):
            raise ValueError("Delivered audio or credits differ from the portable Film or quality report")
        for record in quality.reviews:
            if record.audio_sha256 is not None and (wav is None or record.audio_sha256 != wav.sha256):
                raise ValueError("Review audio does not identify the delivered WAV")
        return manifest, quality
    except (OSError, ValueError, VkfError) as exc:
        raise project_error("EXPORT_INVALID", directory, str(exc)) from exc


def verify_export(directory: Path) -> ExportManifest:
    manifest, _ = _read_export(directory)
    return manifest


def _read_target(project: Path, build_id: str) -> _Target:
    directory, build = completed_build(project, build_id)
    snapshot = load_snapshot(directory, build)
    runtime_dir, runtime = frozen_build_runtime(directory)
    verify_runtime_files(runtime_dir, runtime)
    assert build.range is not None and build.media is not None and build.compiled is not None
    try:
        packet = ScenePacket.model_validate_json(read_frozen_ref(directory, "scene.json", build.compiled["scene"]),
                                                by_alias=True, by_name=False)
        layout = LayoutReport.model_validate_json(read_frozen_ref(directory, "layout.json", build.compiled["layout"]),
                                                  by_alias=True, by_name=False)
        if ((packet.build_id, packet.revision_id) != (build_id, build.revision_id)
                or build.range.end_frame > packet.total_frames
                or (build.media.width, build.media.height, build.media.fps) != (packet.width, packet.height, packet.fps)
                or not build.media.has_audio):
            raise ValueError("Completed artifacts differ from the frozen scene or media contract")
        media_ref, = build.stages["checks"].output_refs
        if read_frozen_ref(directory, "media.json", media_ref) != model_bytes(build.media):
            raise ValueError("Media report differs from the completed build")
        outputs = {ref.path: ref for ref in build.outputs}
        if set(outputs) != set(_OUTPUTS) or len(build.outputs) != len(_OUTPUTS):
            raise ValueError("Completed build must contain one MP4 and one SRT")
        for ref in build.outputs:
            _verify_asset(directory, ref)
        narration = narration_review_context(directory, build)
        if (directory / "subtitles.srt").read_bytes() != write_srt(packet.cues, build.range):
            raise ValueError("Subtitle file differs from the frozen cues and rendered range")
        if narration is not None:
            if narration.cues != packet.cues:
                raise ValueError("Narration and scene cue timing differ")
            path = AUDIO_FILENAMES[audio_kind(snapshot.film)]
            outputs[path] = AssetRef(path=path, sha256=narration.audio_sha256)
        if credits := build_music_credits_ref(directory, build):
            outputs[credits.path] = credits
    except (KeyError, OSError, ValueError, VkfError) as exc:
        raise project_error("EXPORT_INVALID", directory, str(exc)) from exc
    full = not build.draft and build.range.start_frame == 0 and build.range.end_frame == packet.total_frames
    return _Target(directory, build, snapshot, runtime, build.range, full, layout, build.media, list(outputs.values()), narration)


def _quality(project: Path, target: _Target) -> ExportQuality:
    build = target.build
    reviews = read_reviews(project, build.build_id)
    status = review_status(reviews, build, target.range, narration=target.narration)
    if status.blocking_issues:
        raise VkfError(status.blocking_issues)
    quality = ExportQuality(origin_build_id=build.build_id, revision_id=build.revision_id, range=target.range,
                            layout=target.layout, media=target.media, reviews=reviews, review_status=status)
    if target.narration is not None:
        quality.audio_sha256 = target.narration.audio_sha256
    return quality


def _verify_existing(directory: Path, target: _Target) -> None:
    exported, quality = _read_export(directory)
    build = target.build
    if ((exported.origin_build_id, exported.revision_id, exported.range, exported.full_delivery,
         exported.toolchain, exported.media) !=
            (build.build_id, build.revision_id, target.range, target.full_delivery, build.toolchain, target.media)):
        raise project_error("EXPORT_INVALID", directory, "Existing export differs from the completed build")
    expected = [*target.outputs, *portable_refs(portable_files(target.snapshot, target.runtime))]
    if ({ref.path: ref for ref in exported.artifacts if ref.path != "quality.json"} !=
            {ref.path: ref for ref in expected}):
        raise project_error("EXPORT_INVALID", directory, "Export artifacts differ from the completed build")
    if quality.layout != target.layout or quality.review_status != review_status(quality.reviews, build, target.range, narration=target.narration):
        raise project_error("EXPORT_INVALID", directory, "Export quality differs from the completed build evidence")


def _pointer(build_id: str, revision_id: str) -> ExportPointer:
    return ExportPointer(build_id=build_id, revision_id=revision_id, export_dir=f"exports/{build_id}")


def _set_pointer(project: Path, target: _Target) -> None:
    atomic_write(resource_path(project, _POINTER), model_bytes(_pointer(target.build.build_id, target.build.revision_id)))


def _result(directory: Path, target: _Target, current: bool) -> ExportResult:
    return ExportResult(build_id=target.build.build_id, revision_id=target.build.revision_id,
                        export_dir=directory, current=current)


def publish_build(project: Path, build_id: str) -> ExportResult:
    project = project.resolve(strict=True)
    with project_lock(project, "build"):
        directory = _export_path(project, build_id)
        target = _read_target(project, build_id)
        _quality(project, target)
        live = _capture_live_input(project)
        directory.parent.mkdir(exist_ok=True)
        if directory.exists():
            _verify_existing(directory, target)
            with project_lock(project, "write"):
                _quality(project, target)
                current = _status(_live_revision(project, live), target.build.revision_id, target.full_delivery) == "current"
                if current:
                    _set_pointer(project, target)
            return _result(directory, target, current)

        with TemporaryDirectory(dir=directory.parent, prefix=".staging-") as temporary:
            staged = Path(temporary) / "package"
            portable = make_portable(target.snapshot, staged)
            for ref in target.outputs:
                copyfile(target.directory / ref.path, staged / ref.path)
            payload = [*portable.artifacts, *target.outputs]
            try:
                _verify_payload(staged, payload)
            except (OSError, ValueError, VkfError) as exc:
                raise project_error("EXPORT_INVALID", staged, str(exc)) from exc
            if probe_media(staged / "video.mp4", target.range,
                           audio_mode=audio_kind(target.snapshot.film)) != target.media:
                raise project_error("EXPORT_INVALID", "video.mp4", "Staged media differs from the completed build")
            # The build lock protects the frozen target from resume. Review and
            # draft writers share only the short lock used for final publication.
            with project_lock(project, "write"):
                quality = model_bytes(_quality(project, target))
                status = _status(_live_revision(project, live), target.build.revision_id, target.full_delivery)
                manifest = ExportManifest(
                    export_version=1, origin_build_id=build_id, revision_id=target.build.revision_id,
                    range=target.range, full_delivery=target.full_delivery, state_at_export=status,
                    toolchain=target.build.toolchain, media=target.media,
                    artifacts=[*payload, asset_ref("quality.json", quality)],
                )
                (staged / "quality.json").write_bytes(quality)
                (staged / "manifest.json").write_bytes(model_bytes(manifest))
                # Publish the verified payload and latest review evidence together.
                resource_path(project, Path("exports") / build_id)
                if directory.exists():
                    raise project_error("EXPORT_INVALID", directory, "Export already exists")
                if status == "current":
                    resource_path(project, _POINTER)
                staged.rename(directory)
                if status == "current":
                    _set_pointer(project, target)
            return _result(directory, target, status == "current")


def select_export(project: Path, build_id: str) -> ExportResult:
    project = project.resolve(strict=True)
    with project_lock(project, "build"):
        directory = _export_path(project, build_id)
        target = _read_target(project, build_id)
        _verify_existing(directory, target)
        live = _capture_live_input(project)
        with project_lock(project, "write"):
            _quality(project, target)
            current = _status(_live_revision(project, live), target.build.revision_id, target.full_delivery) == "current"
            _set_pointer(project, target)
        return _result(directory, target, current)


def delivery_state(project: Path, *, revision_id: str | None = None) -> DeliveryState:
    try:
        root = project.resolve(strict=True)
        pointer_path = resource_path(root, _POINTER)
        try:
            raw = pointer_path.read_bytes()
        except FileNotFoundError:
            return DeliveryState(state="none")
        pointer = ExportPointer.model_validate_json(raw, by_alias=True, by_name=False)
        if pointer != _pointer(pointer.build_id, pointer.revision_id):
            raise ValueError("Pointer path differs from the expected export path")
        exported = verify_export(_export_path(root, pointer.build_id))
        if (exported.origin_build_id, exported.revision_id) != (pointer.build_id, pointer.revision_id):
            raise ValueError("Pointer does not match the export")
        revision = revision_id if revision_id is not None else _live_revision(root, _capture_live_input(root))
        return DeliveryState(state=_status(revision, pointer.revision_id, exported.full_delivery), pointer=pointer)
    except (OSError, ValueError, VkfError):
        return DeliveryState(state="unverifiable")
