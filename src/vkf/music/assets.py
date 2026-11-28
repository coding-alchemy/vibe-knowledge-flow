import json
import re
import shutil
import subprocess
import wave
from hashlib import file_digest, sha256
from math import log10
from pathlib import Path
from stat import S_ISREG
from struct import iter_unpack
from tempfile import TemporaryDirectory

from ..model.audio import AudioAsset
from ..model.common import AssetRef
from .errors import music_error
from .models import MusicAsset, MusicMetadata, MusicProvenance, VerifiedMusic

_SAMPLE_RATE = 48_000
# Restrict media inputs to standalone audio/container formats, excluding playlists.
_FORMATS = "wav,mp3,flac,ogg,mov,aac,matroska,webm,aiff,ape,asf"


def _local_file(root: Path, relative: str) -> Path:
    part_path = Path(relative)
    if part_path.is_absolute() or ".." in part_path.parts or not part_path.parts:
        raise ValueError("Resource must stay inside its root")
    path = root
    for part in part_path.parts:
        path /= part
        if path.is_symlink():
            raise ValueError(f"Symbolic link in music resource: {relative}")
    if not S_ISREG(path.stat().st_mode):
        raise ValueError(f"Expected a regular music file: {relative}")
    return path


def _hash(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _pcm(path: Path) -> tuple[int, int]:
    with wave.open(str(path), "rb") as stream:
        count = stream.getnframes()
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate(), stream.getcomptype()) != (
            2, 2, _SAMPLE_RATE, "NONE",
        ) or count <= 0:
            raise ValueError("Expected nonempty stereo 48 kHz 16-bit PCM")
        peak = 0
        remaining = count
        while remaining:
            size = min(remaining, _SAMPLE_RATE)
            raw = stream.readframes(size)
            if len(raw) != size * 4:
                raise ValueError("Music PCM is truncated")
            peak = max(peak, max(abs(sample) for sample, in iter_unpack("<h", raw)))
            remaining -= size
        return count, peak


def _process(tool: Path, args: list[str]) -> str:
    completed = subprocess.run([str(tool), *args], check=True, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True)
    return completed.stdout or completed.stderr


def _normalize(source: Path, destination: Path, ffmpeg: Path, ffprobe: Path) -> tuple[AudioAsset, dict[str, float | str]]:
    inputs = ["-protocol_whitelist", "file,pipe", "-format_whitelist", _FORMATS]
    probe = _process(ffprobe, ["-v", "error", *inputs, "-select_streams", "a:0", "-show_entries",
                               "stream=channels", "-of", "json", str(source)])
    streams = json.loads(probe)["streams"]
    if not streams or streams[0].get("channels") not in (1, 2):
        raise ValueError("Music source must have one or two channels")
    channel_map = ["-af", "pan=stereo|c0=c0|c1=c0"] if streams[0]["channels"] == 1 else []
    _process(ffmpeg, ["-v", "error", "-xerror", "-nostdin", "-err_detect", "explode", *inputs, "-i", str(source),
                      "-map", "0:a:0", "-map_metadata", "-1", *channel_map, "-ar", str(_SAMPLE_RATE), "-c:a",
                      "pcm_s16le", "-fflags", "+bitexact", "-f", "wav", str(destination)])
    count, peak = _pcm(destination)
    audio = AudioAsset(path=destination.name, sha256=_hash(destination), sample_rate=_SAMPLE_RATE,
                       channels=2, total_samples=count)
    if not peak:
        return audio, {"measurement_notes": "Integrated loudness and peak are undefined for digital silence."}
    measurements: dict[str, float | str] = {"peak_dbfs": 20 * log10(peak / 32768)}
    report = _process(ffmpeg, ["-hide_banner", "-nostats", "-nostdin", "-i", str(destination), "-af",
                               "ebur128", "-f", "null", "-"])
    loudness = re.findall(r"\bI:\s+(-?\d+(?:\.\d+)?) LUFS", report)
    if count >= 19_200 and loudness and float(loudness[-1]) > -70:
        measurements["integrated_lufs"] = float(loudness[-1])
    else:
        measurements["measurement_notes"] = "Integrated loudness is below the measurement gate or the file is too short."
    return audio, measurements


