from __future__ import annotations

import json
import re
import subprocess
import sys
import wave
from array import array
from fractions import Fraction
from hashlib import file_digest, sha256
from io import BytesIO
from math import sqrt
from pathlib import Path
from tempfile import TemporaryDirectory

from ..model.audio import AudioAsset
from ..model.capabilities import AudioKind
from ..model.common import Diagnostic, FrameRange, VkfError
from ..music.render import render_music
from ..project import project_error, resource_path
from ..timeline.compile import SAMPLES_PER_FRAME
from ..timeline.models import CompiledTimeline
from ..timeline.music import build_music_request
from .models import MediaReport
from .runtime import MediaTools

_FPS = 30
_SAMPLE_RATE = _FPS * SAMPLES_PER_FRAME
_AUDIO_TOLERANCE = 48  # One millisecond for MP4 edit-list rounding.


def require_encodable_dimensions(width: int, height: int) -> None:
    issues = [
        Diagnostic(code="RENDER_DIMENSION_UNSUPPORTED", path=f"/settings/{name}", ids=[],
                   message=f"libx264/yuv420p requires an even {name}; got {value}")
        for name, value in (("width", width), ("height", height)) if value % 2
    ]
    if issues:
        raise VkfError(issues)


def _run(executable: Path, args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(executable), *args], cwd=cwd, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, check=True)


def _message(exc: Exception) -> str:
    if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
        return str(exc.stderr).strip()
    return str(exc)


def write_silence(path: Path, frame_range: FrameRange) -> AudioAsset:
    """Write a PCM asset beside the eventual video and return its relative name."""
    samples = (frame_range.end_frame - frame_range.start_frame) * SAMPLES_PER_FRAME
    try:
        if samples * 2 + 36 > 0xFFFFFFFF:
            raise ValueError("PCM would exceed the WAV RIFF size limit")
        with TemporaryDirectory(prefix=".silence-", dir=path.parent) as directory:
            staged = Path(directory) / path.name
            with wave.open(str(staged), "wb") as wav:
                wav.setparams((1, 2, _SAMPLE_RATE, samples, "NONE", "not compressed"))
                chunk = bytes(_SAMPLE_RATE * 2)
                remaining = samples * 2
                while remaining:
                    size = min(len(chunk), remaining)
                    wav.writeframesraw(chunk[:size])
                    remaining -= size
            with staged.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            staged.replace(path)
        return AudioAsset(path=path.name, sha256=digest, sample_rate=_SAMPLE_RATE,
                          channels=1, total_samples=samples)
    except (OSError, ValueError, wave.Error) as exc:
        raise project_error("RENDER_SILENCE", path, str(exc)) from exc


def _zero_frames(wav: wave.Wave_write, samples: int) -> None:
    zeros = bytes(min(samples, _SAMPLE_RATE) * 2)
    while samples:
        size = min(samples, _SAMPLE_RATE)
        wav.writeframesraw(zeros[:size * 2])
        samples -= size


def write_narration(path: Path, timeline: CompiledTimeline, input_root: Path, frame_range: FrameRange) -> AudioAsset:
    origin = frame_range.start_frame * SAMPLES_PER_FRAME
    stop = frame_range.end_frame * SAMPLES_PER_FRAME
    count = stop - origin
    try:
        if stop > timeline.total_samples or count * 2 + 36 > 0xFFFFFFFF:
            raise ValueError("Narration range is outside the timeline or exceeds the WAV size limit")
        with TemporaryDirectory(prefix=".narration-", dir=path.parent) as directory:
            staged = Path(directory) / path.name
            position = origin
            previous_end = 0
            with wave.open(str(staged), "wb") as output:
                output.setparams((1, 2, _SAMPLE_RATE, count, "NONE", "not compressed"))
                for span in timeline.sounds:
                    asset = span.audio
                    length = span.source_end_sample - span.source_start_sample
                    end = span.start_sample + length
                    if (span.start_sample < previous_end or end > timeline.total_samples
                            or not 0 <= span.source_start_sample < span.source_end_sample <= asset.total_samples):
                        raise ValueError("Invalid or overlapping narration span")
                    previous_end = end
                    start = max(span.start_sample, origin)
                    limit = min(end, stop)
                    if start >= limit:
                        continue
                    raw = resource_path(input_root, Path(asset.path)).read_bytes()
                    if sha256(raw).hexdigest() != asset.sha256:
                        raise ValueError("Narration bytes differ from the frozen asset")
                    with wave.open(BytesIO(raw), "rb") as source:
                        if (source.getnchannels(), source.getsampwidth(), source.getframerate(), source.getnframes()) != (
                            1, 2, _SAMPLE_RATE, asset.total_samples,
                        ):
                            raise ValueError("Invalid normalized narration")
                        source.setpos(span.source_start_sample + start - span.start_sample)
                        pcm = source.readframes(limit - start)
                        if len(pcm) != (limit - start) * 2:
                            raise ValueError("Truncated narration asset")
                    _zero_frames(output, start - position)
                    output.writeframesraw(pcm)
                    position = limit
                _zero_frames(output, stop - position)
            with staged.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            staged.replace(path)
        return AudioAsset(path=path.name, sha256=digest, sample_rate=_SAMPLE_RATE, channels=1, total_samples=count)
    except (OSError, ValueError, EOFError, wave.Error, VkfError) as exc:
        raise project_error("RENDER_NARRATION", path, str(exc)) from exc


