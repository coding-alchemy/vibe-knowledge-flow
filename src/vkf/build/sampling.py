from ..model.common import FrameRange
from ..timeline.compile import visibility_frame
from ..timeline.packet import ScenePacket


def _boundary_frames(first: int, end: int) -> tuple[int, ...]:
    return (first - 1, first, end - 1, end) if first < end else ()


def sample_layout_frames(packet: ScenePacket, frame_range: FrameRange) -> list[int]:
    candidates = {frame_range.start_frame, frame_range.end_frame - 1}
    for shot in packet.shots:
        candidates.update((
            shot.start_frame, shot.transition_start_frame,
            (shot.transition_start_frame + shot.start_frame) // 2, shot.end_frame - 1,
        ))
    for action in packet.actions:
        candidates.update((action.start_frame, (action.start_frame + action.end_frame) // 2, action.end_frame))
    for entity in packet.entities:
        candidates.update(_boundary_frames(entity.visible.start_frame, entity.visible.end_frame))
    if packet.subtitles.burn_in:
        for cue in packet.cues:
            candidates.update(_boundary_frames(visibility_frame(cue.start_sample), visibility_frame(cue.end_sample)))
    return sorted(frame for frame in candidates if frame_range.start_frame <= frame < frame_range.end_frame)
