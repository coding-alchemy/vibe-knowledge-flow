import ctypes
import errno
import json
import os
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import ValidationError

from ..build.models import model_bytes
from ..build.runtime import RUNTIME_ROOT
from ..model.common import ContractModel, Diagnostic, Id, Positive, VkfError, json_pointer
from ..model.film import Film, _unique_object, _validate_wire_value, parse_film
from ..themes import load_theme
from . import project_error, resource_path, verify_published_files
from .edit import _write_draft
from .resources import ResourceGraph, collect_resources, verify_live_resources

_REPORT = "migration-report.json"
_HISTORY = frozenset({
    "builds", "cache", ".cache", "review.json", "reviews", "reviews.json", "exports",
    "current-export.json", "timeline.json", "subtitles.srt",
})
_RECORDINGS = Path("audio/recordings.json")


class MigrationReport(ContractModel):
    source_project: str
    supported: bool = False
    source_draft_hash: str | None = None
    target_draft_hash: str | None = None
    field_changes: list[str]
    unmigrated_files: list[str]
    history: list[str]
    diagnostics: list[Diagnostic]


class _LegacyVoice(ContractModel):
    provider: Literal["minimax"]
    model: Id
    voice_id: Id
    speed: Positive


@dataclass(frozen=True)
class _Migration:
    live_film: Film
    target_film: Film
    graph: ResourceGraph
    files: dict[Path, bytes]
    other_fonts: dict[Path, bytes]
    original_paths: dict[Path, Path | None]


def _manifest_entries(project: Path) -> list[object]:
    try:
        path = resource_path(project, _RECORDINGS)
        if not path.is_file():
            return []
        data = json.loads(path.read_bytes())
    except (OSError, ValueError, VkfError):
        # An unreadable legacy manifest cannot change the decision to block speech.
        return []
    return data if isinstance(data, list) else []


def _legacy_audio(project: Path, data: dict[str, object]) -> list[Diagnostic]:
    issues: list[Diagnostic] = []

    def unavailable(path: str, feature: str, record: dict[str, object]) -> None:
        identifier = record.get("id")
        issues.append(Diagnostic(
            code="AUDIO_FEATURE_NOT_IMPLEMENTED", path=path,
            message=f"{feature} requires the preserved v1 environment",
            ids=[identifier] if isinstance(identifier, str) else [],
        ))

    manifest = None
    for name in ("segments", "tracks", "actions"):
        records = data.get(name)
        if not isinstance(records, list):
            continue
        for index, record in enumerate(records):
            if not isinstance(record, dict):
                continue
            path = f"/{name}/{index}"
            if name == "segments" and record.get("kind") == "speech":
                unavailable(path + "/kind", "Speech", record)
                if "recording" in record:
                    unavailable(path + "/recording", "Explicit recording", record)
                else:
                    if manifest is None:
                        manifest = _manifest_entries(project)
                    for i, entry in enumerate(manifest):
                        if isinstance(entry, dict) and entry.get("segmentId") == record.get("id"):
                            if entry.get("recording"):
                                unavailable(f"/{_RECORDINGS.as_posix()}/{i}/recording", "Manifest recording", record)
                            break
            elif name == "tracks" and record.get("kind") in ("bgm", "sfx"):
                feature = "Background music" if record["kind"] == "bgm" else "Track sound effects"
                unavailable(path, feature, record)
            elif name == "actions" and "sfxAssetPath" in record:
                unavailable(path + "/sfxAssetPath", "Action sound effects", record)
    return issues


def _legacy_film(project: Path, raw: bytes) -> Film:
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        _validate_wire_value(data)
    except (ValueError, RecursionError) as exc:
        raise project_error("INVALID_RECORD", "film.json", str(exc)) from exc
    if not isinstance(data, dict) or type(data.get("schemaVersion")) not in (float, int) or data["schemaVersion"] != 1:
        raise project_error("SCHEMA_VERSION", "/schemaVersion", "Migration requires Film schemaVersion 1")
    if issues := _legacy_audio(project, data):
        raise VkfError(issues)

    settings = data.get("settings")
    if isinstance(settings, dict):
        try:
            _LegacyVoice.model_validate(settings.pop("voice", None), by_alias=True, by_name=False)
        except ValidationError as exc:
            raise VkfError([
                Diagnostic(code="INVALID_RECORD", path="/settings/voice" + json_pointer(*issue["loc"]),
                           message=issue["msg"], ids=[])
                for issue in exc.errors(include_url=False)
            ]) from exc
    data["schemaVersion"] = 2
    return parse_film(json.dumps(data).encode())


