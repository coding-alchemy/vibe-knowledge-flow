"""Publish verified task resources without changing the Film draft."""

import os
import re
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from ..authoring.models import AssetsVisualDraft, TimedVisualDraft, VisualAsset, VisualDraft
from ..authoring.validate import _check
from ..build.runtime import RUNTIME_ROOT
from ..common.files import verify_published_files
from ..common.serialization import asset_ref, canonical_json
from ..model.common import AssetRef, ContractModel, VkfError
from ..model.film import Action, Entity, Shot, Source
from ..music.assets import inspect_music
from ..music.models import MusicAsset
from ..sources.capture import bundle_digest
from ..sources.models import SourceBundle
from ..sources.verify import snapshot_bytes
from . import project_error, resource_path
from .edit import read_draft
from .locking import project_lock
from .resources import _drawing_modules


class CopyReport(ContractModel):
    copied: list[AssetRef]
    reused: list[AssetRef]


class MaterializedSources(ContractModel):
    sources: list[Source]
    files: list[AssetRef]
    origins: dict[str, str]
    report: CopyReport


class MaterializedMusic(ContractModel):
    asset: MusicAsset
    files: list[AssetRef]
    report: CopyReport


class _VisualMaterialization(ContractModel):
    files: list[AssetRef]
    report: CopyReport


class MaterializedVisualAssets(_VisualMaterialization):
    scope: Literal["assets"] = "assets"
    entities: list[VisualAsset]


class MaterializedTimedVisual(_VisualMaterialization):
    scope: Literal["timed"] = "timed"
    entities: list[Entity]
    actions: list[Action]
    shots: list[Shot]


type MaterializedVisual = MaterializedVisualAssets | MaterializedTimedVisual


def _read_files(root: Path, refs: list[AssetRef]) -> dict[Path, bytes]:
    files: dict[Path, bytes] = {}
    names: set[str] = set()
    for ref in refs:
        path = Path(ref.path)
        if path == Path(".") or path.as_posix().casefold() in names:
            raise project_error("MATERIALIZE_INVALID", ref.path, "Ambiguous file path")
        names.add(path.as_posix().casefold())
        try:
            raw = resource_path(root, path).read_bytes()
        except OSError as exc:
            raise project_error("MATERIALIZE_INVALID", path, "Cannot read materialization input") from exc
        if sha256(raw).hexdigest() != ref.sha256:
            raise project_error("MATERIALIZE_INVALID", path, "Materialization input bytes differ")
        files[path] = raw
    return files


def _publish(project: Path, directories: dict[Path, dict[Path, bytes]]) -> CopyReport:
    copied: list[AssetRef] = []
    reused: list[AssetRef] = []
    with TemporaryDirectory(dir=project, prefix=".materialize-") as temporary:
        staged = Path(temporary)
        for directory, files in directories.items():
            for relative, raw in files.items():
                output = staged / directory / relative
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(raw)
        with project_lock(project, "write"):
            pending = []
            for directory, files in directories.items():
                target = resource_path(project, directory)
                refs = [asset_ref((directory / path).as_posix(), raw) for path, raw in files.items()]
                if target.exists():
                    verify_published_files(target, files, "MATERIALIZE_CONFLICT")
                    reused.extend(refs)
                else:
                    pending.append((directory, target))
                    copied.extend(refs)
            for directory, target in pending:
                target.parent.mkdir(parents=True, exist_ok=True)
                (staged / directory).rename(target)
    return CopyReport(copied=copied, reused=reused)


def _source_tree(source: Source, files: dict[Path, bytes]) -> dict[str, str]:
    snapshot = Path(source.snapshot_path)
    return {os.path.relpath(path, snapshot.parent): sha256(files[path]).hexdigest()
            for path in [snapshot, *map(Path, source.image_paths)]}


