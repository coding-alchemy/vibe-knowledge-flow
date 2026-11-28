import json
import os
import re
from hashlib import sha256
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

from ..common.errors import error as project_error
from ..common.files import bounded_path, publish_directory, resource_path
from ..common.locking import write_lock
from ..common.serialization import asset_ref
from ..model.film import Source
from .models import SourceBundle
from .ranges import source_contents

_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
_INVALID_PATH_CHAR = re.compile(r"[\\\x00-\x1f]")


def markdown_image_paths(raw: bytes) -> list[Path]:
    markdown = MarkdownIt("commonmark")
    # The parser's default rendering filter drops some links (such as file:).
    # Here they must remain visible so import can reject them explicitly.
    markdown.validateLink = lambda url: True  # type: ignore[method-assign]
    paths: dict[Path, None] = {}
    for node in SyntaxTreeNode(markdown.parse(source_contents(raw))).walk():
        if node.type != "image":
            continue
        url = str(node.attrs["src"])
        if _SCHEME.match(url) or url.startswith("//"):
            raise project_error("RESOURCE_PENDING", url, "Supply this image locally before importing")
        try:
            relative = unquote(re.split(r"[?#]", url, maxsplit=1)[0], errors="strict")
        except UnicodeDecodeError as exc:
            raise project_error("RESOURCE_PATH", url, "Image path has invalid percent encoding") from exc
        if not relative or Path(relative).is_absolute() or _INVALID_PATH_CHAR.search(relative):
            raise project_error("RESOURCE_PATH", url, "Images must use relative paths")
        paths[Path(relative)] = None
    return list(paths)


def canonical_original(project: Path, authored: Path) -> Path:
    if not authored.is_absolute():
        return resource_path(project, authored)
    if authored.is_relative_to(project):
        return resource_path(project, authored.relative_to(project))

    # Accept the verified macOS system aliases used by tempfile and shells.
    # Other path components, including any inside the project, remain strict.
    for alias in (Path("/tmp"), Path("/var")):
        target = Path("/private") / alias.name
        if authored.is_relative_to(alias) and alias.is_symlink() and alias.resolve() == target:
            authored = target / authored.relative_to(alias)
            break
    if authored.is_relative_to(project):
        return resource_path(project, authored.relative_to(project))
    anchor = Path(authored.anchor)
    return resource_path(anchor, authored.relative_to(anchor))


def _read_resource(path: Path) -> bytes:
    try:
        if path.is_file():
            return path.read_bytes()
    except OSError as exc:
        raise project_error("RESOURCE_MISSING", path, "Cannot read resource") from exc
    raise project_error("RESOURCE_MISSING", path, "Resource is not a readable file")


@dataclass(frozen=True)
class _Capture:
    base: Path
    source_path: Path
    bundle_hash: str
    source_id: str
    resources: dict[Path, bytes]

    def snapshot(self, original_path: str | None = None) -> Source:
        prefix = Path("sources") / self.bundle_hash
        snapshot = (prefix / self.source_path).as_posix()
        return Source(id=self.source_id, original_path=original_path or snapshot, snapshot_path=snapshot,
                      sha256=sha256(self.resources[self.source_path]).hexdigest(),
                      image_paths=[(prefix / path).as_posix() for path in self.resources if path != self.source_path])


def _capture_bundle(original: Path, *, root: Path | None = None) -> _Capture:
    raw = _read_resource(original)
    relatives = markdown_image_paths(raw)
    images = list(dict.fromkeys(Path(os.path.abspath(original.parent / relative)) for relative in relatives))
    base = Path(os.path.commonpath([original.parent, *(path.parent for path in images)]))
    for relative in relatives:
        resource_path(base if root is None else root, relative, base=original.parent)
    source_path = original.relative_to(base)
    if _INVALID_PATH_CHAR.search(source_path.as_posix()):
        raise project_error("RESOURCE_PATH", original, "Source path cannot be represented in the bundle")
    resources = {source_path: raw}
    for image in images:
        resources[image.relative_to(base)] = _read_resource(bounded_path(base, image))

    digest = bundle_digest(resources)
    source_id = "source-" + sha256((str(original) + digest).encode()).hexdigest()
    return _Capture(base, source_path, digest, source_id, resources)


def _bundle_manifest(resources: dict[Path, bytes], *, sort_paths: bool = True) -> bytes:
    paths = sorted(resources, key=Path.as_posix) if sort_paths else resources
    manifest = [
        {"path": path.as_posix(), "sha256": sha256(resources[path]).hexdigest()}
        for path in paths
    ]
    return json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode()


def bundle_digest(resources: dict[Path, bytes]) -> str:
    return sha256(_bundle_manifest(resources)).hexdigest()


def capture_markdown(source: Path, task_dir: Path) -> SourceBundle:
    original = canonical_original(Path.cwd(), source.absolute())
    captured = _capture_bundle(original)
    task_dir.mkdir(parents=True, exist_ok=True)
    root = task_dir.resolve(strict=True)
    prefix = Path("sources") / captured.bundle_hash
    snapshot = captured.snapshot()
    if captured != _capture_bundle(original):
        raise project_error("INPUT_CHANGED", original, "Source changed while capturing")
    with write_lock(root):
        publish_directory(root, prefix, captured.resources, "RESOURCE_CORRUPT")
    return SourceBundle(
        sources=[snapshot], origins={snapshot.id: str(original)},
        files=[asset_ref((prefix / path).as_posix(), raw) for path, raw in sorted(captured.resources.items())],
    )
