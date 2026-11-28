from ..model.common import FrameRange
from .compile import SAMPLES_PER_FRAME
from .models import SubtitleCue

_SAMPLES_PER_MILLISECOND = 48


def clip_cues(cues: list[SubtitleCue], frame_range: FrameRange) -> list[SubtitleCue]:
    origin = frame_range.start_frame * SAMPLES_PER_FRAME
    stop = frame_range.end_frame * SAMPLES_PER_FRAME
    return [
        SubtitleCue(phrase_id=cue.phrase_id, display_text=cue.display_text,
                    start_sample=max(cue.start_sample, origin) - origin, end_sample=min(cue.end_sample, stop) - origin)
        for cue in cues if max(cue.start_sample, origin) < min(cue.end_sample, stop)
    ]


def _clock(milliseconds: int) -> str:
    seconds, millis = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def write_srt(cues: list[SubtitleCue], frame_range: FrameRange) -> bytes:
    blocks = []
    for index, cue in enumerate(clip_cues(cues, frame_range), 1):
        start = _clock(cue.start_sample // _SAMPLES_PER_MILLISECOND)
        end = _clock(-(-cue.end_sample // _SAMPLES_PER_MILLISECOND))
        blocks.append(f"{index}\n{start} --> {end}\n{cue.display_text}\n")
    return "\n".join(blocks).encode("utf-8")