def write_mixed_audio(path: Path, timeline: CompiledTimeline, input_root: Path, frame_range: FrameRange) -> AudioAsset:
    with TemporaryDirectory(prefix=".mix-", dir=path.parent) as directory:
        work = Path(directory)
        request = build_music_request(timeline, frame_range)
        music = render_music(request, input_root, work / "bed")
        count = music.audio.total_samples
        source_path = work / "bed" / music.audio.path
        if not timeline.sounds:
            source_path.replace(path)
            return music.audio.model_copy(update={"path": path.name})
        narration = work / "voice.wav"
        write_narration(narration, timeline, input_root, frame_range)
        mixed = work / "mix.wav"
        with (wave.open(str(source_path), "rb") as bed, wave.open(str(narration), "rb") as voice,
              wave.open(str(mixed), "wb") as output):
            output.setparams((2, 2, _SAMPLE_RATE, count, "NONE", "not compressed"))
            remaining = count
            while remaining:
                size = min(remaining, 12_000)
                music_pcm = _samples(bed.readframes(size))
                voice_pcm = _samples(voice.readframes(size))
                if len(music_pcm) != size * 2 or len(voice_pcm) != size:
                    raise project_error("RENDER_MIX", path, "Music or narration PCM was truncated")
                for index, value in enumerate(voice_pcm):
                    for channel in (index * 2, index * 2 + 1):
                        combined = music_pcm[channel] + value
                        if not -32768 <= combined <= 32767:
                            sample = frame_range.start_frame * SAMPLES_PER_FRAME + count - remaining + index
                            raise project_error("AUDIO_CLIPPING", path, f"Mixed audio exceeds PCM limits at sample {sample}")
                        music_pcm[channel] = combined
                if sys.byteorder != "little":
                    music_pcm.byteswap()
                output.writeframesraw(music_pcm.tobytes())
                remaining -= size
        with mixed.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        mixed.replace(path)
    return AudioAsset(path=path.name, sha256=digest, sample_rate=_SAMPLE_RATE, channels=2, total_samples=count)


def _samples(raw: bytes) -> array[int]:
    samples = array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def _check_signal(reference: array[int], actual: array[int], size: int) -> None:
    energy = sum(value * value for value in reference)
    observed = sum(value * value for value in actual)
    if energy >= size * 16:
        cross = sum(a * b for a, b in zip(reference, actual, strict=True))
        if not energy / 4 <= observed <= energy * 4 or cross < 0.75 * sqrt(energy * observed):
            raise ValueError("Encoded audio does not match the scheduled PCM")
    elif observed > max(size * 64, energy * 16):
        raise ValueError("Unexpected audio in a quiet interval")


def _assert_audio_matches(tools: MediaTools, video: Path, audio: Path, samples: int, channels: int) -> None:
    # AAC is lossy. Compare each channel within the effective MP4 duration.
    with wave.open(str(audio), "rb") as source, TemporaryDirectory(prefix=".pcm-", dir=video.parent) as work:
        decoded = Path(work) / "decoded.pcm"
        _run(tools.ffmpeg, [
            "-v", "error", "-xerror", "-nostdin", "-i", str(video), "-map", "0:a:0", "-f", "s16le", str(decoded),
        ])
        with decoded.open("rb") as stream:
            remaining = samples
            while remaining:
                size = min(remaining, 12_000)
                reference = _samples(source.readframes(size))
                actual = _samples(stream.read(size * channels * 2))
                if len(reference) != size * channels or len(actual) != size * channels:
                    raise ValueError("Encoded audio is truncated")
                for channel in range(channels):
                    _check_signal(reference[channel::channels], actual[channel::channels], size)
                remaining -= size


