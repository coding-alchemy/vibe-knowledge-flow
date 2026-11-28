from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..build.media import require_encodable_dimensions
from ..build.models import (
    BuildManifest, BuildOptions, Snapshot, SnapshotRecord, StageRecord, Toolchain,
    asset_ref, canonical_json, model_bytes, stages_for_audio,
)
from ..build.runtime import MediaTools, capture_runtime, verify_runtime_files
from ..model.capabilities import audio_kind, require_supported_audio
from ..model.common import AssetRef, VkfError
from . import project_error, resource_path
from .edit import read_draft
from .locking import project_lock


def load_snapshot(build_dir: Path, manifest: BuildManifest) -> Snapshot:
    path = build_dir / "snapshot.json"
    try:
        raw = read_frozen_ref(build_dir, "snapshot.json", manifest.snapshot_ref)
        snapshot = SnapshotRecord.model_validate_json(raw, by_alias=True, by_name=False).resolve(build_dir)
        if (snapshot.build_id, snapshot.revision_id, snapshot.options.draft, snapshot.toolchain) != (
            manifest.build_id, manifest.revision_id, manifest.draft, manifest.toolchain,
        ) or (snapshot.options.range is not None and snapshot.options.range != manifest.range):
            raise ValueError("Manifest differs from frozen snapshot")
        if set(manifest.stages) != set(stages_for_audio(audio_kind(snapshot.film) != "silent")):
            raise ValueError("Audio stage differs from the frozen Film")
        film_path = resource_path(build_dir, Path("input/film.json"))
        if film_path.read_bytes() != model_bytes(snapshot.film):
            raise ValueError("Frozen Film differs from snapshot")
        for ref in snapshot.resources:
            read_frozen_ref(snapshot.input_dir, ref.path, ref)
    except (OSError, ValueError, VkfError) as exc:
        raise project_error("BUILD_INPUT_INVALID", path, str(exc)) from exc
    return snapshot


def read_frozen_ref(root: Path, relative: str, ref: AssetRef) -> bytes:
    path = resource_path(root, Path(relative))
    if not path.is_file() or ref.path != relative:
        raise ValueError(f"Invalid frozen file reference: {relative}")
    raw = path.read_bytes()
    if asset_ref(relative, raw) != ref:
        raise ValueError(f"Frozen file hash differs: {relative}")
    return raw


def input_revision(draft_hash: str, refs: list[AssetRef]) -> str:
    return sha256(canonical_json({
        "draftHash": draft_hash, "resources": [ref.model_dump(by_alias=True) for ref in refs],
    })).hexdigest()


def freeze_input(project: Path, options: BuildOptions, runtime_root: Path) -> Snapshot:
    snapshot, _ = freeze_build_input(project, options, runtime_root)
    return snapshot


