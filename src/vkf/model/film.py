import json
from collections.abc import Collection, Iterable, Sequence
from math import isfinite
from typing import Annotated, Literal, Protocol

from pydantic import Field, ValidationError, model_validator

from .audio import AudioAsset, NarrationBinding, Phrase
from .common import (
    AssetRef, ContractModel, Count, Diagnostic, Finite, Id, JsonData, NonNegative, Omittable,
    Positive, PositiveCount, ResourcePath, SafeInt, Sha256, VkfError, json_pointer,
)


class Subtitles(ContractModel):
    burn_in: bool


ThemeId = Literal["warm-paper", "clear-diagram", "midnight"]


class Settings(ContractModel):
    width: PositiveCount
    height: PositiveCount
    fps: Literal[30]
    language: Literal["zh-CN"]
    theme_id: ThemeId
    background: Omittable[str] = None
    subtitles: Subtitles
    show_sources: bool


class Source(ContractModel):
    id: Id
    original_path: Id
    snapshot_path: ResourcePath
    sha256: Sha256
    image_paths: list[ResourcePath]


class SourceRef(ContractModel):
    source_id: Id
    sha256: Sha256
    heading: list[str]
    start_offset: Count
    end_offset: Count


class Unit(ContractModel):
    id: Id
    question: str
    prerequisites: list[Id]
    claim: str
    claim_type: Literal["source-fact", "author-interpretation", "advice", "new-example"]
    source_refs: list[SourceRef]
    example: str
    conditions: list[str]
    visual_evidence: list[str]
    used: bool


class SpeechSegment(ContractModel):
    kind: Literal["speech"]
    id: Id
    unit_refs: list[Id]
    phrases: list[Phrase]
    trailing_hold_frames: Count
    recording: Omittable[NarrationBinding] = None


class SilenceSegment(ContractModel):
    kind: Literal["silence"]
    id: Id
    unit_refs: list[Id]
    duration_frames: Count


type Segment = Annotated[SpeechSegment | SilenceSegment, Field(discriminator="kind")]


class PhraseTimeRef(ContractModel):
    kind: Literal["phrase"]
    phrase_id: Id
    edge: Literal["start", "end"]
    offset_frames: SafeInt


class SegmentTimeRef(ContractModel):
    kind: Literal["segment"]
    segment_id: Id
    edge: Literal["start", "audioEnd", "end"]
    offset_frames: SafeInt


type TimeRef = Annotated[PhraseTimeRef | SegmentTimeRef, Field(discriminator="kind")]


class Geometry(ContractModel):
    x: Finite
    y: Finite
    width: NonNegative
    height: NonNegative
    scale: Positive
    rotation: Finite
    opacity: Annotated[Finite, Field(ge=0, le=1)]


class Visibility(ContractModel):
    start: TimeRef
    end: TimeRef


class LabelOffset(ContractModel):
    x: Finite
    y: Finite


class EntityGeometry(ContractModel):
    id: Id
    type: Literal["text", "rect", "path", "image", "group", "connector"]
    semantic_role: str
    parent_id: Omittable[Id] = None
    space: Literal["world", "screen"]
    layer: SafeInt
    geometry: Geometry
    data: dict[str, JsonData]
    asset_path: Omittable[ResourcePath] = None
    source_refs: list[SourceRef]


def entity_parents(entities: Iterable[EntityGeometry]) -> dict[str, set[str]]:
    return {
        entity.id: {parent for parent in (entity.parent_id, entity.data.get("attachTo")) if isinstance(parent, str)}
        for entity in entities
    }


def shot_members(entity_ids: Iterable[str], parents: dict[str, set[str]]) -> set[str]:
    """Include children and attached entities recursively, as the renderer does."""
    included = set(entity_ids)
    while True:
        children = {child for child, dependencies in parents.items() if dependencies & included}
        if children <= included:
            return included
        included.update(children)


class Entity(EntityGeometry):
    drawing_path: Omittable[ResourcePath] = None
    visible: Visibility