def inspect_music(asset: MusicAsset, asset_root: Path) -> VerifiedMusic:
    try:
        root = asset_root.resolve(strict=True)
        provenance_path = _local_file(root, asset.provenance.path)
        raw = provenance_path.read_bytes()
        if sha256(raw).hexdigest() != asset.provenance.sha256:
            raise ValueError("Music provenance differs from its recorded hash")
        provenance = MusicProvenance.model_validate_json(raw, by_alias=True, by_name=False)
        prefix = provenance_path.parent.relative_to(root)
        expected = provenance.audio.model_copy(update={"path": (prefix / provenance.audio.path).as_posix()})
        if expected != asset.audio:
            raise ValueError("Music provenance does not identify the adopted audio")
        files = [asset.provenance]
        seen = {provenance_path.name.casefold()}
        for ref in [provenance.original, provenance.audio, *provenance.dependencies]:
            path = _local_file(root, (prefix / ref.path).as_posix())
            relative = path.relative_to(provenance_path.parent).as_posix()
            if relative.casefold() in seen or _hash(path) != ref.sha256:
                raise ValueError(f"Duplicate or changed music resource: {relative}")
            seen.add(relative.casefold())
            files.append(AssetRef(path=path.relative_to(root).as_posix(), sha256=ref.sha256))
        count, _ = _pcm(root / asset.audio.path)
        if count != asset.audio.total_samples:
            raise ValueError("Music PCM differs from its recorded sample count")
        return VerifiedMusic(provenance=provenance, files=files)
    except (OSError, ValueError, EOFError, wave.Error, RuntimeError) as exc:
        raise music_error("MUSIC_ASSET", asset.provenance.path, str(exc)) from exc


def import_music(
    source: Path, metadata_path: Path, asset_root: Path, *, ffmpeg: Path, ffprobe: Path,
) -> MusicAsset:
    try:
        source = _local_file(source.parent.resolve(strict=True), source.name)
        metadata_path = _local_file(metadata_path.parent.resolve(strict=True), metadata_path.name)
        raw_metadata = metadata_path.read_bytes()
        metadata = MusicMetadata.model_validate_json(raw_metadata, by_alias=True, by_name=False)
        evidence = [_local_file(metadata_path.parent, name) for name in metadata.evidence_files]
        inputs = [source, metadata_path, *evidence]
        if len({str(path).casefold() for path in inputs}) != len(inputs):
            raise ValueError("Music evidence must be distinct from the source, metadata and other evidence")
        asset_root.mkdir(parents=True, exist_ok=True)
        root = asset_root.resolve(strict=True)
        with TemporaryDirectory(prefix=".music-", dir=root) as temporary:
            staged = Path(temporary) / "contents"
            staged.mkdir()
            original = staged / "original.audio"
            shutil.copyfile(source, original)
            original_ref = AssetRef(path=original.name, sha256=_hash(original))
            dependencies = []
            (staged / "evidence").mkdir()
            for index, path in enumerate(evidence):
                copied = staged / "evidence" / f"{index:04d}{path.suffix}"
                shutil.copyfile(path, copied)
                dependencies.append(AssetRef(path=copied.relative_to(staged).as_posix(), sha256=_hash(copied)))
            audio, measurements = _normalize(original, staged / "normalized.wav", ffmpeg, ffprobe)
            if (metadata_path.read_bytes() != raw_metadata or _hash(source) != original_ref.sha256
                    or any(_hash(path) != ref.sha256 for path, ref in zip(evidence, dependencies, strict=True))):
                raise ValueError("Music or its evidence changed during import")
            provenance = MusicProvenance.model_validate({
                **metadata.model_dump(exclude={"evidence_files"}), "original": original_ref, "audio": audio,
                "dependencies": dependencies, **measurements,
            })
            raw = (provenance.model_dump_json(by_alias=True, indent=2) + "\n").encode()
            digest = sha256(raw).hexdigest()
            (staged / "provenance.json").write_bytes(raw)
            asset = MusicAsset(audio=audio.model_copy(update={"path": f"{digest}/{audio.path}"}),
                               provenance=AssetRef(path=f"{digest}/provenance.json", sha256=digest))
            destination = root / digest
            if not destination.exists() and not destination.is_symlink():
                try:
                    staged.rename(destination)
                except OSError:
                    if not destination.is_dir():
                        raise
            inspect_music(asset, root)
        return asset
    except (OSError, ValueError, EOFError, wave.Error, RuntimeError, subprocess.CalledProcessError) as exc:
        message = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc)
        raise music_error("MUSIC_IMPORT", source, message) from exc
