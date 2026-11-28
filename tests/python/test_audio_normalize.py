import struct
import wave
from hashlib import sha256

import pytest

from vkf.audio.normalize import normalize_audio
from vkf.build.runtime import MediaTools
from vkf.model.common import VkfError


def test_normalize_pcm(tmp_path):
    source, target = tmp_path / "source.wav", tmp_path / "target.wav"
    with wave.open(str(source), "wb") as wav:
        wav.setparams((2, 2, 24000, 2400, "NONE", "not compressed"))
        wav.writeframes(b"\0" * 960 + struct.pack("<hh", 1000, 1000) * 1920 + b"\0" * 960)
    result = normalize_audio(source, target, tools=MediaTools.resolve())
    assert (result.audio.sample_rate, result.audio.channels, result.audio.total_samples) == (48000, 1, 4800)
    assert result.audio.sha256 == sha256(target.read_bytes()).hexdigest()
    with wave.open(str(target), "rb") as wav:
        assert wav.getsampwidth() == 2
        pcm = wav.readframes(4800)
    assert pcm[:640] == pcm[-640:] == bytes(640)
    assert any(pcm[960:-960])


@pytest.mark.parametrize("damaged", [b"bad", b""])
def test_invalid_input_preserves_destination(tmp_path, damaged):
    source, target = tmp_path / "source.wav", tmp_path / "target.wav"
    source.write_bytes(damaged)
    target.write_bytes(b"existing")
    with pytest.raises(VkfError, match="AUDIO_NORMALIZE"):
        normalize_audio(source, target, tools=MediaTools.resolve())
    assert target.read_bytes() == b"existing"


def test_truncated_pcm_is_rejected(tmp_path):
    source, target = tmp_path / "source.wav", tmp_path / "target.wav"
    with wave.open(str(source), "wb") as wav:
        wav.setparams((1, 2, 48000, 2400, "NONE", "not compressed"))
        wav.writeframes(bytes(4800))
    source.write_bytes(source.read_bytes()[:-100])
    with pytest.raises(VkfError, match="AUDIO_NORMALIZE"):
        normalize_audio(source, target, tools=MediaTools.resolve())
    assert not target.exists()


def test_streaming_pcm_length_placeholder(tmp_path):
    source = tmp_path / "streamed.wav"
    canonical = tmp_path / "canonical.wav"
    pcm = struct.pack("<hhhh", 0, 800, 1000, -1000) * 600
    with wave.open(str(canonical), "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    header = bytearray(canonical.read_bytes()[:44])
    struct.pack_into("<I", header, 4, 0x7FFFFFBF)
    struct.pack_into("<I", header, 40, 0x7FFFFF9B)
    downloaded = header + pcm
    source.write_bytes(downloaded)
    tools = MediaTools.resolve()

    expected = normalize_audio(canonical, tmp_path / "expected.wav", tools=tools)
    target = tmp_path / "normalized.wav"
    actual = normalize_audio(source, target, tools=tools)
    assert source.read_bytes() == downloaded
    assert actual.audio.total_samples == 4800
    assert actual.audio.sha256 == expected.audio.sha256

    source.write_bytes(downloaded[:-1])
    with pytest.raises(VkfError, match="AUDIO_NORMALIZE"):
        normalize_audio(source, target, tools=tools)
    assert sha256(target.read_bytes()).hexdigest() == expected.audio.sha256