type GeometryProperty = Literal["x", "y", "width", "height", "scale", "rotation", "opacity"]


class Action(ContractModel):
    id: Id
    entity_id: Id
    property: GeometryProperty
    start: TimeRef
    duration_frames: Omittable[Count] = None
    from_: Annotated[Finite, Field(alias="from")]
    to: Finite
    easing: Literal["linear", "ease-in-out"]
    sfx_asset_path: Omittable[ResourcePath] = None


class Camera(ContractModel):
    x: Finite
    y: Finite
    zoom: Positive


class Observation(ContractModel):
    after_action_id: Id
    before: TimeRef
    frames: Count


class Shot(ContractModel):
    id: Id
    unit_refs: list[Id]
    purpose: str
    start: TimeRef
    end: TimeRef
    entity_ids: list[Id]
    camera: Camera
    transition_frames: Count
    enter_intent: str
    exit_intent: str
    observation: list[Observation]


class SfxTrack(ContractModel):
    id: Id
    kind: Literal["sfx"]
    asset: AssetRef
    start: TimeRef
    end: TimeRef
    gain_db: Finite


class BgmTrack(ContractModel):
    id: Id
    kind: Literal["bgm"]
    asset: AudioAsset
    license_ref: AssetRef
    start: TimeRef
    end: TimeRef
    gain_db: Finite
    source_start_sample: Count = 0
    source_end_sample: Omittable[Count] = None
    loop: bool = False
    loop_crossfade_frames: Count = 0
    fade_in_frames: Count = 0
    fade_out_frames: Count = 0
    ducking_db: Finite = Field(default=0, le=0)

    @model_validator(mode="after")
    def check_format(self) -> "BgmTrack":
        if (self.asset.sample_rate, self.asset.channels) != (48000, 2):
            raise ValueError("BGM must reference stereo 48 kHz PCM")
        return self


AudioTrack = Annotated[BgmTrack | SfxTrack, Field(discriminator="kind")]


class Film(ContractModel):
    schema_version: Literal[2]
    project_id: Id
    settings: Settings
    sources: list[Source]
    units: list[Unit]
    segments: list[Segment]
    entities: list[Entity]
    shots: list[Shot]
    actions: list[Action]
    tracks: list[AudioTrack]


class _Identified(Protocol):
    @property
    def id(self) -> str: ...