def _present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _resolve_legacy_original(path: Path) -> Path | None:
    # v1 allowed external original Markdown and followed its provenance links.
    try:
        return path.resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except RuntimeError as exc:
        raise project_error("RESOURCE_PATH", path, "Cannot resolve legacy original source") from exc


def _inventory(project: Path, report: MigrationReport) -> None:
    report.history = sorted(path.name for path in project.iterdir() if path.name.casefold() in _HISTORY)
    for directory, subdirectories, files in project.walk():
        if directory == project:
            subdirectories[:] = [name for name in subdirectories if name.casefold() not in _HISTORY | {".git"}]
            files = [name for name in files if name.casefold() not in _HISTORY | {".git", "film.json"}]
        report.unmigrated_files.extend((directory / name).relative_to(project).as_posix() for name in files)
    report.unmigrated_files.sort()


def _prepare(project: Path, report: MigrationReport) -> _Migration:
    draft_path = resource_path(project, Path("film.json"))
    if not draft_path.is_file():
        raise project_error("RESOURCE_MISSING", draft_path, "Expected a legacy Film file")
    raw = draft_path.read_bytes()
    report.source_draft_hash = sha256(raw).hexdigest()
    _inventory(project, report)
    film = _legacy_film(project, raw)
    live = film.model_copy(deep=True)
    originals: dict[str, Path] = {}
    original_paths: dict[Path, Path | None] = {}
    for source in live.sources:
        original_alias = Path(os.path.abspath(project / source.original_path))
        original = _resolve_legacy_original(original_alias)
        originals[source.id] = original_alias
        original_paths[original_alias] = original
        # The v2 graph still receives a regular resolved path or the registered snapshot.
        source.original_path = str(original) if original is not None else source.snapshot_path

    graph = collect_resources(project, live, RUNTIME_ROOT)
    changes = ["/schemaVersion: 1 → 2", "/settings/voice: removed inactive v1 configuration"]
    files = {Path(path): resource.raw for path, resource in graph.files.items()
             if resource.source.is_relative_to(project)}
    for index, source in enumerate(film.sources):
        authored = source.original_path
        snapshot = Path(source.snapshot_path)
        original_resource = graph.files[graph.originals[source.id]]
        if original_resource.ref.sha256 != source.sha256:
            raise project_error("SOURCE_STALE", f"/sources/{index}/originalPath",
                                f"Original differs from registered snapshot for {source.id}")

        if originals[source.id] != project / snapshot:
            # Keep an editable copy and retain every relative Markdown image link.
            bundle = [snapshot, *map(Path, source.image_paths)]
            base = Path(os.path.commonpath([path.parent.as_posix() for path in bundle]))
            prefix = Path("inputs/migrated") / sha256(snapshot.as_posix().encode()).hexdigest()
            for path in bundle:
                target = prefix / path.relative_to(base)
                if target in files and files[target] != files[path]:
                    raise project_error("RESOURCE_PATH", target, "Migrated original would overwrite an input")
                files[target] = files[path]
            source.original_path = (prefix / snapshot.relative_to(base)).as_posix()
        else:
            source.original_path = snapshot.as_posix()
        if source.original_path != authored:
            changes.append(f"/sources/{index}/originalPath: {authored} → {source.original_path}")

    other_fonts: dict[Path, bytes] = {}
    for theme in ("warm-paper", "clear-diagram"):
        for name in load_theme(theme).resource_paths:
            path = Path(name)
            if path not in files:
                candidate = resource_path(project, path)
                if _present(candidate):
                    if not candidate.is_file():
                        raise project_error("RESOURCE_MISSING", candidate, "Expected a regular font resource")
                    other_fonts[path] = files[path] = candidate.read_bytes()

    for path in files:
        if path.parts[0].casefold() in _HISTORY | {_REPORT, ".git"}:
            raise project_error("RESOURCE_PATH", path, "An input collides with migration metadata or v1 history")
    report.field_changes = changes
    report.unmigrated_files = [
        path for path in report.unmigrated_files if path not in graph.files and Path(path) not in other_fonts
    ]
    return _Migration(live, film, graph, files, other_fonts, original_paths)


