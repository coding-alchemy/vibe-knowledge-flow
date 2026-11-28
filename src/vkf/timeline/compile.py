from collections import defaultdict
from collections.abc import Iterable
from itertools import pairwise

from ..model.capabilities import require_supported_audio
from ..model.common import MAX_SAFE_INTEGER, Diagnostic, VkfError
from ..model.film import (
    Action, BgmTrack, Entity, Film, GeometryProperty, Observation, PhraseTimeRef, SegmentTimeRef, Shot, SilenceSegment, TimeRef, Visibility,
    entity_parents, shot_members,
)
from ..music.models import MusicAsset, MusicPlacement, MusicRequest
from ..themes import Theme
from .models import (
    CompiledTimeline, FrameVisibility, NarrationSpan, ResolvedAction, ResolvedSegment, ResolvedShot, SubtitleCue,
)

SAMPLES_PER_FRAME = 1600
_POSITION: set[GeometryProperty] = {"x", "y"}
_CENTER: set[GeometryProperty] = _POSITION | {"width", "height", "rotation", "scale"}


def nearest_frame(sample: int) -> int:
    return (sample + SAMPLES_PER_FRAME // 2) // SAMPLES_PER_FRAME


def visibility_frame(sample: int) -> int:
    return -(-sample // SAMPLES_PER_FRAME)


def _error(code: str, path: str, message: str, *ids: str) -> VkfError:
    return VkfError([Diagnostic(code=code, path=path, message=message, ids=list(ids))])


def _anchor_id(ref: TimeRef) -> str:
    return ref.segment_id if isinstance(ref, SegmentTimeRef) else ref.phrase_id


def _available(ref: TimeRef, segments: dict[str, ResolvedSegment], cues: dict[str, SubtitleCue]) -> bool:
    return _anchor_id(ref) in (segments if isinstance(ref, SegmentTimeRef) else cues)


def _resolve_sample(
    ref: TimeRef, segments: dict[str, ResolvedSegment], cues: dict[str, SubtitleCue],
) -> int:
    id = _anchor_id(ref)
    if not _available(ref, segments, cues):
        raise _error("INVALID_TIME_REFERENCE", "/time", "Unknown or forward time reference", id)
    if isinstance(ref, SegmentTimeRef):
        segment = segments[id]
        base = {"start": segment.start_sample, "end": segment.end_sample, "audioEnd": segment.audio_end_sample}[ref.edge]
        if ref.edge == "audioEnd" and base == segment.start_sample:
            raise _error("INVALID_TIME_REFERENCE", "/time", "Silent segment has no audio end", id)
    else:
        cue = cues[id]
        base = cue.start_sample if ref.edge == "start" else cue.end_sample
    result = base + ref.offset_frames * SAMPLES_PER_FRAME
    if not 0 <= result <= MAX_SAFE_INTEGER:
        raise _error("INVALID_TIME_REFERENCE", "/time", "Time precedes zero or exceeds safe integer samples", id)
    return result


def resolve_visibility(
    visible: Visibility, segments: dict[str, ResolvedSegment], cues: dict[str, SubtitleCue] | None = None,
) -> FrameVisibility:
    available = {} if cues is None else cues
    return FrameVisibility(
        start_frame=visibility_frame(_resolve_sample(visible.start, segments, available)),
        end_frame=visibility_frame(_resolve_sample(visible.end, segments, available)),
    )


def _duration_end(frame: int, path: str, id: str) -> int:
    sample = frame * SAMPLES_PER_FRAME
    if sample > MAX_SAFE_INTEGER:
        raise _error("INVALID_DURATION", path, "Duration exceeds safe integer samples", id)
    return sample


def _observation_properties(entity: Entity, entities: dict[str, Entity]) -> dict[str, set[GeometryProperty]]:
    pending: list[tuple[str, set[GeometryProperty]]]
    if entity.type == "connector":
        pending = [(entity.id, {"opacity"})]
        for key in ("fromId", "toId"):
            target = entity.data.get(key)
            if isinstance(target, str):
                pending.append((target, _CENTER))
    else:
        pending = [(entity.id, _CENTER | {"opacity"})]

    visited: dict[str, set[GeometryProperty]] = defaultdict(set)
    authored: dict[str, set[GeometryProperty]] = defaultdict(set)
    while pending:
        id, properties = pending.pop()
        needed = properties - visited[id]
        if not needed or (item := entities.get(id)) is None:
            continue
        visited[id].update(needed)
        position = needed & _POSITION
        attach_to = item.data.get("attachTo")
        if isinstance(attach_to, str):
            authored[id].update(needed - position)
            pending.append((attach_to, position))
        else:
            authored[id].update(needed)
            if item.parent_id is not None:
                # A parent transforms x/y, rotation, scale and opacity. Its
                # own width and height never scale a child.
                inherited = needed - {"width", "height"}
                if position:
                    inherited.update(("rotation", "scale"))
                pending.append((item.parent_id, inherited))
    return authored


def _extend_observation_tail(
    segment: ResolvedSegment,
    next_segment_id: str | None,
    shot: Shot,
    next_shot: Shot | None,
    entity: Entity | None,
    action: ResolvedAction,
    observation: Observation,
    segments: dict[str, ResolvedSegment],
    relevant_actions: Iterable[ResolvedAction],
    cues: dict[str, SubtitleCue],
) -> None:
    def tail_offset(ref: TimeRef) -> int | None:
        if isinstance(ref, SegmentTimeRef) and (
            (ref.segment_id == segment.id and ref.edge == "end")
            or (ref.segment_id == next_segment_id and ref.edge == "start")
        ):
            return ref.offset_frames
        return None

    offsets = [observation.before.offset_frames]
    fixed_ends: list[int] = []

    def boundary(ref: TimeRef, shift: int = 0) -> None:
        if (offset := tail_offset(ref)) is not None:
            offsets.append(offset - shift)
        elif _available(ref, segments, cues):
            fixed_ends.append(visibility_frame(_resolve_sample(ref, segments, cues)) - shift)

    # A final shot already extends to the film end if its fixed cut is short.
    if next_shot is not None or tail_offset(shot.end) is not None:
        boundary(shot.end)
    if next_shot is not None:
        boundary(next_shot.start, next_shot.transition_frames)
    if entity is not None:
        boundary(entity.visible.end)

    stable_start = action.end_frame
    fixed_end = min(fixed_ends, default=None)
    for other in relevant_actions:
        if fixed_end is None or other.start_frame < fixed_end:
            stable_start = max(stable_start, other.end_frame)
    starts = [shot.start]
    if entity is not None:
        starts.append(entity.visible.start)
    for ref in starts:
        if _available(ref, segments, cues) and tail_offset(ref) is None:
            stable_start = max(stable_start, visibility_frame(_resolve_sample(ref, segments, cues)))
    needed = stable_start + observation.frames - min(offsets)
    segment.end_sample = max(segment.end_sample, _duration_end(needed, "/shots/observation", action.id))


def compile_timeline(film: Film, theme: Theme) -> CompiledTimeline:
    require_supported_audio(film)
    cues: dict[str, SubtitleCue] = {}
    sounds: list[NarrationSpan] = []
    segments: dict[str, ResolvedSegment] = {}
    actions: dict[str, ResolvedAction] = {}
    entities = {entity.id: entity for entity in film.entities}
    properties: dict[str, dict[str, set[GeometryProperty]]] = {}

    def affecting(entity: Entity | None) -> Iterable[ResolvedAction]:
        if entity is None:
            return ()
        if entity.id not in properties:
            properties[entity.id] = _observation_properties(entity, entities)
        needed = properties[entity.id]
        return (action for action in actions.values() if action.property in needed.get(action.entity_id, ()))

    phrase_segments = {
        phrase.id: segment.id for segment in film.segments if not isinstance(segment, SilenceSegment)
        for phrase in segment.phrases
    }
    by_segment: dict[str, list[Action]] = defaultdict(list)
    for authored in film.actions:
        ref = authored.start
        id = phrase_segments.get(ref.phrase_id) if isinstance(ref, PhraseTimeRef) else ref.segment_id
        if id is None:
            raise _error("INVALID_TIME_REFERENCE", "/actions/start", "Unknown action time", authored.id)
        by_segment[id].append(authored)

    shots_with_next = list(zip(film.shots, [*film.shots[1:], None]))
    end_sample = 0
    for index, segment in enumerate(film.segments):
        if isinstance(segment, SilenceSegment):
            audio_end = end_sample
            hold = segment.duration_frames
        else:
            binding = segment.recording
            assert binding is not None and binding.anchors is not None
            audio_end = end_sample + binding.audio.total_samples
            hold = segment.trailing_hold_frames
            sounds.append(NarrationSpan(
                segment_id=segment.id, audio=binding.audio, start_sample=end_sample,
                source_start_sample=0, source_end_sample=binding.audio.total_samples,
            ))
            for phrase, anchor in zip(segment.phrases, binding.anchors.items, strict=True):
                cues[phrase.id] = SubtitleCue(
                    phrase_id=phrase.id, display_text=phrase.display_text,
                    start_sample=end_sample + anchor.start_sample, end_sample=end_sample + anchor.end_sample,
                )
        resolved = ResolvedSegment(
            id=segment.id, start_sample=end_sample, audio_end_sample=audio_end,
            end_sample=_duration_end(visibility_frame(audio_end) + hold, "/segments", segment.id),
        )
        segments[segment.id] = resolved
        for authored in by_segment.pop(segment.id, []):
            ref = authored.start
            if isinstance(ref, SegmentTimeRef) and ref.edge == "end":
                raise _error("INVALID_TIME_REFERENCE", "/actions/start",
                             "Action cannot depend on its own computed segment end", authored.id, segment.id)
            sample = _resolve_sample(ref, segments, cues)
            start = nearest_frame(sample)
            duration = authored.duration_frames
            if duration is None:
                duration = getattr(theme.motion_defaults, authored.property)
            end = start + duration
            end_sample = _duration_end(end, "/actions/durationFrames", authored.id)
            actions[authored.id] = ResolvedAction(
                id=authored.id, entity_id=authored.entity_id, property=authored.property,
                start=ref, duration_frames=duration, start_frame=start, end_frame=end,
                from_=authored.from_, to=authored.to, easing=authored.easing,
                rounding_error_samples=start * SAMPLES_PER_FRAME - sample,
            )
            resolved.end_sample = max(resolved.end_sample, end_sample)
        next_segment = film.segments[index + 1].id if index + 1 < len(film.segments) else None
        for source, next_shot in shots_with_next:
            for obs in source.observation:
                before = obs.before
                if not isinstance(before, SegmentTimeRef) or before.segment_id != segment.id:
                    continue
                action = actions.get(obs.after_action_id)
                if action is None:
                    raise _error("INVALID_TIME_REFERENCE", "/shots/observation",
                                 "Observation depends on unknown or future action", obs.after_action_id)
                _duration_end(obs.frames, "/shots/observation", action.id)
                if before.edge == "end":
                    entity = entities.get(action.entity_id)
                    _extend_observation_tail(resolved, next_segment, source, next_shot, entity, action,
                                             obs, segments, affecting(entity), cues)
        end_sample = resolved.end_sample

    if by_segment:
        unknown = next(iter(by_segment.values()))[0]
        raise _error("INVALID_TIME_REFERENCE", "/actions/start", "Unknown action time", unknown.id)

    prior_actions: dict[tuple[str, GeometryProperty], list[ResolvedAction]] = defaultdict(list)
    for action in actions.values():
        key = action.entity_id, action.property
        for prior in prior_actions[key]:
            if prior.start_frame < action.end_frame and action.start_frame < prior.end_frame:
                raise _error("ACTION_OVERLAP", "/actions", "Same property actions overlap", prior.id, action.id)
        prior_actions[key].append(action)

    shots = _resolve_shots(film.shots, segments, visibility_frame(end_sample), cues)
    visibility = {entity.id: resolve_visibility(entity.visible, segments, cues) for entity in film.entities}
    parents = entity_parents(film.entities)
    issues = []
    for index, (source, shot) in enumerate(zip(film.shots, shots, strict=True)):
        members = shot_members(source.entity_ids, parents) if source.observation else set()
        for obs in source.observation:
            before_frame = visibility_frame(_resolve_sample(obs.before, segments, cues))
            action = actions.get(obs.after_action_id)
            if action is None:
                raise _error("INVALID_TIME_REFERENCE", "/shots/observation",
                             "Observation depends on unknown or future action", obs.after_action_id)
            entity = entities.get(action.entity_id)
            if entity is None or entity.id not in members:
                issues.append(Diagnostic(
                    code="OBSERVATION_VISIBILITY", path="/shots/observation",
                    message="Observed entity is absent from shot", ids=[shot.id, action.entity_id],
                ))
                continue
            visible = visibility[entity.id]
            stable_start = max(action.end_frame, shot.start_frame, visible.start_frame)
            stable_end = min(before_frame, shot.end_frame, visible.end_frame)
            if index + 1 < len(shots):
                stable_end = min(stable_end, shots[index + 1].transition_start_frame)
            for other in affecting(entity):
                if other.start_frame < stable_end and other.end_frame > stable_start:
                    stable_start = other.end_frame
            deficit = stable_start + obs.frames - stable_end
            if deficit > 0:
                issues.append(Diagnostic(
                    code="OBSERVATION_CONFLICT", path="/shots/observation",
                    message="Insufficient stable visible observation frames",
                    ids=[_anchor_id(action.start), _anchor_id(obs.before), action.id], deficit_frames=deficit,
                ))
        for id in source.entity_ids:
            if id not in visibility:
                issues.append(Diagnostic(code="ENTITY_MISSING", path="/shots/entityIds",
                                         message="Missing entity", ids=[id]))
                continue
            visible = visibility[id]
            if shot.transition_start_frame < visible.start_frame <= shot.start_frame < visible.end_frame:
                issues.append(Diagnostic(
                    code="SHOT_VISIBILITY", path="/shots/entityIds",
                    message="Entity visible at entry is missing during incoming transition", ids=[shot.id, id],
                ))
    if issues:
        raise VkfError(issues)
    music = []
    for index, track in enumerate(film.tracks):
        if not isinstance(track, BgmTrack):
            continue
        try:
            source_end = {} if track.source_end_sample is None else {"source_end_sample": track.source_end_sample}
            music.append(MusicPlacement(
                id=track.id, music=MusicAsset(audio=track.asset, provenance=track.license_ref),
                start_sample=_resolve_sample(track.start, segments, cues),
                end_sample=_resolve_sample(track.end, segments, cues),
                gain_db=track.gain_db, source_start_sample=track.source_start_sample, **source_end,
                loop=track.loop, loop_crossfade_samples=track.loop_crossfade_frames * SAMPLES_PER_FRAME,
                fade_in_samples=track.fade_in_frames * SAMPLES_PER_FRAME,
                fade_out_samples=track.fade_out_frames * SAMPLES_PER_FRAME, ducking_db=track.ducking_db,
            ))
        except ValueError as exc:
            raise _error("MUSIC_PLACEMENT_INVALID", f"/tracks/{index}", str(exc), track.id) from exc
    if music:
        try:
            MusicRequest(schema_version=1, total_samples=end_sample, placements=music)
        except ValueError as exc:
            raise _error("MUSIC_PLACEMENT_INVALID", "/tracks", str(exc), *(item.id for item in music)) from exc
    return CompiledTimeline(fps=30, sample_rate=48000, total_frames=visibility_frame(end_sample),
                            total_samples=end_sample, segments=list(segments.values()),
                            shots=shots, actions=list(actions.values()), cues=list(cues.values()), sounds=sounds,
                            music=music)


def _resolve_shots(
    authored: list[Shot], segments: dict[str, ResolvedSegment], total_frames: int, cues: dict[str, SubtitleCue],
) -> list[ResolvedShot]:
    shots = []
    for source in authored:
        start = visibility_frame(_resolve_sample(source.start, segments, cues))
        end = visibility_frame(_resolve_sample(source.end, segments, cues))
        if start >= end:
            raise _error("SHOT_RANGE", "/shots", "Invalid shot range or transition", source.id)
        shots.append(ResolvedShot(id=source.id, start_frame=start, end_frame=end, camera=source.camera,
                                  transition_start_frame=max(0, start - source.transition_frames)))
    if total_frames and (not shots or shots[0].start_frame != 0):
        ids = [shots[0].id] if shots else []
        raise _error("SHOT_RANGE", "/shots", "The first shot must cover frame zero", *ids)
    for previous, current in pairwise(shots):
        if previous.end_frame != current.start_frame:
            raise _error("SHOT_RANGE", "/shots", "Shots must be ordered and contiguous", previous.id, current.id)
        if current.transition_start_frame < previous.start_frame:
            raise _error("TRANSITION_RANGE", "/shots/transitionFrames",
                         "Entry transition must fit within the immediately preceding shot", previous.id, current.id)
    if shots:
        shots[-1].end_frame = max(shots[-1].end_frame, total_frames)
    return shots
