from typing import Literal

from pydantic import Field

from ..model.audio import AudioAsset
from ..model.common import ContractModel, Count, Finite, Id, SafeInt
from ..model.film import Camera, GeometryProperty, TimeRef
from ..music.models import MusicPlacement


class ResolvedSegment(ContractModel):
    id: Id
    start_sample: Count
    audio_end_sample: Count
    end_sample: Count


class ResolvedShot(ContractModel):
    id: Id
    start_frame: Count
    end_frame: Count
    transition_start_frame: Count
    camera: Camera


class FrameVisibility(ContractModel):
    start_frame: Count
    end_frame: Count


class FrameAction(ContractModel):
    id: Id
    entity_id: Id
    property: GeometryProperty
    duration_frames: Count
    from_: Finite = Field(alias="from")
    to: Finite
    easing: Literal["linear", "ease-in-out"]
    start_frame: Count
    end_frame: Count


class ResolvedAction(FrameAction):
    # The diagnostic timeline preserves the authored anchor for traceability.
    # ScenePacket only carries the numeric FrameAction fields.
    start: TimeRef
    rounding_error_samples: SafeInt


class SubtitleCue(ContractModel):
    phrase_id: Id
    display_text: str
    start_sample: Count
    end_sample: Count


class NarrationSpan(ContractModel):
    segment_id: Id
    audio: AudioAsset
    start_sample: Count
    source_start_sample: Count
    source_end_sample: Count


class CompiledTimeline(ContractModel):
    fps: Literal[30]
    sample_rate: Literal[48000]
    total_frames: Count
    total_samples: Count
    segments: list[ResolvedSegment]
    shots: list[ResolvedShot]
    actions: list[ResolvedAction]
    cues: list[SubtitleCue]
    sounds: list[NarrationSpan]
    music: list[MusicPlacement] = Field(default_factory=list, exclude_if=lambda value: not value)
