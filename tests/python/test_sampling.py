from vkf.build.sampling import sample_layout_frames
from vkf.model.common import FrameRange
from vkf.timeline.models import FrameVisibility, SubtitleCue

from factories import scene_packet


def test_sampling_boundaries():
    packet = scene_packet()
    packet.entities[-1].visible = FrameVisibility(start_frame=8, end_frame=10)
    packet.cues = [SubtitleCue(phrase_id="caption", display_text="字幕", start_sample=12800, end_sample=16000)]
    assert {7, 8, 9, 10} <= set(sample_layout_frames(packet, FrameRange(start_frame=0, end_frame=60)))
    assert sample_layout_frames(packet, FrameRange(start_frame=8, end_frame=10)) == [8, 9]
    packet.entities.pop()
    packet.actions = []
    assert {7, 8, 9, 10} <= set(sample_layout_frames(packet, FrameRange(start_frame=0, end_frame=60)))
    packet.subtitles.burn_in = False
    assert {7, 8, 9, 10}.isdisjoint(sample_layout_frames(packet, FrameRange(start_frame=0, end_frame=60)))
