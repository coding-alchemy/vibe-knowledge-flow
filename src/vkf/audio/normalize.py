import subprocess
import sys
import wave
from array import array
from hashlib import file_digest
from os import fstat
from pathlib import Path
from shutil import copyfileobj
from struct import pack
from tempfile import TemporaryDirectory

from ..common.media_tools import MediaTools
from ..model.audio import AudioAsset
from ..model.common import Diagnostic
from ..common.errors import error as project_error
from .models import NormalizedAudio

SAMPLE_RATE = 48_000

# Qwen3 non-streaming synthesis may download a WAV written with streaming lengths.
_STREAMING_WAV_HEADER = (
    b"RIFF" + pack("<I", 0x7FFFFFBF)
    + b"WAVEfmt " + pack("<IHHIIHH", 16, 1, 1, 24_000, 48_000, 2, 16)
    + b"data" + pack("<I", 0x7FFFFF9B)
)


def _wav_input(source: Path, staging: Path) -> Path:
    with source.open("rb") as stream:
        header = stream.read(len(_STREAMING_WAV_HEADER))
        if header != _STREAMING_WAV_HEADER:
            return source
        payload_bytes = fstat(stream.fileno()).st_size - len(header)
        riff_bytes = payload_bytes + len(header) - 8
        if payload_bytes <= 0 or payload_bytes % 2 or riff_bytes >= 2**32:
            raise ValueError("Streaming WAV must contain complete mono PCM samples within the RIFF size limit")
        with staging.open("wb") as wav:
            wav.write(header[:4] + pack("<I", riff_bytes) + header[8:40] + pack("<I", payload_bytes))
            copyfileobj(stream, wav)
            if wav.tell() != payload_bytes + len(header):
                raise ValueError("Streaming WAV size changed during normalization")
    return staging


def _measure(path: Path, asset_path: str) -> NormalizedAudio:
    with wave.open(str(path), "rb") as wav:
        total = wav.getnframes()
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (
            1, 2, SAMPLE_RATE, "NONE",
        ) or total <= 0:
            raise ValueError("Expected nonempty mono 48 kHz 16-bit PCM")
        remaining = total
        peak = 0
        silent_samples = 0
        longest_silence = 0
        while remaining:
            size = min(remaining, SAMPLE_RATE)
            pcm = wav.readframes(size)
            if len(pcm) != size * 2:
                raise ValueError("PCM is truncated")
            samples = array("h", pcm)
            if sys.byteorder != "little":
                samples.byteswap()
            peak = max(peak, -min(samples), max(samples))
            for sample in samples:
                if abs(sample) <= 1:
                    silent_samples += 1
                else:
                    longest_silence = max(longest_silence, silent_samples)
                    silent_samples = 0
            remaining -= size
    diagnostics = []
    if peak >= 32767:
        diagnostics.append(Diagnostic(code="AUDIO_CLIPPING", path=asset_path, message="PCM reaches full scale", ids=[]))
    if peak <= 1 or max(longest_silence, silent_samples) >= SAMPLE_RATE * 2:
        diagnostics.append(Diagnostic(
            code="AUDIO_SILENCE", path=asset_path, message="PCM contains an extended silent interval", ids=[],
        ))
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    audio = AudioAsset(path=asset_path, sha256=digest, sample_rate=SAMPLE_RATE, channels=1, total_samples=total)
    return NormalizedAudio(audio=audio, diagnostics=diagnostics)


def normalize_audio(source: Path, destination: Path, *, tools: MediaTools) -> NormalizedAudio:
    try:
        with TemporaryDirectory(prefix=".normalize-", dir=destination.parent) as directory:
            staged = Path(directory) / "normalized.wav"
            wav_input = _wav_input(source, Path(directory) / "input.wav")
            subprocess.run([
                str(tools.ffmpeg), "-hide_banner", "-v", "error", "-xerror", "-nostdin",
                "-err_detect", "explode", "-protocol_whitelist", "file,pipe",
                "-i", str(wav_input.absolute()), "-map", "0:a:0",
                "-map_metadata", "-1", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le",
                "-fflags", "+bitexact", "-f", "wav", str(staged),
            ], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
            result = _measure(staged, destination.name)
            staged.replace(destination)
        return result
    except (OSError, ValueError, EOFError, wave.Error, subprocess.CalledProcessError) as exc:
        message = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc)
        raise project_error("AUDIO_NORMALIZE", source, message) from exc
