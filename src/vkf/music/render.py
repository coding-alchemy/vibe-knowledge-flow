import wave
from bisect import bisect_right
from collections.abc import Iterator
from hashlib import file_digest, sha256
from math import floor
from pathlib import Path
from struct import iter_unpack, pack_into
from tempfile import TemporaryDirectory

from ..model.audio import AudioAsset
from ..model.common import AssetRef
from .credits import _credit_text, _sources, _tracks
from .errors import music_error
from .models import MusicPlacement, MusicRequest, MusicResult, SampleRange

_BLOCK = 12_000
_ATTACK = 4_800
_RELEASE = 19_200


def _speech_groups(intervals: list[SampleRange]) -> tuple[list[int], list[int]]:
    starts: list[int] = []
    ends: list[int] = []
    for interval in sorted(intervals, key=lambda span: span.start_sample):
        if ends and interval.start_sample - ends[-1] < 12_000:
            ends[-1] = max(ends[-1], interval.end_sample)
        else:
            starts.append(interval.start_sample)
            ends.append(interval.end_sample)
    return starts, ends


def _duck(sample: int, starts: list[int], ends: list[int], target: float) -> float:
    after = bisect_right(starts, sample)
    recovery = min(1.0, max(0.0, (sample - ends[after - 1]) / _RELEASE)) if after else 1.0
    attack = min(1.0, (starts[after] - sample) / _ATTACK) if after < len(starts) else 1.0
    return target + (1 - target) * min(recovery, attack)


def _fade(distance: int, duration: int) -> float:
    return min(1.0, distance / max(duration - 1, 1)) if duration else 1.0


def _read(source: wave.Wave_read, start: int, size: int) -> Iterator[tuple[int, int]]:
    source.setpos(start)
    raw = source.readframes(size)
    if len(raw) != size * 4:
        raise ValueError("Music PCM was truncated")
    return iter_unpack("<hh", raw)


def _render_placement(
    output: wave.Wave_write, root: Path, placement: MusicPlacement, begin: int, end: int,
    speech_starts: list[int], speech_ends: list[int],
) -> None:
    crossfade = placement.loop_crossfade_samples
    length = placement.source_stop - placement.source_start_sample
    stride = length - crossfade
    gain = placement.linear_gain()
    duck = 10 ** (placement.ducking_db / 20)
    position = begin - placement.start_sample
    stop = end - placement.start_sample
    duration = placement.end_sample - placement.start_sample
    with wave.open(str(root / placement.music.audio.path), "rb") as source:
        while position < stop:
            cycle, offset = divmod(position, stride)
            overlap = cycle > 0 and offset < crossfade
            limit = crossfade if overlap else stride
            size = min(_BLOCK, stop - position, limit - offset)
            frames = _read(source, placement.source_start_sample + offset, size)
            previous = _read(source, placement.source_start_sample + stride + offset, size) if overlap else None
            pcm = bytearray(size * 4)
            for index, (source_left, source_right) in enumerate(frames):
                left, right = float(source_left), float(source_right)
                if previous is not None:
                    old_left, old_right = next(previous)
                    weight = (offset + index) / (crossfade - 1) if crossfade > 1 else 1.0
                    left = old_left * (1 - weight) + left * weight
                    right = old_right * (1 - weight) + right * weight
                x = position + index
                level = gain * _fade(x, placement.fade_in_samples) * _fade(duration - 1 - x, placement.fade_out_samples)
                if duck != 1:
                    level *= _duck(placement.start_sample + x, speech_starts, speech_ends, duck)
                left *= level
                right *= level
                if not (-32768 <= left <= 32767 and -32768 <= right <= 32767):
                    raise music_error("AUDIO_CLIPPING", placement.id, "Music exceeds the PCM amplitude limit")
                pack_into("<hh", pcm, index * 4, floor(left + 0.5), floor(right + 0.5))
            output.writeframesraw(pcm)
            position += size


def _silence(output: wave.Wave_write, count: int) -> None:
    while count:
        size = min(count, _BLOCK)
        output.writeframesraw(bytes(size * 4))
        count -= size


def render_music(request: MusicRequest, asset_root: Path, output_dir: Path) -> MusicResult:
    try:
        request = MusicRequest.model_validate(request.model_dump())
    except ValueError as exc:
        raise music_error("MUSIC_REQUEST", "/placements", str(exc)) from exc
    span = request.output_range
    count = span.end_sample - span.start_sample
    if count * 4 + 36 > 0xFFFFFFFF:
        raise music_error("MUSIC_REQUEST", "/range", "Music output exceeds the WAV size limit")
    if output_dir.exists() or output_dir.is_symlink():
        raise music_error("MUSIC_OUTPUT", output_dir, "Music output directory must not exist")
    sources = _sources(request, asset_root)
    text, used = _credit_text(request, sources)
    try:
        with TemporaryDirectory(prefix=".music-render-", dir=output_dir.parent) as temporary:
            staged = Path(temporary) / "contents"
            staged.mkdir()
            path = staged / "bgm.wav"
            with wave.open(str(path), "wb") as output:
                output.setparams((2, 2, 48000, count, "NONE", "not compressed"))
                cursor = span.start_sample
                starts, ends = _speech_groups(request.speech_intervals)
                for placement in _tracks(request):
                    start = max(span.start_sample, placement.start_sample)
                    end = min(span.end_sample, placement.end_sample)
                    if start < end:
                        _silence(output, start - cursor)
                        _render_placement(output, asset_root, placement, start, end, starts, ends)
                        cursor = end
                _silence(output, span.end_sample - cursor)
            with path.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            audio = AudioAsset(path=path.name, sha256=digest, sample_rate=48000, channels=2, total_samples=count)
            raw_credits = text.encode()
            credits = AssetRef(path="music-credits.md", sha256=sha256(raw_credits).hexdigest())
            (staged / credits.path).write_bytes(raw_credits)
            result = MusicResult(schema_version=1, audio=audio, credits=credits, used_assets=used)
            (staged / "result.json").write_text(result.model_dump_json(by_alias=True, indent=2) + "\n", encoding="utf-8")
            staged.rename(output_dir)
        return result
    except (OSError, ValueError, EOFError, wave.Error) as exc:
        raise music_error("MUSIC_OUTPUT", output_dir, str(exc)) from exc
