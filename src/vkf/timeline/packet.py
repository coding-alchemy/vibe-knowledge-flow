from typing import Literal

from ..model.common import AssetRef, ContractModel, Count, Id, PositiveCount, Sha256
from ..model.film import EntityGeometry, Film, SourceRef, Subtitles
from ..themes import Theme
from .compile import resolve_visibility
from .models import CompiledTimeline, FrameAction, FrameVisibility, ResolvedShot, SubtitleCue


class SceneEntity(EntityGeometry):
    visible: FrameVisibility


class SceneShot(ResolvedShot):
    entity_ids: list[Id]
    unit_refs: list[Id]


class SourceSummary(ContractModel):
    id: Id
    sha256: Sha256


class UsedUnitSources(ContractModel):
    id: Id
    source_refs: list[SourceRef]


class SceneResource(AssetRef):
    id: Id


class ScenePacket(ContractModel):
    protocol_version: Literal[1]
    build_id: Id
    revision_id: Id
    width: PositiveCount
    height: PositiveCount
    fps: Literal[30]
    total_frames: Count
    theme: Theme
    subtitles: Subtitles
    show_sources: bool
    entities: list[SceneEntity]
    shots: list[SceneShot]
    actions: list[FrameAction]
    sources: list[SourceSummary]
    units: list[UsedUnitSources]
    cues: list[SubtitleCue]
    resources: list[SceneResource]


def build_scene_packet(
    film: Film, timeline: CompiledTimeline, theme: Theme, resources: list[AssetRef],
    build_id: str, revision_id: str,
) -> ScenePacket:
    segments = {segment.id: segment for segment in timeline.segments}
    cues = {cue.phrase_id: cue for cue in timeline.cues}
    authored_shots = {shot.id: shot for shot in film.shots}
    return ScenePacket(
        protocol_version=1, build_id=build_id, revision_id=revision_id,
        width=film.settings.width, height=film.settings.height, fps=timeline.fps,
        total_frames=timeline.total_frames, theme=theme, subtitles=film.settings.subtitles,
        show_sources=film.settings.show_sources,
        entities=[
            SceneEntity(
                **entity.model_dump(exclude={"visible", "drawing_path"}),
                visible=resolve_visibility(entity.visible, segments, cues),
            ) for entity in film.entities
        ],
        shots=[
            SceneShot(**shot.model_dump(), entity_ids=authored_shots[shot.id].entity_ids,
                      unit_refs=authored_shots[shot.id].unit_refs)
            for shot in timeline.shots
        ],
        actions=[FrameAction(**action.model_dump(exclude={"start", "rounding_error_samples"}))
                 for action in timeline.actions],
        sources=[SourceSummary(id=source.id, sha256=source.sha256) for source in film.sources],
        units=[UsedUnitSources(id=unit.id, source_refs=unit.source_refs) for unit in film.units if unit.used],
        cues=timeline.cues,
        resources=[SceneResource(id=ref.path, path=ref.path, sha256=ref.sha256) for ref in resources],
    )
