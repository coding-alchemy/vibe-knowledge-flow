import pytest

from vkf.audio.models import phrase_fingerprint, speech_text
from vkf.model.audio import Phrase
from vkf.model.common import VkfError


def test_text_fingerprint_boundaries():
    first = Phrase(id="a", display_text="一", speech_text="好🙂", critical=True)
    second = Phrase(id="b", display_text="二", speech_text="好", critical=False)
    phrases = [first, second]
    text = speech_text(phrases)
    assert text.text == "好🙂\n好"
    assert [(span.start, span.end) for span in text.spans] == [(0, 2), (3, 4)]
    for update in ({"id": "c"}, {"display_text": "新"}, {"speech_text": "好🙂\n"}, {"critical": False}):
        assert phrase_fingerprint([first.model_copy(update=update), second]) != phrase_fingerprint(phrases)


@pytest.mark.parametrize("text", ["", " \n"])
def test_empty_spoken_phrase_rejected(text):
    with pytest.raises(VkfError, match="SPEECH_TEXT_EMPTY"):
        speech_text([Phrase(id="a", display_text="字", speech_text=text, critical=True)])
