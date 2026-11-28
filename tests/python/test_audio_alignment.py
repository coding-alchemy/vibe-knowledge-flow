import pytest

from vkf.audio.alignment import map_timing
from vkf.audio.models import TimingResult, TimingSpan
from vkf.model.audio import AudioAsset, Phrase, SpeechRequest
from vkf.model.common import VkfError


def fixture():
    audio = AudioAsset(path="voice.wav", sha256="a" * 64, sample_rate=48000, channels=1, total_samples=3210)
    request = SpeechRequest(segment_id="section", language="zh-CN", phrases=[
        Phrase(id="a", display_text="前", speech_text="好🙂", critical=True),
        Phrase(id="b", display_text="后", speech_text="好", critical=False),
    ])
    timing = TimingResult(audio_protocol_version=1, request_id="fixture", audio_sha256=audio.sha256,
                          text="好🙂\n好", unit="samples", sample_rate=96000, origin_offset="1", tool="test",
                          spans=[TimingSpan(text_start=0, text_end=2, start="0", end="3200"),
                                 TimingSpan(text_start=3, text_end=4, start="3999", end="5999")])
    return audio, request, timing


def test_alignment_rounding_and_coverage():
    audio, request, timing = fixture()
    anchors = map_timing(audio, request, timing)
    assert [(a.start_sample, a.end_sample) for a in anchors] == [(1, 1601), (2000, 3000)]
    assert [a.phrase_id for a in anchors] == [p.id for p in request.phrases]
    raw_timing = timing.model_copy(update={"audio_sha256": "b" * 64})
    with pytest.raises(VkfError, match="ALIGNMENT_INVALID"):
        map_timing(audio, request, raw_timing)
    assert map_timing(audio, request, raw_timing, original_audio_sha256="b" * 64) == anchors


@pytest.mark.parametrize("change", [
    {"spans": []}, {"text": "好\n好"}, {"audio_sha256": "b" * 64}, {"origin_offset": "-4"},
    {"spans": [TimingSpan(text_start=0, text_end=4, start="0", end="3000")]},
    {"spans": [TimingSpan(text_start=0, text_end=1, start="0", end="3000")]},
])
def test_ambiguous_alignment_rejected(change):
    audio, request, timing = fixture()
    with pytest.raises(VkfError, match="ALIGNMENT_INVALID"):
        map_timing(audio, request, timing.model_copy(update=change))
