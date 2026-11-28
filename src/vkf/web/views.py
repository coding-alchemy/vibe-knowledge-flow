from pathlib import Path
from typing import Literal

from ..build.completed import build_audio_ref, completed_build, is_completed, verify_frame_index
from ..build.models import BuildManifest, RuntimeManifest
from ..build.run import build_status
from ..build.runtime import RUNTIME_ROOT
from ..delivery.publish import DeliveryState, delivery_state
from ..delivery.review import ReviewRecord, ReviewStatus, intentional_overlap_pairs, narration_review_context, overlap_key, read_reviews, review_status
from ..model.audio import AudioAsset
from ..model.capabilities import AudioKind, Capabilities, audio_kind, capabilities, require_supported_audio
from ..model.common import AssetRef, ContractModel, Diagnostic, FrameRange, Sha256, VkfError
from ..model.film import Film
from ..model.worker import LayoutReport
from ..project import project_error, resource_path
from ..project.edit import read_draft
from ..project.resources import collect_resources, verify_live_resources
from ..project.snapshot import input_revision, load_snapshot, read_frozen_ref
from ..themes import THEMES, Theme, parse_theme
from ..timeline.packet import ScenePacket



class Failure(ContractModel):
    ok: Literal[False] = False
    errors: list[Diagnostic]


class Success[T](ContractModel):
    ok: Literal[True] = True
    value: T


class DraftView(ContractModel):
    draft_hash: Sha256
    film: Film


class InputView(ContractModel):
    draft_hash: Sha256
    revision_id: Sha256


class BuildSummary(ContractModel):
    build_id: str
    revision_id: Sha256
    range: FrameRange
    started_at: str
    draft: bool


class PreviewState(ContractModel):
    draft: Success[DraftView] | Failure
    input: Success[InputView] | Failure
    builds: list[BuildSummary]
    current_export: DeliveryState
    capabilities: Capabilities
    token: str


class BuildView(BuildSummary):
    audio_mode: AudioKind
    audio: AudioAsset
    manifest: BuildManifest
    film: Film
    packet: ScenePacket
    layout: LayoutReport
    resources: list[AssetRef]
    themes: dict[str, Theme]
    draft_hash: Sha256
    input: Success[InputView] | Failure
    reviews: list[ReviewRecord]
    review_status: ReviewStatus
    overlap_keys: list[str]
    current_export: DeliveryState


def draft_view(project: Path) -> Success[DraftView] | Failure:
    try:
        resource_path(project, Path("film.json"))
        draft = read_draft(project)
        return Success[DraftView](value=DraftView(draft_hash=draft.sha256, film=draft.film))
    except VkfError as exc:
        return Failure(errors=exc.diagnostics)
    except OSError:
        return Failure(errors=[Diagnostic(code="PROJECT_IO", path="film.json", message="Cannot read draft", ids=[])])


def current_input(project: Path, draft: Success[DraftView] | Failure) -> Success[InputView] | Failure:
    if isinstance(draft, Failure):
        return draft
    film, draft_hash = draft.value.film, draft.value.draft_hash
    try:
        require_supported_audio(film)
        graph = collect_resources(project, film, RUNTIME_ROOT)
        verify_live_resources(project, film, graph)
        resource_path(project, Path("film.json"))
        if read_draft(project).sha256 != draft_hash:
            raise project_error("DRAFT_CONFLICT", "film.json", "Draft changed during input verification")
        return Success[InputView](value=InputView(draft_hash=draft_hash, revision_id=input_revision(draft_hash, graph.refs)))
    except VkfError as exc:
        return Failure(errors=exc.diagnostics)
    except (OSError, ValueError) as exc:
        return Failure(errors=[Diagnostic(code="INPUT_CHANGED", path="film.json", message=str(exc), ids=[])])


