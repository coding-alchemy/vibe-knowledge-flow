import wave
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from ..audio.binding import validate_recording
from ..audio.models import EvidenceDocument
from ..model.audio import NarrationBinding
from ..build.models import DrawingResources, asset_ref, canonical_json
from ..model.common import AssetRef, VkfError
from ..model.film import BgmTrack, Entity, Film, SpeechSegment, Unit, parse_film
from ..model.worker import (
    AnalyzeDrawingPayload, AnalyzeDrawingResult, DrawingModule, ExpandDrawingsPayload,
    ExpandDrawingsResult, WorkerRequest,
)
from ..music.assets import inspect_music
from ..music.models import MusicAsset
from ..sources.capture import _capture_bundle, canonical_original, markdown_image_paths
from ..sources.verify import read_snapshot
from ..themes import Theme, parse_theme
from ..worker import call_worker
from . import project_error, resource_path
from .source_range import validate_source_range


@dataclass(frozen=True)
class Resource:
    source: Path
    ref: AssetRef
    raw: bytes


@dataclass(frozen=True)
class ResourceGraph:
    files: dict[str, Resource]
    modules: dict[str, DrawingModule]
    drawing_resources: list[DrawingResources]
    originals: dict[str, str]
    theme_ref: AssetRef
    theme: Theme
    font_refs: list[AssetRef]

    @property
    def refs(self) -> list[AssetRef]:
        return [self.files[path].ref for path in sorted(self.files)]


def _read_resource(path: Path, code: str = "RESOURCE_MISSING") -> bytes:
    try:
        if path.is_file():
            return path.read_bytes()
    except OSError as exc:
        raise project_error(code, path, "Cannot read resource") from exc
    raise project_error(code, path, "Expected a readable resource file")


def narration_resources(project: Path, binding: NarrationBinding) -> list[Resource]:
    def checked(ref: AssetRef, base: Path) -> Resource:
        source = resource_path(project, Path(ref.path), base=base)
        raw = _read_resource(source, "RECORDING_INVALID")
        frozen = asset_ref(source.relative_to(project).as_posix(), raw)
        if frozen.sha256 != ref.sha256:
            raise project_error("RECORDING_INVALID", source, "Narration resource hash differs")
        return Resource(source, frozen, raw)

    if binding.anchors is None:
        raise project_error("ALIGNMENT_REQUIRED", binding.segment_id, "Recording has no evidence")
    anchors = binding.anchors
    audio = checked(binding.audio, project)
    evidence = checked(anchors.provenance, project)
    try:
        with wave.open(BytesIO(audio.raw), "rb") as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getnframes()) != (
                48000, 1, 2, binding.audio.total_samples,
            ) or len(wav.readframes(wav.getnframes())) != binding.audio.total_samples * 2:
                raise ValueError("PCM metadata or payload differs from the recording")
        document = EvidenceDocument.model_validate_json(evidence.raw, by_alias=True, by_name=False)
        if (document.audio_sha256, document.phrase_content_sha256, document.items) != (
            anchors.audio_sha256, anchors.phrase_content_sha256, anchors.items,
        ):
            raise ValueError("Evidence does not match the binding")
        dependencies = [checked(ref, evidence.source.parent) for ref in document.dependencies]
        paths = [item.source for item in dependencies]
        if evidence.source in paths or len(paths) != len(set(paths)):
            raise ValueError("Evidence cannot repeat dependencies or reference itself")
    except (ValueError, EOFError, wave.Error) as exc:
        raise project_error("RECORDING_INVALID", evidence.source, str(exc)) from exc
    return [audio, evidence, *dependencies]


def _dependency(project: Path, importer: str, specifier: str) -> str:
    base = project / Path(importer).parent
    target = resource_path(project, Path(specifier), base=base)
    candidates = [target]
    if target.suffix == ".js":
        candidates.append(target.with_suffix(".ts"))
    if target != project:
        candidates.extend([target.with_name(target.name + ".ts"), target.with_name(target.name + ".js")])
    candidates.extend([target / "index.ts", target / "index.js"])
    for candidate in candidates:
        candidate = resource_path(project, candidate.relative_to(project))
        if candidate.is_file():
            return candidate.relative_to(project).as_posix()
    raise project_error("RESOURCE_MISSING", importer, f"Drawing dependency not found: {specifier}")


