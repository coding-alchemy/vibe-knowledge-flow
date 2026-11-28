import wave
from io import BytesIO
from pathlib import Path

from ..model.audio import AudioAsset

from ..model.capabilities import AudioKind, audio_kind
from ..model.common import AssetRef, VkfError
from ..model.worker import FramesResult
from ..project import project_error, resource_path
from ..project.snapshot import read_frozen_ref
from .cache import frame_name
from .models import (AUDIO_FILENAMES, BUILD_ID, MUSIC_CREDITS, BuildManifest, SnapshotRecord,
                     StageName, read_build_manifest, stages_for_audio)


def is_completed(manifest: BuildManifest) -> bool:
    frame_range, media = manifest.range, manifest.media
    return bool(manifest.finished_at and manifest.compiled and frame_range and media
                and media.frame_count == frame_range.end_frame - frame_range.start_frame
                and not media.decode_errors
                and set(manifest.stages) == set(stages_for_audio("audio" in manifest.stages))
                and all(stage.status == "succeeded" for stage in manifest.stages.values()))


def verify_frame_index(directory: Path, manifest: BuildManifest) -> None:
    try:
        index_ref, *refs = manifest.stages["frames"].output_refs
        index = FramesResult.model_validate_json(read_frozen_ref(directory, "frames.json", index_ref),
                                                 by_alias=True, by_name=False)
        if (index.range != manifest.range or
                len(index.frames) != index.range.end_frame - index.range.start_frame or
                len(index.frames) != len(refs)):
            raise ValueError("Frame index range or length differs from the completed build")
        for number, (entry, ref) in enumerate(zip(index.frames, refs)):
            if (entry.frame != index.range.start_frame + number or entry.asset != ref or
                    ref.path != "stages/frames/sequence/" + frame_name(number)):
                raise ValueError("Frame index does not match the global frames and output references")
    except (OSError, ValueError, VkfError) as exc:
        raise project_error("BUILD_ARTIFACT_INVALID", "/frames", str(exc)) from exc


def build_directory(project: Path, build_id: str) -> Path:
    if not BUILD_ID.fullmatch(build_id):
        raise project_error("BUILD_ID_INVALID", "/buildId", "Invalid v2 build ID")
    return resource_path(project.resolve(strict=True), Path("builds") / build_id)


def completed_manifest(directory: Path) -> BuildManifest:
    manifest = read_build_manifest(directory) if directory.is_dir() else None
    if manifest is None or not is_completed(manifest):
        raise project_error("REVIEW_RENDER_UNAVAILABLE", "/buildId", "A completed render is required")
    verify_frame_index(directory, manifest)
    return manifest


def completed_build(project: Path, build_id: str) -> tuple[Path, BuildManifest]:
    directory = build_directory(project, build_id)
    return directory, completed_manifest(directory)


def rendered_frame(directory: Path, manifest: BuildManifest, frame: int) -> bytes:
    frame_range = manifest.range
    if frame_range is None or not frame_range.start_frame <= frame < frame_range.end_frame:
        raise project_error("RENDER_RANGE_INVALID", "/range", "Frame is outside the rendered range")
    index = frame - frame_range.start_frame
    relative = "stages/frames/sequence/" + frame_name(index)
    refs = manifest.stages["frames"].output_refs
    # completed_build verified this sequence against the hash-bound global frame index.
    if index + 1 >= len(refs):
        raise project_error("BUILD_ARTIFACT_INVALID", relative, "Rendered frame fingerprint is unavailable")
    return read_frozen_ref(directory, relative, refs[index + 1])


def _audio_outputs(directory: Path, manifest: BuildManifest) -> tuple[AudioKind, dict[str, AssetRef]]:
    raw = read_frozen_ref(directory, "snapshot.json", manifest.snapshot_ref)
    snapshot = SnapshotRecord.model_validate_json(raw, by_alias=True, by_name=False)
    kind = audio_kind(snapshot.film)
    stage: StageName = "silence" if kind == "silent" else "audio"
    other: StageName = "audio" if stage == "silence" else "silence"
    refs = manifest.stages[stage].output_refs
    outputs = {ref.path: ref for ref in refs}
    expected = {AUDIO_FILENAMES[kind]}
    if kind == "mixed":
        expected.add(MUSIC_CREDITS)
    if other in manifest.stages or len(refs) != len(expected) or set(outputs) != expected:
        raise ValueError("Audio stage outputs differ from the frozen Film")
    return kind, outputs


def build_audio_ref(directory: Path, manifest: BuildManifest) -> AudioAsset:
    try:
        kind, outputs = _audio_outputs(directory, manifest)
        path = AUDIO_FILENAMES[kind]
        ref = outputs[path]
        channels = 2 if kind == "mixed" else 1
        raw = read_frozen_ref(directory, path, ref)
        with wave.open(BytesIO(raw), "rb") as wav:
            frame_range = manifest.range
            if frame_range is None:
                raise ValueError("Missing build range")
            samples = (frame_range.end_frame - frame_range.start_frame) * 1600
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) != (channels, 2, 48000, samples):
                raise ValueError("Audio differs from the build range or expected channel count")
            pcm = wav.readframes(samples)
            if len(pcm) != samples * channels * 2 or (kind == "silent" and any(pcm)):
                raise ValueError("Build PCM is truncated or an expected silent track is not silent")
        return AudioAsset(path=path, sha256=ref.sha256, sample_rate=48000, channels=channels, total_samples=samples)
    except (KeyError, OSError, ValueError, EOFError, wave.Error, VkfError) as exc:
        raise project_error("BUILD_ARTIFACT_INVALID", "/audio", str(exc)) from exc


def build_music_credits_ref(directory: Path, manifest: BuildManifest) -> AssetRef | None:
    try:
        kind, outputs = _audio_outputs(directory, manifest)
        if kind == "mixed":
            ref = outputs[MUSIC_CREDITS]
            read_frozen_ref(directory, MUSIC_CREDITS, ref).decode("utf-8")
            return ref
        return None
    except (KeyError, OSError, ValueError, VkfError) as exc:
        raise project_error("BUILD_ARTIFACT_INVALID", MUSIC_CREDITS, str(exc)) from exc