def _reference_diagnostics(film: Film) -> list[Diagnostic]:
    errors: list[Diagnostic] = []

    def error(code: str, path: str, message: str, *ids: str) -> None:
        errors.append(Diagnostic(code=code, path=path, message=message, ids=list(ids)))

    def index[T: _Identified](records: Sequence[T], path: str) -> dict[str, T]:
        indexed: dict[str, T] = {}
        for i, record in enumerate(records):
            if record.id in indexed:
                error("DUPLICATE_ID", f"{path}/{i}/id", "ID must be unique in its collection", record.id)
            else:
                indexed[record.id] = record
        return indexed

    sources = index(film.sources, "/sources")
    units = index(film.units, "/units")
    segments = index(film.segments, "/segments")
    entities = index(film.entities, "/entities")
    index(film.shots, "/shots")
    actions = index(film.actions, "/actions")
    index(film.tracks, "/tracks")
    phrases: set[str] = set()
    for i, segment in enumerate(film.segments):
        if isinstance(segment, SpeechSegment):
            for j, phrase in enumerate(segment.phrases):
                if phrase.id in phrases:
                    error("DUPLICATE_ID", f"/segments/{i}/phrases/{j}/id",
                          "Phrase ID must be unique across speech segments", phrase.id)
                phrases.add(phrase.id)

    def reference(value: str, records: Collection[str], path: str) -> None:
        if value not in records:
            error("MISSING_REFERENCE", path, "Referenced record does not exist", value)

    def references(values: list[str], records: Collection[str], path: str) -> None:
        for i, value in enumerate(values):
            reference(value, records, f"{path}/{i}")

    def source_refs(refs: list[SourceRef], path: str) -> None:
        for i, ref in enumerate(refs):
            prefix = f"{path}/{i}"
            reference(ref.source_id, sources, f"{prefix}/sourceId")
            source = sources.get(ref.source_id)
            if source is not None and source.sha256 != ref.sha256:
                error("SOURCE_HASH_MISMATCH", f"{prefix}/sha256",
                      "Source reference must match snapshot hash", ref.source_id)
            if ref.end_offset <= ref.start_offset:
                error("INVALID_RANGE", f"{prefix}/endOffset",
                      "Source citation must be nonempty and increasing", ref.source_id)

    def time(ref: TimeRef, path: str, *, action_start: bool = False) -> None:
        if isinstance(ref, PhraseTimeRef):
            reference(ref.phrase_id, phrases, f"{path}/phraseId")
            return
        reference(ref.segment_id, segments, f"{path}/segmentId")
        if ref.edge == "audioEnd" and isinstance(segments.get(ref.segment_id), SilenceSegment):
            error("INVALID_TIME_REFERENCE", f"{path}/edge", "Silence has no audioEnd", ref.segment_id)
        if action_start and ref.edge == "end":
            error("INVALID_TIME_REFERENCE", f"{path}/edge",
                  "Action start cannot reference segment end", ref.segment_id)

    for i, unit in enumerate(film.units):
        references(unit.prerequisites, units, f"/units/{i}/prerequisites")
        source_refs(unit.source_refs, f"/units/{i}/sourceRefs")
    for i, segment in enumerate(film.segments):
        path = f"/segments/{i}"
        references(segment.unit_refs, units, f"{path}/unitRefs")
        if isinstance(segment, SpeechSegment) and (recording := segment.recording) is not None:
            if recording.segment_id != segment.id:
                error("MISSING_REFERENCE", f"{path}/recording/segmentId",
                      "Recording must reference its own segment", segment.id, recording.segment_id)
            if recording.phrase_ids != [phrase.id for phrase in segment.phrases]:
                error("MISSING_REFERENCE", f"{path}/recording/phraseIds",
                      "Recording must identify this segment's phrases in order", segment.id)

    parent_links: dict[str, tuple[str, str]] = {}
    placement_links: dict[str, tuple[str, str]] = {}
    for i, entity in enumerate(film.entities):
        path = f"/entities/{i}"
        if entity.parent_id is not None:
            parent_path = f"{path}/parentId"
            reference(entity.parent_id, entities, parent_path)
            parent_links[entity.id] = (entity.parent_id, parent_path)
            placement_links[entity.id] = (entity.parent_id, parent_path)
        for key in ("attachTo", "fromId", "toId"):
            if key not in entity.data:
                continue
            target = entity.data[key]
            key_path = f"{path}/data/{key}"
            if not isinstance(target, str) or not target:
                error("INVALID_RECORD", key_path, "Expected entity ID", entity.id)
                continue
            reference(target, entities, key_path)
            if key == "attachTo":
                placement_links[entity.id] = (target, key_path)
        if "labelOffset" in entity.data:
            try:
                LabelOffset.model_validate(entity.data["labelOffset"])
            except ValidationError as exc:
                for issue in exc.errors(include_url=False):
                    error("INVALID_RECORD", f"{path}/data/labelOffset" + json_pointer(*issue["loc"]),
                          issue["msg"], entity.id)
        source_refs(entity.source_refs, f"{path}/sourceRefs")
        time(entity.visible.start, f"{path}/visible/start")
        time(entity.visible.end, f"{path}/visible/end")

    def cycles(links: dict[str, tuple[str, str]]) -> list[tuple[str, list[str]]]:
        completed: set[str] = set()
        found: list[tuple[str, list[str]]] = []
        for entity_id in links:
            chain: dict[str, str] = {}
            current = entity_id
            while current in links and current not in completed and current not in chain:
                target, path = links[current]
                chain[current] = path
                current = target
            if current in chain:
                ids = list(chain)
                cycle = ids[ids.index(current):]
                found.append((chain[current], cycle))
            completed.update(chain)
        return found

    for path, cycle in cycles(parent_links):
        error("PARENT_CYCLE", path, "Entity parent chain contains a cycle", *cycle)
    for _, cycle in cycles(placement_links):
        attachment = next((placement_links[id][1] for id in cycle
                           if placement_links[id][1].endswith("/attachTo")), None)
        if attachment is not None:
            error("SCENE_CYCLE", attachment, "Entity placement contains a cycle", *cycle)

    for i, shot in enumerate(film.shots):
        path = f"/shots/{i}"
        references(shot.unit_refs, units, f"{path}/unitRefs")
        references(shot.entity_ids, entities, f"{path}/entityIds")
        time(shot.start, f"{path}/start")
        time(shot.end, f"{path}/end")
        for j, observation in enumerate(shot.observation):
            prefix = f"{path}/observation/{j}"
            reference(observation.after_action_id, actions, f"{prefix}/afterActionId")
            time(observation.before, f"{prefix}/before")
    for i, action in enumerate(film.actions):
        reference(action.entity_id, entities, f"/actions/{i}/entityId")
        time(action.start, f"/actions/{i}/start", action_start=True)
    for i, track in enumerate(film.tracks):
        time(track.start, f"/tracks/{i}/start")
        time(track.end, f"/tracks/{i}/end")
    return errors


