from collections.abc import Collection, Iterable
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from ..common.files import resource_path
from ..model.audio import Phrase
from ..model.common import AssetRef, Diagnostic, VkfError, json_pointer
from ..model.film import Entity, PhraseTimeRef, Shot, SilenceSegment, SourceRef, SpeechSegment, TimeRef
from ..sources.ranges import validate_source_range
from ..sources.verify import snapshot_bytes
from .models import (
    AUTHORING, AssetsVisualDraft, AuthoringDraft, ContentDraft, ContextRecords, ExplanationDraft, ShotPlan,
    StoryboardDraft, TimedVisualDraft, VisualAsset,
)


class _Identified(Protocol):
    id: str


def _diagnostic(code: str, path: str, message: str, *ids: str) -> Diagnostic:
    return Diagnostic(code=code, path=path, message=message, ids=list(ids))


def parse_authoring(raw: bytes) -> AuthoringDraft:
    try:
        return AUTHORING.validate_json(raw, by_alias=True, by_name=False)
    except ValidationError as exc:
        raise VkfError([_diagnostic("AUTHORING_INVALID", json_pointer(*item["loc"]), item["msg"])
                        for item in exc.errors(include_url=False)]) from exc


def context_records(root: Path, draft: AuthoringDraft) -> ContextRecords:
    ref = draft.context.records_ref
    if ref is None:
        return ContextRecords()
    if ref not in draft.inputs or ref not in draft.files:
        raise ValueError("recordsRef must be registered in inputs and files")
    raw = resource_path(root, Path(ref.path)).read_bytes()
    if sha256(raw).hexdigest() != ref.sha256:
        raise ValueError("Context records differ from the declared hash")
    return ContextRecords.model_validate_json(raw, by_alias=True, by_name=False)


