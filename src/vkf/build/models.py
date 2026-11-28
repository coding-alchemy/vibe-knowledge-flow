import json
import re
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from ..common.serialization import asset_ref as asset_ref, canonical_json as canonical_json, model_bytes as model_bytes
from ..model.capabilities import AudioKind
from ..model.common import AssetRef, ContractModel, Diagnostic, Finite, FrameRange, Omittable, PositiveCount, ResourcePath, Sha256
from ..model.film import Entity, Film
from ..model.worker import ProtocolVersion
from ..project import project_error, resource_path

type StageName = Literal["timeline", "layout", "frames", "silence", "audio", "encode", "checks"]
AUDIO_FILENAMES: dict[AudioKind, str] = {
    "silent": "silence.wav", "narration": "narration.wav", "mixed": "mix.wav",
}
MUSIC_CREDITS = "music-credits.md"

STAGES: tuple[StageName, ...] = ("timeline", "layout", "frames", "silence", "encode", "checks")
def stages_for_audio(has_audio: bool) -> tuple[StageName, ...]:
    if has_audio:
        return ("timeline", "layout", "frames", "audio", "encode", "checks")
    return STAGES


BUILD_ID = re.compile(r"[a-f0-9]{24}-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


class BuildOptions(ContractModel):
    range: FrameRange | None = None
    draft: bool = False


class RuntimeEnvironment(ContractModel):
    python_version: str
    node_version: str
    chromium_version: str
    ffmpeg_version: str
    ffprobe_version: str
    os: str
    arch: str


class RuntimeManifest(RuntimeEnvironment):
    protocol_version: ProtocolVersion
    files: list[AssetRef]
    python_lock_sha256: Sha256
    node_lock_sha256: Sha256
    runtime_sha256: Sha256


class Toolchain(RuntimeEnvironment):
    protocol_version: ProtocolVersion
    python_lock_sha256: Sha256
    node_lock_sha256: Sha256
    runtime_sha256: Sha256
    theme_ref: AssetRef
    font_refs: list[AssetRef]


class DrawingResources(ContractModel):
    entry: ResourcePath
    paths: list[ResourcePath]


class SnapshotRecord(ContractModel):
    build_id: str
    revision_id: Sha256
    draft_hash: Sha256
    build_dir: Literal["."] = "."
    input_dir: Literal["input"] = "input"
    runtime_dir: Literal["runtime"] = "runtime"
    film: Film
    authored_entities: list[Entity]
    drawing_resources: list[DrawingResources]
    resources: list[AssetRef]
    toolchain: Toolchain
    options: BuildOptions

    def resolve(self, build_dir: Path) -> "Snapshot":
        data = self.model_dump(mode="python")
        data.update(build_dir=build_dir, input_dir=build_dir / self.input_dir,
                    runtime_dir=build_dir / self.runtime_dir)
        return Snapshot.model_validate(data)


class Snapshot(ContractModel):
    build_id: str
    revision_id: Sha256
    draft_hash: Sha256
    build_dir: Path
    input_dir: Path
    runtime_dir: Path
    film: Film
    authored_entities: list[Entity]
    drawing_resources: list[DrawingResources]
    resources: list[AssetRef]
    toolchain: Toolchain
    options: BuildOptions


class StageRecord(ContractModel):
    status: Literal["pending", "running", "succeeded", "failed", "interrupted"] = "pending"
    input_hash: Sha256
    output_refs: list[AssetRef]
    diagnostics: list[Diagnostic]


class CacheRecord(ContractModel):
    input_hash: Sha256
    code_hash: Sha256
    resource_hash: Sha256
    range: FrameRange
    width: PositiveCount
    height: PositiveCount
    output_refs: list[AssetRef]


class RebuildPlan(ContractModel):
    reused_group_ids: list[str]
    rebuilt_group_ids: list[str]
    reasons: list[Diagnostic]


class ShotGroup(ContractModel):
    id: str
    range: FrameRange
    cache: CacheRecord | None = None
    outcome: Literal["reused", "rebuilt"] | None = None
    source_build_id: str | None = None


class MediaReport(ContractModel):
    width: PositiveCount
    height: PositiveCount
    fps: PositiveCount
    frame_count: PositiveCount
    duration_samples: PositiveCount
    has_audio: bool
    true_peak_dbtp: Finite
    decode_errors: list[str]
    audio_channels: Omittable[Literal[2]] = None
    integrated_lufs: Omittable[Finite] = None


class BuildManifest(ContractModel):
    manifest_version: Literal[2] = 2
    build_id: str
    revision_id: Sha256
    range: FrameRange | None
    draft: bool
    toolchain: Toolchain
    snapshot_ref: AssetRef
    runtime_ref: AssetRef
    stages: dict[StageName, StageRecord]
    groups: list[ShotGroup]
    compiled: dict[str, AssetRef] | None
    outputs: list[AssetRef]
    media: MediaReport | None
    started_at: str
    finished_at: str | None = None
    rebuild_plan: RebuildPlan | None = None


def read_build_manifest(directory: Path) -> BuildManifest | None:
    path = resource_path(directory, Path("manifest.json"))
    try:
        raw = json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise project_error("BUILD_MANIFEST_INVALID", path, str(exc)) from exc
    # v1 uses the same build ID syntax and directory, with a separate manifest.
    if isinstance(raw, dict) and "manifestVersion" not in raw and "attemptId" in raw:
        return None
    if not isinstance(raw, dict) or type(raw.get("manifestVersion")) is not int or raw["manifestVersion"] != 2:
        raise project_error("BUILD_MANIFEST_INVALID", path, "Expected explicit manifestVersion 2")
    try:
        manifest = BuildManifest.model_validate(raw, by_alias=True, by_name=False)
    except ValidationError as exc:
        raise project_error("BUILD_MANIFEST_INVALID", path, str(exc)) from exc
    if manifest.build_id != directory.name or set(manifest.stages) != set(stages_for_audio("audio" in manifest.stages)):
        raise project_error("BUILD_MANIFEST_INVALID", path, "Build ID or stages differ from the v2 build contract")
    return manifest