def _drawing_modules(
    project: Path, entries: Iterable[str], runtime: Path, read: Callable[[str], bytes],
) -> tuple[dict[str, DrawingModule], list[DrawingResources]]:
    entries = tuple(entries)
    modules: dict[str, DrawingModule] = {}
    drawing_resources = []
    if entries:
        with TemporaryDirectory(prefix="vkf-drawing-") as output:
            for entry in entries:
                pending = dict.fromkeys([entry])
                visited: dict[str, None] = {}
                while pending:
                    path = next(iter(pending))
                    del pending[path]
                    visited[path] = None
                    if path not in modules:
                        contents = read(path).decode("utf-8", errors="replace")
                        result = call_worker(WorkerRequest(
                            protocol_version=1, request_id="analyze", operation="analyze-drawing",
                            payload=AnalyzeDrawingPayload(path=path, source=contents),
                        ), runtime=runtime, output_dir=Path(output), timeout_s=10)
                        assert isinstance(result.payload, AnalyzeDrawingResult)
                        dependencies = {
                            specifier: _dependency(project, path, specifier)
                            for specifier in result.payload.specifiers
                        }
                        modules[path] = DrawingModule(source=contents, dependencies=dependencies)
                    for dependency in modules[path].dependencies.values():
                        if dependency not in visited:
                            pending[dependency] = None
                drawing_resources.append(DrawingResources(entry=entry, paths=list(visited)))

    return modules, drawing_resources


def collect_resources(project: Path, film: Film, runtime: Path) -> ResourceGraph:
    project = project.resolve(strict=True)
    files: dict[str, Resource] = {}

    def add(source: Path, path: str, code: str = "RESOURCE_MISSING", raw: bytes | None = None) -> Resource:
        data = _read_resource(source, code) if raw is None else raw
        if path.casefold() == "film.json" or path.casefold().startswith("film.json/"):
            raise project_error("RESOURCE_PATH", path, "Resource collides with the frozen Film")
        try:
            ref = asset_ref(path, data)
        except ValidationError as exc:
            raise project_error("RESOURCE_PATH", path, "Resource path cannot be represented in the snapshot") from exc
        resource = Resource(source, ref, data)
        existing = files.get(path)
        if existing is not None:
            if existing.raw != data:
                raise project_error("INPUT_CHANGED", path, "Resource bytes or destination conflict")
            return existing
        files[path] = resource
        return resource

    def add_project(path: str, code: str = "RESOURCE_MISSING") -> Resource:
        source = resource_path(project, Path(path))
        return add(source, source.relative_to(project).as_posix(), code)

    theme_path = Path(f"assets/themes/{film.settings.theme_id}.json")
    theme_file = resource_path(runtime, theme_path)
    theme_raw = _read_resource(theme_file, "THEME_INVALID")
    theme_ref = asset_ref(theme_path.as_posix(), theme_raw)
    theme = parse_theme(theme_raw, film.settings.theme_id, theme_file, film.settings.background)
    alternate_assets = {
        path for font in theme.font_paths[1:]
        for path in (font, f"assets/fonts/OFL-{Path(font).stem.lower()}.txt")
    }
    for path in theme.resource_paths:
        code = "FONT_MISSING" if path in theme.font_paths else "RESOURCE_MISSING"
        font_asset = resource_path(project, Path(path))
        # Older content projects may only carry the theme's original font.
        if path in alternate_assets and not font_asset.exists():
            font_asset = resource_path(runtime, Path(path))
        add(font_asset, path, code)
    font_refs = [files[path].ref for path in theme.font_paths]

    originals: dict[str, str] = {}
    source_bytes: dict[str, bytes] = {}
    for source in film.sources:
        captured = read_snapshot(project, source)
        source_bytes[source.id] = captured[Path(source.snapshot_path)]
        for relative, raw in captured.items():
            add(project / relative, relative.as_posix(), raw=raw)
        original = canonical_original(project, Path(source.original_path))
        internal = original.is_relative_to(project)
        bundle = _capture_bundle(original, root=project if internal else None)
        destination = bundle.base.relative_to(project) if internal else Path("originals") / bundle.bundle_hash
        for relative, raw in bundle.resources.items():
            add(bundle.base / relative, (destination / relative).as_posix(), raw=raw)
        originals[source.id] = (destination / bundle.source_path).as_posix()

    _validate_source_ranges(film, source_bytes)
    for entity in film.entities:
        if entity.asset_path is not None:
            add_project(entity.asset_path)

    for segment in film.segments:
        if isinstance(segment, SpeechSegment):
            for resource in narration_resources(project, validate_recording(segment)):
                add(resource.source, resource.ref.path, raw=resource.raw)

    for track in film.tracks:
        if isinstance(track, BgmTrack):
            music = inspect_music(MusicAsset(audio=track.asset, provenance=track.license_ref), project)
            for ref in music.files:
                if add_project(ref.path, "MUSIC_ASSET").ref != ref:
                    raise project_error("MUSIC_ASSET", ref.path, "Music changed while reading the resource graph")

    entries = dict.fromkeys(Path(entity.drawing_path).as_posix()
                            for entity in film.entities if entity.drawing_path is not None)
    modules, drawing_resources = _drawing_modules(project, entries, runtime, lambda path: add_project(path).raw)
    return ResourceGraph(files, modules, drawing_resources, originals, theme_ref, theme, font_refs)


