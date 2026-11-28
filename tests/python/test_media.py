import pytest

from vkf.build.media import encode_video, write_silence
from vkf.model.common import FrameRange, VkfError


def test_encode_rejects_bad_png(tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    (frames / "00000000.png").write_bytes(b"broken png")
    frame_range = FrameRange(start_frame=8, end_frame=9)
    audio = write_silence(tmp_path / "silence.wav", frame_range)
    output = tmp_path / "video.mp4"
    with pytest.raises(VkfError, match="RENDER_ENCODE"):
        encode_video(frames, audio, frame_range, output)
    assert not output.exists()


def test_missing_ffmpeg_reports_diagnostic(tmp_path, monkeypatch):
    monkeypatch.setenv("FFMPEG_PATH", str(tmp_path / "missing"))
    frame_range = FrameRange(start_frame=8, end_frame=9)
    audio = write_silence(tmp_path / "silence.wav", frame_range)
    with pytest.raises(VkfError, match="RENDER_ENCODE"):
        encode_video(tmp_path / "frames", audio, frame_range, tmp_path / "video.mp4")