def encode_video(
    frames_dir: Path, audio: AudioAsset, frame_range: FrameRange, output: Path, *,
    tools: MediaTools | None = None, audio_mode: AudioKind = "silent",
) -> MediaReport:
    frame_count = frame_range.end_frame - frame_range.start_frame
    try:
        if tools is None:
            tools = MediaTools.resolve()
            tools.versions()
        audio_path = output.parent.absolute() / audio.path
        with audio_path.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        channels = 2 if audio_mode == "mixed" else 1
        if (audio.sample_rate, audio.channels, audio.total_samples, audio.sha256) != (
            _SAMPLE_RATE, channels, frame_count * SAMPLES_PER_FRAME, digest,
        ):
            raise ValueError("PCM does not match the frame range or its recorded hash")
        with TemporaryDirectory(prefix=".encode-", dir=output.parent) as directory:
            staged = Path(directory).absolute() / output.name
            _run(tools.ffmpeg, [
                "-hide_banner", "-v", "error", "-xerror", "-nostdin", "-framerate", str(_FPS),
                "-start_number", "0", "-i", "%08d.png", "-f", "wav", "-i", str(audio_path),
                "-map", "0:v:0", "-map", "1:a:0", "-t", str(frame_count / _FPS), "-c:v", "libx264",
                "-preset", "fast", "-threads", "4", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                "-movie_timescale", str(_SAMPLE_RATE), "-movflags", "+faststart", str(staged),
            ], cwd=frames_dir)
            report = probe_media(staged, frame_range, tools=tools, audio_mode=audio_mode)
            if report.decode_errors:
                raise ValueError("\n".join(report.decode_errors))
            if audio_mode != "silent":
                _assert_audio_matches(tools, staged, audio_path, audio.total_samples, channels)
            staged.replace(output)
        return report
    except (OSError, ValueError, EOFError, wave.Error, VkfError, subprocess.CalledProcessError) as exc:
        message = exc.diagnostics[0].message if isinstance(exc, VkfError) else _message(exc)
        raise project_error("RENDER_ENCODE", output, message) from exc


def probe_media(
    path: Path, expected: FrameRange, *, tools: MediaTools | None = None,
    audio_mode: AudioKind = "silent",
) -> MediaReport:
    path = path.absolute()
    count = expected.end_frame - expected.start_frame
    samples = count * SAMPLES_PER_FRAME
    try:
        if tools is None:
            tools = MediaTools.resolve()
            tools.versions()
        info = _run(tools.ffprobe, [
            "-v", "error", "-count_frames", "-show_entries",
            "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_read_frames,start_pts,duration_ts,"
            "time_base,sample_rate,channels",
            "-of", "json", str(path),
        ])
        streams = json.loads(info.stdout)["streams"]
        videos = [stream for stream in streams if stream["codec_type"] == "video"]
        audios = [stream for stream in streams if stream["codec_type"] == "audio"]
        if len(videos) != 1 or len(audios) != 1:
            raise ValueError("Expected exactly one video stream and one audio stream")
        video, audio = videos[0], audios[0]
        fps = Fraction(video["avg_frame_rate"])
        frame_count = int(video["nb_read_frames"])
        if (video["codec_name"], fps, frame_count, int(video["start_pts"])) != ("h264", Fraction(_FPS), count, 0):
            raise ValueError("Expected H.264 with the requested frame count, 30 fps, and zero start")
        channels = 2 if audio_mode == "mixed" else 1
        if (audio["codec_name"], int(audio["sample_rate"]), audio["channels"]) != ("aac", _SAMPLE_RATE, channels):
            raise ValueError(f"Expected 48 kHz AAC with {channels} channel(s)")
        tick_samples = Fraction(audio["time_base"]) * _SAMPLE_RATE
        duration = int(audio["duration_ts"]) * tick_samples
        start = int(audio["start_pts"]) * tick_samples
        if abs(duration - samples) > _AUDIO_TOLERANCE or abs(start) > _AUDIO_TOLERANCE:
            raise ValueError(f"Expected {samples} effective audio samples at zero, found {duration} at {start}")

        errors = [info.stderr.strip()] if info.stderr.strip() else []
        try:
            decoded = _run(tools.ffmpeg, [
                "-hide_banner", "-v", "error", "-xerror", "-nostdin", "-i", str(path),
                "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
            ])
            if decoded.stderr.strip():
                errors.append(decoded.stderr.strip())
        except subprocess.CalledProcessError as exc:
            errors.append(_message(exc))

        peak = -120.0  # Finite report floor for digital silence.
        measurements: dict[str, float | int] = {}
        if audio_mode == "mixed":
            measurements["audio_channels"] = 2
        if not errors:
            meter = _run(tools.ffmpeg, [
                "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info", "-i", str(path),
                "-map", "0:a:0", "-af", "ebur128=peak=true:framelog=verbose", "-f", "null", "-",
            ])
            summary = meter.stderr.rsplit("Summary:", 1)[-1]
            match = re.search(r"\bPeak:\s*(-?[\d.]+|-inf) dBFS", summary)
            if match is None:
                raise ValueError("Audio peak missing from FFmpeg summary")
            if match[1] != "-inf":
                if audio_mode == "silent":
                    raise ValueError(f"Expected digital silence, found audio peak {match[1]} dBTP")
                peak = float(match[1])
            loudness = re.search(r"\bI:\s+(-?[\d.]+) LUFS", summary)
            if audio_mode == "mixed" and samples >= 19_200 and loudness and float(loudness[1]) > -70:
                measurements["integrated_lufs"] = float(loudness[1])
        return MediaReport.model_validate({
            "width": video["width"], "height": video["height"], "fps": _FPS, "frame_count": frame_count,
            "duration_samples": round(duration), "has_audio": True, "true_peak_dbtp": peak,
            "decode_errors": errors, **measurements,
        })
    except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError, subprocess.CalledProcessError) as exc:
        raise project_error("MEDIA_PROBE", path, _message(exc)) from exc