def _validate_source_ranges(film: Film, sources: dict[str, bytes]) -> None:
    records: list[Unit | Entity] = [*film.units, *film.entities]
    for record in records:
        for ref in record.source_refs:
            try:
                validate_source_range(sources[ref.source_id], ref.start_offset, ref.end_offset)
            except VkfError as exc:
                raise project_error("INVALID_RANGE", record.id, exc.diagnostics[0].message) from exc


def expand_film(film: Film, graph: ResourceGraph, runtime: Path, output: Path) -> Film:
    data = film.model_dump(by_alias=True, mode="json")
    if graph.modules:
        result = call_worker(WorkerRequest(
            protocol_version=1, request_id="expand", operation="expand-drawings",
            payload=ExpandDrawingsPayload(
                entities=[
                    entity if entity.drawing_path is None else entity.model_copy(
                        update={"drawing_path": Path(entity.drawing_path).as_posix()}
                    )
                    for entity in film.entities
                ],
                modules=graph.modules,
            ),
        ), runtime=runtime, output_dir=output, timeout_s=10)
        assert isinstance(result.payload, ExpandDrawingsResult)
        data["entities"] = result.payload.entities
    for source in data["sources"]:
        source["originalPath"] = graph.originals[source["id"]]
        source["snapshotPath"] = Path(source["snapshotPath"]).as_posix()
        source["imagePaths"] = [Path(path).as_posix() for path in source["imagePaths"]]
    for entity in data["entities"]:
        for field in ("assetPath", "drawingPath"):
            if field in entity:
                entity[field] = Path(entity[field]).as_posix()
    for segment in data["segments"]:
        if "recording" in segment:
            recording = segment["recording"]
            recording["audio"]["path"] = Path(recording["audio"]["path"]).as_posix()
            recording["anchors"]["provenance"]["path"] = Path(recording["anchors"]["provenance"]["path"]).as_posix()
    expanded = parse_film(canonical_json(data))
    _validate_source_ranges(expanded, {
        source.id: graph.files[Path(source.snapshot_path).as_posix()].raw for source in film.sources
    })
    return expanded


def verify_live_resources(project: Path, film: Film, graph: ResourceGraph) -> None:
    """Check the live bytes and resolutions without running another worker."""
    for resource in graph.files.values():
        path = resource.source
        root = project if path.is_relative_to(project) else Path(path.anchor)
        current = resource_path(root, path.relative_to(root))
        if _read_resource(current) != resource.raw:
            raise ValueError(f"Resource changed: {resource.ref.path}")

    for source in film.sources:
        original = canonical_original(project, Path(source.original_path))
        resource = graph.files[graph.originals[source.id]]
        if _read_resource(original) != resource.raw:
            raise ValueError(f"Original source changed: {source.id}")
        root = project if original.is_relative_to(project) else Path(original.anchor)
        for relative in markdown_image_paths(resource.raw):
            resource_path(root, relative, base=original.parent)
        snapshot = graph.files[Path(source.snapshot_path).as_posix()]
        for relative in markdown_image_paths(snapshot.raw):
            resource_path(project, relative, base=snapshot.source.parent)

    for importer, module in graph.modules.items():
        for specifier, target in module.dependencies.items():
            if _dependency(project, importer, specifier) != target:
                raise ValueError(f"Drawing dependency changed: {importer}: {specifier}")
