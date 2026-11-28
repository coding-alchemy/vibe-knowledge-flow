import os
from hashlib import sha256
from pathlib import Path

from ..model.common import ContractModel, VkfError
from ..model.film import Source
from ..sources.capture import (
    _capture_bundle, canonical_original as canonical_original, markdown_image_paths as markdown_image_paths,
)
from ..sources.verify import read_snapshot
from . import project_error, publish_directory
from .edit import _write_draft, read_draft
from .locking import project_lock


class ImportResult(ContractModel):
    source_id: str
    snapshot_path: str
    stale_unit_ids: list[str]
    draft_hash: str


def _original_location(project: Path, registered: str) -> Path | None:
    try:
        return canonical_original(project, Path(registered))
    except VkfError:
        return None


def _verify_registered_bundle(
    root: Path, registered: Source, source_path: Path, resources: dict[Path, bytes],
) -> None:
    snapshot = Path(registered.snapshot_path)
    raw = resources[source_path]
    images = {
        Path(os.path.normpath(snapshot.parent / os.path.relpath(path, source_path.parent))): contents
        for path, contents in resources.items() if path != source_path
    }
    try:
        actual = read_snapshot(root, registered)
    except VkfError as exc:
        raise project_error("RESOURCE_CORRUPT", exc.diagnostics[0].path,
                            "Cannot verify the registered source bundle") from exc
    if snapshot in images or actual != {snapshot: raw, **images}:
        raise project_error("RESOURCE_CORRUPT", snapshot, "Registered bundle does not match the imported source")


def import_markdown(project: Path, source: Path) -> ImportResult:
    with project_lock(project, "write"):
        draft = read_draft(project)
        root = project.resolve(strict=True)
        original = canonical_original(root, source.absolute())
        captured = _capture_bundle(original)
        source_path, bundle_hash = captured.source_path, captured.bundle_hash
        source_id, resources = captured.source_id, captured.resources
        raw = resources[source_path]
        locations = {item.id: _original_location(root, item.original_path) for item in draft.film.sources}
        versions = [item for item in draft.film.sources if locations[item.id] == original]
        registered = next((
            item for item in versions
            if item.id == source_id or item.id == "source-" + sha256((item.original_path + bundle_hash).encode()).hexdigest()
        ), None)
        if registered is not None:
            _verify_registered_bundle(root, registered, source_path, resources)
        else:
            # A move or migration can change provenance without changing the bundle or its ID.
            raw_hash = sha256(raw).hexdigest()
            for candidate in sorted(draft.film.sources, key=lambda item: locations[item.id] != original):
                location = locations[candidate.id]
                if candidate.sha256 != raw_hash or location is None or (location != original and location.exists()):
                    continue
                try:
                    _verify_registered_bundle(root, candidate, source_path, resources)
                except VkfError:
                    continue
                registered = candidate
                break
        stale = {item.id for item in versions if item is not registered}
        stale_units = [
            unit.id for unit in draft.film.units if any(ref.source_id in stale for ref in unit.source_refs)
        ]

        if registered is not None:
            imported = registered
        else:
            prefix = Path("sources") / bundle_hash
            imported = captured.snapshot(str(original))
            publish_directory(project, prefix, resources, "RESOURCE_CORRUPT")
            draft.film.sources.append(imported)
            draft = _write_draft(project, draft.film)
        return ImportResult(source_id=imported.id, snapshot_path=imported.snapshot_path,
                            stale_unit_ids=stale_units, draft_hash=draft.sha256)
