import runpy
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[2]
          / "audio-plugins/alignment/src/vkf_align_adapter/__main__.py")
phrase_timings = runpy.run_path(str(SCRIPT))["phrase_timings"]


def test_engine_offsets_keep_repeated_tokens_and_zero_word_timing():
    text = "好，🙂好\n好"
    phrases = [{"start": 0, "end": 4}, {"start": 5, "end": 6}]
    words = [{"text": token, "start": start, "end": end} for token, start, end in (
        ("好", "0.02", "0.25"), ("🙂", "0.25", "0.25"), ("好", "0.25", "0.50"), ("好", "0.75", "0.95")
    )]
    assert phrase_timings(text, phrases, words) == [
        {"textStart": 0, "textEnd": 4, "start": "0.02", "end": "0.50"},
        {"textStart": 5, "textEnd": 6, "start": "0.75", "end": "0.95"},
    ]
    with pytest.raises(ValueError, match="omitted"):
        phrase_timings(text, phrases, words[:-1])
    with pytest.raises(ValueError, match="nonempty"):
        phrase_timings(text, phrases, [*words[:-1], {**words[-1], "end": "0.75"}])
