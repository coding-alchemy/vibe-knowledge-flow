from factories import make_audio_project
from vkf.model.common import FrameRange
from vkf.project.edit import read_draft
from vkf.themes import load_theme
from vkf.timeline.compile import compile_timeline
from vkf.timeline.subtitles import clip_cues, write_srt


def test_speech_timeline(tmp_path):
    film = read_draft(make_audio_project(tmp_path / "project")).film
    timeline = compile_timeline(film, load_theme(film.settings.theme_id))
    assert (timeline.segments[0].audio_end_sample, timeline.segments[0].end_sample) == (3210, 8000)
    assert (timeline.total_frames, timeline.total_samples) == (5, 8000)
    assert (timeline.actions[0].start_frame, timeline.actions[0].rounding_error_samples) == (1, 800)
    assert len(timeline.sounds) == 1
    frame_range = FrameRange(start_frame=1, end_frame=4)
    assert [(cue.start_sample, cue.end_sample) for cue in clip_cues(timeline.cues, frame_range)] == [(0, 801)]
    assert b"00:00:00,000 --> 00:00:00,017" in write_srt(timeline.cues, frame_range)
