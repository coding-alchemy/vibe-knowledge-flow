"""Verify source snapshot bytes and their relative image closure."""

import re
import subprocess
from hashlib import sha256
from pathlib import Path

from ..common.errors import error
from ..common.files import resource_path
from ..model.common import AssetRef
from ..model.film import Source
from .capture import _bundle_manifest, _read_resource, markdown_image_paths


def _snapshot_images(root: Path, source: Source, snapshot: Path, raw: bytes) -> set[Path]:
    expected = {resource_path(root, relative, base=snapshot.parent).relative_to(root)
                for relative in markdown_image_paths(raw)}
    registered = {Path(path) for path in source.image_paths}
    if (expected != registered or len(source.image_paths) != len(registered)
            or snapshot.relative_to(root) in expected):
        raise error("RESOURCE_MISSING", source.snapshot_path, "Source images differ from the registered closure")
    return expected


def _bundle_prefix(snapshot: Path) -> Path | None:
    parts = snapshot.parts
    offset = 0
    while offset < len(parts) and parts[offset] == "portable-assets":
        offset += 1
    if len(parts) > offset + 2 and parts[offset] == "sources" and re.fullmatch("[a-f0-9]{64}", parts[offset + 1]):
        return Path(*parts[:offset + 2])
    return None


def _matches_bundle(tree: dict[Path, bytes], expected: str) -> bool:
    if sha256(_bundle_manifest(tree)).hexdigest() == expected:
        return True
    if len(tree) < 2:
        return False
    # v1 used a stable sort over Markdown followed by images in registration order.
    # Try its supported collations independently of the current system locale.
    try:
        result = subprocess.run(["node", "-e", """
const {createHash} = require('node:crypto');
const {readFileSync} = require('node:fs');
const files = JSON.parse(readFileSync(0, 'utf8'));
for (const locale of ['en-US', 'zh-CN']) {
    const ordered = files.toSorted((a, b) => a.path.localeCompare(b.path, locale));
    console.log(createHash('sha256').update(JSON.stringify(ordered)).digest('hex'));
}
"""], input=_bundle_manifest(tree, sort_paths=False), capture_output=True, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return expected.encode() in result.stdout.splitlines()


def read_snapshot(root: Path, source: Source) -> dict[Path, bytes]:
    """Read the registered files and check the digest of content-addressed snapshots."""
    relative = Path(source.snapshot_path)
    snapshot = resource_path(root, relative)
    raw = _read_resource(snapshot)
    if sha256(raw).hexdigest() != source.sha256:
        raise error("SOURCE_SNAPSHOT_HASH_MISMATCH", source.snapshot_path, "Snapshot hash differs from the Film")
    files = {relative: raw}
    _snapshot_images(root, source, snapshot, raw)
    for path in map(Path, source.image_paths):
        files[path] = _read_resource(resource_path(root, path))

    prefix = _bundle_prefix(relative)
    if prefix is not None and (not all(path.is_relative_to(prefix) for path in files)
                               or not _matches_bundle({path.relative_to(prefix): raw for path, raw in files.items()},
                                                      prefix.name)):
        raise error("RESOURCE_CORRUPT", prefix, "Source bundle hash differs from its directory")
    return files


def snapshot_bytes(root: Path, source: Source, files: dict[str, AssetRef]) -> bytes:
    snapshot = resource_path(root, Path(source.snapshot_path))
    ref = files.get(source.snapshot_path)
    if ref is None or ref.sha256 != source.sha256:
        raise error("SOURCE_SNAPSHOT_HASH_MISMATCH", source.snapshot_path, "Snapshot is missing from the source files")
    raw = snapshot.read_bytes()
    if sha256(raw).hexdigest() != source.sha256:
        raise error("SOURCE_SNAPSHOT_HASH_MISMATCH", source.snapshot_path, "Snapshot bytes differ")
    expected = _snapshot_images(root, source, snapshot, raw)
    if any(path.as_posix() not in files for path in expected):
        raise error("RESOURCE_MISSING", source.snapshot_path, "Source images differ from the registered closure")
    return raw