def materialize_sources(project: Path, task_dir: Path, bundle: SourceBundle) -> MaterializedSources:
    project = project.resolve(strict=True)
    task_dir = task_dir.resolve(strict=True)
    current = {source.id: source for source in read_draft(project).film.sources}
    file_refs = {item.path: item for item in bundle.files}
    files = _read_files(task_dir, bundle.files)
    sources = []
    registered: set[str] = set()
    consumed: set[Path] = set()
    directories: dict[Path, dict[Path, bytes]] = {}
    for source in bundle.sources:
        if source.id in registered or source.original_path != source.snapshot_path:
            raise project_error("MATERIALIZE_INVALID", source.id, "Expected one captured snapshot per source")
        registered.add(source.id)
        snapshot_bytes(task_dir, source, file_refs)
        snapshot = Path(source.snapshot_path)
        if (len(snapshot.parts) < 3 or snapshot.parts[0] != "sources"
                or not re.fullmatch("[a-f0-9]{64}", snapshot.parts[1])):
            raise project_error("MATERIALIZE_INVALID", snapshot, "Expected a captured source bundle path")
        prefix = Path(*snapshot.parts[:2])
        paths = [snapshot, *map(Path, source.image_paths)]
        if not all(path.is_relative_to(prefix) for path in paths):
            raise project_error("MATERIALIZE_INVALID", snapshot, "Source image leaves its bundle")
        consumed.update(paths)
        tree = {path.relative_to(prefix): files[path] for path in paths}
        if bundle_digest(tree) != prefix.name:
            raise project_error("MATERIALIZE_INVALID", prefix, "Source bundle hash differs")
        if source.id in current:
            existing = current[source.id]
            existing_files = {
                path: resource_path(project, path).read_bytes()
                for path in map(Path, [existing.snapshot_path, *existing.image_paths])
            }
            if existing.sha256 != source.sha256 or _source_tree(existing, existing_files) != _source_tree(source, files):
                raise project_error("MATERIALIZE_CONFLICT", source.id, "Existing source has different snapshot or image bytes")
        original = Path("inputs") / prefix.name
        for directory in (prefix, original):
            for path, raw in tree.items():
                previous = directories.setdefault(directory, {}).setdefault(path, raw)
                if previous != raw:
                    raise project_error("MATERIALIZE_CONFLICT", directory / path, "Source paths conflict")
        sources.append(source.model_copy(update={"original_path": (original / snapshot.relative_to(prefix)).as_posix()}))
    if registered != bundle.origins.keys() or consumed != files.keys():
        raise project_error("MATERIALIZE_INVALID", "/sources", "Source bundle files and origins must match the closure")
    report = _publish(project, directories)
    return MaterializedSources(sources=sources, files=[*report.copied, *report.reused], origins=bundle.origins, report=report)


def materialize_visual(project: Path, task_dir: Path, result: VisualDraft) -> MaterializedVisual:
    project = project.resolve(strict=True)
    task_dir = task_dir.resolve(strict=True)
    if issues := _check(task_dir, result):
        raise VkfError(issues)
    declared = _read_files(task_dir, result.files)
    entries = dict.fromkeys(Path(entity.drawing_path).as_posix()
                            for entity in result.entities if entity.drawing_path is not None)

    def drawing(path: str) -> bytes:
        if Path(path) not in declared:
            raise project_error("MATERIALIZE_INVALID", path, "Drawing dependency is missing from files")
        return declared[Path(path)]

    modules, _ = _drawing_modules(task_dir, entries, RUNTIME_ROOT, drawing)
    assets = {Path(entity.asset_path) for entity in result.entities if entity.asset_path is not None}
    files = {path: declared[path] for path in sorted({*map(Path, modules), *assets})}
    digest = sha256(canonical_json([asset_ref(path.as_posix(), raw).model_dump(by_alias=True)
                                  for path, raw in files.items()])).hexdigest()
    prefix = Path("visual") / digest
    report = _publish(project, {prefix: files} if files else {})
    result_files = [*report.copied, *report.reused]

    def prefixed[T: (Entity, VisualAsset)](entity: T) -> T:
        return entity.model_copy(update={
            name: (prefix / value).as_posix() for name, value in
            (("asset_path", entity.asset_path), ("drawing_path", entity.drawing_path)) if value is not None
        })

    if isinstance(result, AssetsVisualDraft):
        return MaterializedVisualAssets(entities=[prefixed(entity) for entity in result.entities],
                                        files=result_files, report=report)
    assert isinstance(result, TimedVisualDraft)
    return MaterializedTimedVisual(entities=[prefixed(entity) for entity in result.entities], actions=result.actions,
                                   shots=result.shots, files=result_files, report=report)


def materialize_music(project: Path, task_dir: Path, asset: MusicAsset) -> MaterializedMusic:
    project = project.resolve(strict=True)
    task_dir = task_dir.resolve(strict=True)
    inspection = inspect_music(asset, task_dir)
    files = _read_files(task_dir, inspection.files)
    origin = Path(asset.provenance.path).parent
    prefix = Path("music") / asset.provenance.sha256
    relative = {path.relative_to(origin): raw for path, raw in files.items()}
    report = _publish(project, {prefix: relative})
    adopted = MusicAsset(
        audio=asset.audio.model_copy(update={"path": (prefix / Path(asset.audio.path).relative_to(origin)).as_posix()}),
        provenance=asset.provenance.model_copy(update={"path": (prefix / Path(asset.provenance.path).name).as_posix()}),
    )
    checked = inspect_music(adopted, project)
    return MaterializedMusic(asset=adopted, files=checked.files, report=report)