def freeze_build_input(project: Path, options: BuildOptions, runtime_root: Path) -> tuple[Snapshot, MediaTools]:
    """Freeze under the write lock and return the verified host tool paths separately."""
    from .resources import collect_resources, expand_film, verify_live_resources

    project = project.resolve(strict=True)
    runtime_root = runtime_root.absolute()
    with project_lock(project, "write"):
        resource_path(project, Path("film.json"))
        draft = read_draft(project)
        require_supported_audio(draft.film)
        require_encodable_dimensions(draft.film.settings.width, draft.film.settings.height)
        media_tools = MediaTools.resolve()
        media_versions = media_tools.versions()
        graph = collect_resources(project, draft.film, runtime_root)
        revision = input_revision(draft.sha256, graph.refs)

        builds = resource_path(project, Path("builds"))
        builds.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=project, prefix=".freeze-") as temporary:
            staged = Path(temporary) / "build"
            input_dir = staged / "input"
            input_dir.mkdir(parents=True)
            (staged / "stages").mkdir()
            for resource in graph.files.values():
                path = input_dir / resource.ref.path
                path.parent.mkdir(parents=True, exist_ok=True)
                # Exclusive creation also detects aliases on case-insensitive filesystems.
                try:
                    with path.open("xb") as stream:
                        stream.write(resource.raw)
                except FileExistsError as exc:
                    raise project_error("RESOURCE_PATH", resource.ref.path, "Frozen resource paths collide") from exc

            runtime = capture_runtime(runtime_root, staged / "runtime", media_versions=media_versions)
            runtime_refs = {ref.path: ref for ref in runtime.files}
            if runtime_refs.get(graph.theme_ref.path) != graph.theme_ref:
                raise project_error("INPUT_CHANGED", graph.theme_ref.path, "Theme changed during freeze")
            film = expand_film(draft.film, graph, runtime_root, staged)
            toolchain = Toolchain(
                **runtime.model_dump(exclude={"files"}), theme_ref=graph.theme_ref, font_refs=graph.font_refs,
            )
            input_hash = sha256(canonical_json({
                "revisionId": revision, "toolchain": toolchain.model_dump(by_alias=True),
                "options": options.model_dump(by_alias=True),
            })).hexdigest()
            build_id = f"{input_hash[:24]}-{uuid4()}"
            record = SnapshotRecord(
                build_id=build_id, revision_id=revision, draft_hash=draft.sha256, film=film,
                authored_entities=draft.film.entities, drawing_resources=graph.drawing_resources,
                resources=graph.refs, toolchain=toolchain, options=options,
            )
            snapshot_bytes = model_bytes(record)
            runtime_bytes = model_bytes(runtime)
            film_bytes = model_bytes(film)
            (input_dir / "film.json").write_bytes(film_bytes)
            (staged / "snapshot.json").write_bytes(snapshot_bytes)
            (staged / "runtime.json").write_bytes(runtime_bytes)
            manifest = BuildManifest(
                build_id=build_id, revision_id=revision, range=options.range, draft=options.draft, toolchain=toolchain,
                snapshot_ref=asset_ref("snapshot.json", snapshot_bytes), runtime_ref=asset_ref("runtime.json", runtime_bytes),
                stages={stage: StageRecord(input_hash=input_hash, output_refs=[], diagnostics=[])
                        for stage in stages_for_audio(audio_kind(film) != "silent")},
                groups=[], compiled=None, outputs=[], media=None, started_at=datetime.now(UTC).isoformat(),
            )
            manifest_bytes = model_bytes(manifest)
            (staged / "manifest.json").write_bytes(manifest_bytes)
            try:
                resource_path(project, Path("film.json"))
                if read_draft(project).sha256 != draft.sha256:
                    raise ValueError("Draft bytes changed")
                current = collect_resources(project, draft.film, runtime_root)
                if current != graph:
                    raise ValueError("Resource graph changed")
                for ref in graph.refs:
                    path = resource_path(input_dir, Path(ref.path))
                    if asset_ref(ref.path, path.read_bytes()) != ref:
                        raise ValueError(f"Frozen resource differs: {ref.path}")
                for relative, raw in {
                    "input/film.json": film_bytes, "snapshot.json": snapshot_bytes,
                    "runtime.json": runtime_bytes, "manifest.json": manifest_bytes,
                }.items():
                    if resource_path(staged, Path(relative)).read_bytes() != raw:
                        raise ValueError(f"Frozen metadata differs: {relative}")
                verify_runtime_files(runtime_root, runtime, development=True)
                verify_runtime_files(staged / "runtime", runtime)
                verify_live_resources(project, draft.film, graph)
                resource_path(project, Path("builds"))
                if resource_path(project, Path("film.json")).read_bytes() != draft.bytes:
                    raise ValueError("Draft bytes changed")
            except (OSError, ValueError, VkfError) as exc:
                raise project_error("INPUT_CHANGED", project, f"Input changed during freeze: {exc}") from exc

            destination = builds / build_id
            staged.rename(destination)
            return record.resolve(destination), media_tools