def _check(root: Path, draft: AuthoringDraft) -> list[Diagnostic]:
    issues: list[Diagnostic] = []

    def error(code: str, path: str, message: str, *ids: str) -> None:
        issues.append(_diagnostic(code, path, message, *ids))

    def index[T: _Identified](items: Iterable[tuple[str, T]]) -> dict[str, T]:
        indexed: dict[str, T] = {}
        for path, item in items:
            if item.id in indexed:
                error("DUPLICATE_ID", path + "/id", "Duplicate ID across draft and typed context", item.id)
            else:
                indexed[item.id] = item
        return indexed

    def located[T](items: Iterable[T], path: str) -> list[tuple[str, T]]:
        return [(f"{path}/{i}", item) for i, item in enumerate(items)]

    def refs(items: list[AssetRef], path: str) -> dict[str, AssetRef]:
        registered: dict[str, AssetRef] = {}
        for pointer, item in located(items, path):
            if item.path in registered:
                error("AUTHORING_RESOURCE_INVALID", pointer, "Duplicate file path", item.path)
                continue
            registered[item.path] = item
            try:
                raw = resource_path(root, Path(item.path)).read_bytes()
                if sha256(raw).hexdigest() != item.sha256:
                    raise ValueError("File hash differs")
            except (ValueError, OSError, VkfError):
                error("AUTHORING_RESOURCE_INVALID", pointer, "Missing, invalid, or modified file", item.path)
        return registered

    files = refs(draft.files, "/files")
    refs(draft.inputs, "/inputs")
    for pointer, ref in located(draft.inputs, "/inputs"):
        if files.get(ref.path) != ref:
            error("AUTHORING_RESOURCE_INVALID", pointer, "Input must also be listed in files with the same hash", ref.path)
    try:
        context = context_records(root, draft)
    except (ValueError, OSError, VkfError):
        error("AUTHORING_CONTEXT_INVALID", "/context/recordsRef", "Invalid or unregistered typed context")
        context = ContextRecords()

    sources = index(located(draft.sources, "/sources"))
    source_raw = {}
    for pointer, source in located(draft.sources, "/sources"):
        try:
            source_raw[source.id] = snapshot_bytes(root, source, files)
        except (OSError, VkfError):
            error("AUTHORING_SOURCE_INVALID", pointer, "Missing snapshot, source hash, or image closure", source.id)

    units = located(context.units, "/context/units") + located(draft.units if isinstance(draft, ContentDraft) else [], "/units")
    segments = located(context.segments, "/context/segments")
    authored = draft.segments if isinstance(draft, StoryboardDraft) else []
    segments.extend(located(authored, "/segments"))
    objects = located(context.objects, "/context/objects")
    objects.extend(located(draft.objects if isinstance(draft, StoryboardDraft) else [], "/objects"))
    geometries: list[tuple[str, Entity | VisualAsset]] = located(context.entities, "/context/entities")
    if isinstance(draft, (AssetsVisualDraft, TimedVisualDraft)):
        geometries.extend(located(draft.entities, "/entities"))
    actions = located(context.actions, "/context/actions") + located(
        draft.actions if isinstance(draft, TimedVisualDraft) else [], "/actions")
    unit_index = index(units)
    segment_index = index(segments)
    all_objects: list[tuple[str, _Identified]] = [*objects, *geometries]
    object_index = index(all_objects)
    action_index = index(actions)
    phrases: list[tuple[str, Phrase]] = []
    for pointer, segment in segments:
        if isinstance(segment, SpeechSegment):
            if segment.recording is not None:
                error("AUTHORING_RECORDING_INVALID", pointer + "/recording", "Draft segments do not carry a recording")
            if not segment.phrases:
                error("AUTHORING_PHRASE_INVALID", pointer + "/phrases", "Expected spoken phrases")
            phrases.extend(located(segment.phrases, pointer + "/phrases"))
    phrase_index = index(phrases)
    positions = {id: i for i, id in enumerate(phrase_index)}

    def reference(id: str, allowed: Collection[str], path: str) -> None:
        if id not in allowed:
            error("MISSING_REFERENCE", path, "Referenced record is not in the draft or typed context", id)

    def references(ids: list[str], allowed: Collection[str], path: str) -> None:
        for pointer, id in located(ids, path):
            reference(id, allowed, pointer)

    def source_refs(items: list[SourceRef], path: str) -> None:
        for pointer, ref in located(items, path):
            reference(ref.source_id, sources, pointer + "/sourceId")
            source = sources.get(ref.source_id)
            if source is not None and ref.sha256 != source.sha256:
                error("SOURCE_HASH_MISMATCH", pointer + "/sha256", "Reference must match the snapshot", ref.source_id)
            if (raw := source_raw.get(ref.source_id)) is not None:
                try:
                    validate_source_range(raw, ref.start_offset, ref.end_offset)
                except VkfError:
                    error("INVALID_RANGE", pointer, "Invalid source citation in UTF-16 coordinates", ref.source_id)

    def time(ref: TimeRef, path: str, *, action: bool = False) -> None:
        if isinstance(ref, PhraseTimeRef):
            reference(ref.phrase_id, phrase_index, path + "/phraseId")
            return
        reference(ref.segment_id, segment_index, path + "/segmentId")
        if (ref.edge == "audioEnd" and isinstance(segment_index.get(ref.segment_id), SilenceSegment)
                or action and ref.edge == "end"):
            error("INVALID_TIME_REFERENCE", path + "/edge", "Anchor edge is unavailable here", ref.segment_id)

    for path, unit in units:
        references(unit.prerequisites, unit_index, path + "/prerequisites")
        source_refs(unit.source_refs, path + "/sourceRefs")
    for path, segment in segments:
        references(segment.unit_refs, unit_index, path + "/unitRefs")
    for path, phrase in phrases:
        if not phrase.speech_text.strip():
            error("AUTHORING_PHRASE_INVALID", path + "/speechText", "Expected nonblank speech")
    for path, obj in objects:
        source_refs(obj.source_refs, path + "/sourceRefs")
    for path, entity in geometries:
        source_refs(entity.source_refs, path + "/sourceRefs")
        if entity.parent_id is not None:
            reference(entity.parent_id, object_index, path + "/parentId")
        for key in ("attachTo", "fromId", "toId"):
            if key in entity.data:
                target = entity.data[key]
                if not isinstance(target, str) or not target:
                    error("INVALID_RECORD", path + f"/data/{key}", "Expected entity ID")
                else:
                    reference(target, object_index, path + f"/data/{key}")
        for prop, value in (("assetPath", entity.asset_path), ("drawingPath", entity.drawing_path)):
            if value is not None and value not in files:
                error("AUTHORING_RESOURCE_INVALID", path + "/" + prop, "Asset missing from files", value)
        if isinstance(entity, Entity):
            time(entity.visible.start, path + "/visible/start")
            time(entity.visible.end, path + "/visible/end")

    for path, action in actions:
        reference(action.entity_id, object_index, path + "/entityId")
        time(action.start, path + "/start", action=True)
    if isinstance(draft, ExplanationDraft):
        paragraphs = located(draft.paragraphs, "/paragraphs")
        index(paragraphs)
        for path, paragraph in paragraphs:
            references(paragraph.unit_refs, unit_index, path + "/unitRefs")
    if isinstance(draft, (AssetsVisualDraft, TimedVisualDraft)):
        if draft.context.canvas is None or not draft.context.viewing_widths:
            error("AUTHORING_CONTEXT_INVALID", "/context", "Visual drafts need a canvas and viewing widths")
    if isinstance(draft, (StoryboardDraft, TimedVisualDraft)):
        shots: list[tuple[str, ShotPlan | Shot]] = located(draft.shots, "/shots")
        index(shots)
        seen: dict[str, None] = {}
        for path, shot in shots:
            references(shot.unit_refs, unit_index, path + "/unitRefs")
            references(shot.entity_ids, object_index, path + "/entityIds")
            time(shot.start, path + "/start")
            time(shot.end, path + "/end")
            if isinstance(shot, ShotPlan):
                for pointer, screen in located(shot.screen_content, path + "/screenContent"):
                    reference(screen.entity_id, shot.entity_ids, pointer + "/entityId")
                for pointer, change in located(shot.changes, path + "/changes"):
                    references(change.entity_ids, shot.entity_ids, pointer + "/entityIds")
                references(shot.phrase_refs, phrase_index, path + "/phraseRefs")
                order = [positions[id] for id in shot.phrase_refs if id in positions]
                if order != sorted(set(order)):
                    error("AUTHORING_PHRASE_ORDER", path + "/phraseRefs", "Shot phrases must be unique and in order")
                seen.update(dict.fromkeys(shot.phrase_refs))
            else:
                for pointer, observation in located(shot.observation, path + "/observation"):
                    reference(observation.after_action_id, action_index, pointer + "/afterActionId")
                    time(observation.before, pointer + "/before")
        own = [phrase.id for segment in authored if isinstance(segment, SpeechSegment) for phrase in segment.phrases]
        if not set(own) <= seen.keys():
            error("AUTHORING_PHRASE_ORDER", "/shots/phraseRefs", "Storyboard must cover all authored phrases")
        first_occurrences = [positions[id] for id in seen if id in positions]
        if first_occurrences != sorted(first_occurrences):
            error("AUTHORING_PHRASE_ORDER", "/shots/phraseRefs", "First occurrences must follow the script order")
    return issues


def checked_authoring(result_path: Path) -> tuple[bytes, AuthoringDraft]:
    raw = result_path.read_bytes()
    draft = parse_authoring(raw)
    if issues := _check(result_path.parent, draft):
        raise VkfError(issues)
    return raw, draft


def validate_authoring(result_path: Path) -> list[Diagnostic]:
    try:
        checked_authoring(result_path)
    except VkfError as exc:
        return exc.diagnostics
    except OSError:
        return [_diagnostic("AUTHORING_INVALID", str(result_path), "Cannot read draft")]
    return []