def _summary(manifest: BuildManifest, frame_range: FrameRange) -> BuildSummary:
    return BuildSummary(build_id=manifest.build_id, revision_id=manifest.revision_id, range=frame_range,
                        started_at=manifest.started_at, draft=manifest.draft)


def preview_state(project: Path, token: str) -> PreviewState:
    draft = draft_view(project)
    builds = []
    for build in build_status(project, skip_invalid=True):
        if build.range is None or not is_completed(build):
            continue
        try:
            verify_frame_index(project / "builds" / build.build_id, build)
        except VkfError:
            continue
        builds.append(_summary(build, build.range))
    current = current_input(project, draft)
    delivery = delivery_state(project, revision_id=current.value.revision_id if isinstance(current, Success) else None)
    return PreviewState(draft=draft, input=current, builds=builds, current_export=delivery,
                        capabilities=capabilities(), token=token)


def _frozen_runtime(directory: Path, build: BuildManifest) -> RuntimeManifest:
    return RuntimeManifest.model_validate_json(read_frozen_ref(directory, "runtime.json", build.runtime_ref),
                                               by_alias=True, by_name=False)


def frozen_runtime_file(directory: Path, build: BuildManifest, path: str) -> bytes:
    runtime = _frozen_runtime(directory, build)
    ref = next((item for item in runtime.files if item.path == path), None)
    if ref is None:
        raise project_error("BUILD_ARTIFACT_INVALID", path, "Frozen runtime file is unavailable")
    return read_frozen_ref(resource_path(directory, Path("runtime")), path, ref)


def frozen_theme(directory: Path, build: BuildManifest, theme_id: str) -> Theme:
    path = f"assets/themes/{theme_id}.json"
    return parse_theme(frozen_runtime_file(directory, build, path), theme_id, Path(path))


def build_view(project: Path, build_id: str) -> BuildView:
    directory, manifest = completed_build(project, build_id)
    snapshot = load_snapshot(directory, manifest)
    assert manifest.compiled is not None and manifest.range is not None
    try:
        packet = ScenePacket.model_validate_json(read_frozen_ref(directory, "scene.json", manifest.compiled["scene"]),
                                                by_alias=True, by_name=False)
        layout = LayoutReport.model_validate_json(read_frozen_ref(directory, "layout.json", manifest.compiled["layout"]),
                                                  by_alias=True, by_name=False)
        if ((packet.build_id, packet.revision_id) != (build_id, manifest.revision_id)
                or manifest.range.end_frame > packet.total_frames):
            raise ValueError("Scene packet does not describe the completed build")
    except (KeyError, OSError, ValueError) as exc:
        raise project_error("BUILD_ARTIFACT_INVALID", "/buildId", str(exc)) from exc
    runtime_paths = {ref.path for ref in _frozen_runtime(directory, manifest).files}
    themes: dict[str, Theme] = {theme: frozen_theme(directory, manifest, theme) for theme in THEMES
              if f"assets/themes/{theme}.json" in runtime_paths}
    if snapshot.film.settings.theme_id not in themes:
        raise project_error("BUILD_ARTIFACT_INVALID", "/themeId", "Frozen scene theme is unavailable")
    reviews = read_reviews(project, build_id)
    current = current_input(project, draft_view(project))
    delivery = delivery_state(project, revision_id=current.value.revision_id if isinstance(current, Success) else None)
    return BuildView(**_summary(manifest, manifest.range).model_dump(),
                     audio_mode=audio_kind(snapshot.film),
                     audio=build_audio_ref(directory, manifest), manifest=manifest, film=snapshot.film, packet=packet, layout=layout,
                     resources=snapshot.resources, draft_hash=snapshot.draft_hash,
                     input=current, reviews=reviews, current_export=delivery,
                     review_status=review_status(reviews, manifest, manifest.range,
                                                 narration=narration_review_context(directory, manifest)),
                     overlap_keys=[overlap_key(pair) for pair in intentional_overlap_pairs(snapshot.film)],
                     themes=themes)
