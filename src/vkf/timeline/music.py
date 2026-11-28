from ..model.common import FrameRange
from ..music.models import MusicRequest, SampleRange
from .compile import SAMPLES_PER_FRAME
from .models import CompiledTimeline


def build_music_request(timeline: CompiledTimeline, frame_range: FrameRange) -> MusicRequest:
    return MusicRequest(
        schema_version=1, total_samples=timeline.total_samples, placements=timeline.music,
        speech_intervals=[
            SampleRange(start_sample=span.start_sample,
                        end_sample=span.start_sample + span.source_end_sample - span.source_start_sample)
            for span in timeline.sounds
        ],
        range=SampleRange(start_sample=frame_range.start_frame * SAMPLES_PER_FRAME,
                          end_sample=frame_range.end_frame * SAMPLES_PER_FRAME),
    )