def _record_failure(report: MigrationReport, exc: VkfError | OSError | ValueError) -> None:
    if isinstance(exc, VkfError):
        report.diagnostics.extend(exc.diagnostics)
    else:
        report.diagnostics.append(Diagnostic(code="MIGRATION_IO", path="", message=str(exc), ids=[]))


def inspect_v1(project: Path) -> MigrationReport:
    report = MigrationReport(source_project=str(project.absolute()), field_changes=[],
                             unmigrated_files=[], history=[], diagnostics=[])
    try:
        project = project.resolve(strict=True)
        report.source_project = str(project)
        _prepare(project, report)
        report.supported = True
    except (VkfError, OSError, ValueError) as exc:
        _record_failure(report, exc)
    return report


def _publish_new_directory(stage: Path, destination: Path) -> None:
    # A normal POSIX rename can replace a competing empty directory.
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        result = libc.renamex_np(os.fsencode(stage), os.fsencode(destination), ctypes.c_uint(0x4))  # RENAME_EXCL
    elif sys.platform == "linux" and hasattr(libc, "renameat2"):
        at_fdcwd, rename_noreplace = -100, ctypes.c_uint(1)
        result = libc.renameat2(at_fdcwd, os.fsencode(stage), at_fdcwd, os.fsencode(destination), rename_noreplace)
    else:
        raise project_error("MIGRATION_PLATFORM", destination, "Exclusive directory publication is unavailable")
    if result != 0:
        code = ctypes.get_errno()
        if code in (errno.EEXIST, errno.ENOTEMPTY):
            raise project_error("PROJECT_EXISTS", destination, "Migration target already exists")
        raise OSError(code, os.strerror(code), destination)


def migrate_v1(source: Path, destination: Path) -> MigrationReport:
    report = MigrationReport(source_project=str(source.absolute()), field_changes=[],
                             unmigrated_files=[], history=[], diagnostics=[])
    try:
        source = source.resolve(strict=True)
        report.source_project = str(source)
        # Resolve only the parent so a competing leaf link never redirects publication.
        destination = destination.parent.resolve() / destination.name
        if _present(destination):
            raise project_error("PROJECT_EXISTS", destination, "Migration target already exists")
        if any(parent.exists() and parent.samefile(source) for parent in destination.parents):
            raise project_error("MIGRATION_PATH", destination, "Migration target must be outside the source")
        migration = _prepare(source, report)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".vkf-migrate-", dir=destination.parent) as temporary:
            stage = Path(temporary) / "project"
            stage.mkdir()
            for relative, raw in migration.files.items():
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(raw)
            # The private stage has no competing writers.
            draft = _write_draft(stage, migration.target_film)
            collect_resources(stage, draft.film, RUNTIME_ROOT)
            try:
                verify_live_resources(source, migration.live_film, migration.graph)
                verify_published_files(source, migration.other_fonts, "INPUT_CHANGED")
                if (sha256(resource_path(source, Path("film.json")).read_bytes()).hexdigest()
                        != report.source_draft_hash or any(
                            _resolve_legacy_original(path) != expected
                            for path, expected in migration.original_paths.items()
                        )):
                    raise ValueError("Legacy draft or original source changed")
            except (VkfError, OSError, ValueError) as exc:
                raise project_error("INPUT_CHANGED", source, str(exc)) from exc
            completed = report.model_copy(update={"supported": True, "target_draft_hash": draft.sha256})
            (stage / _REPORT).write_bytes(model_bytes(completed))
            _publish_new_directory(stage, destination)
            return completed
    except (VkfError, OSError, ValueError) as exc:
        _record_failure(report, exc)
    return report