def _unique_object(pairs: list[tuple[str, JsonData]]) -> dict[str, JsonData]:
    result: dict[str, JsonData] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON property {key!r}")
        result[key] = value
    return result


def _require_unicode(value: str, path: tuple[str | int, ...]) -> None:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise VkfError([Diagnostic(
            code="INVALID_RECORD", path=json_pointer(*path),
            message="Text contains a lone Unicode surrogate", ids=[],
        )]) from exc


def _validate_wire_value(value: JsonData, path: tuple[str | int, ...] = ()) -> None:
    if isinstance(value, (int, float)):
        try:
            finite = isfinite(value)
        except OverflowError:
            finite = False  # A JSON integer can overflow the renderer's number type.
        if not finite:
            raise VkfError([Diagnostic(code="INVALID_RECORD", path=json_pointer(*path),
                                       message="Number must be finite", ids=[])])
    elif isinstance(value, str):
        _require_unicode(value, path)
    elif isinstance(value, dict):
        for key, item in value.items():
            _require_unicode(key, path)
            _validate_wire_value(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _validate_wire_value(item, (*path, index))


def _wire_path(loc: Sequence[str | int], value: JsonData) -> str:
    parts: list[str | int] = []
    for part in loc:
        if isinstance(value, dict):
            if part not in value and part == value.get("kind"):
                continue  # Pydantic includes the selected union tag in its diagnostic location.
            value = value.get(str(part))
        elif isinstance(value, list) and isinstance(part, int):
            value = value[part]
        else:
            value = None
        parts.append(part)
    return json_pointer(*parts)


def parse_film(data: bytes) -> Film:
    try:
        raw: JsonData = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
        _validate_wire_value(raw)
    except (ValueError, RecursionError) as exc:
        raise VkfError([Diagnostic(code="INVALID_RECORD", path="", message=str(exc), ids=[])]) from exc

    try:
        film = Film.model_validate(raw, by_alias=True, by_name=False)
    except ValidationError as exc:
        diagnostics = []
        for issue in exc.errors(include_url=False):
            path = _wire_path(issue["loc"], raw)
            code = "SCHEMA_VERSION" if path == "/schemaVersion" else "INVALID_RECORD"
            diagnostics.append(Diagnostic(code=code, path=path, message=issue["msg"], ids=[]))
        raise VkfError(diagnostics) from exc

    errors = _reference_diagnostics(film)
    if errors:
        raise VkfError(errors)
    return film
