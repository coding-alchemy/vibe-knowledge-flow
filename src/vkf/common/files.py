from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .errors import error


def bounded_path(root: Path, path: Path) -> Path:
    """Check the filesystem target and retain the authored path."""
    try:
        inside = path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError) as exc:
        raise error("RESOURCE_PATH", path, "Cannot resolve resource path") from exc
    if not inside:
        raise error("RESOURCE_PATH", path, f"Resource must stay inside {root}")
    return path


def resource_path(root: Path, relative: Path, *, base: Path | None = None) -> Path:
    """Resolve authored relative paths without skipping symlink checks before '..'."""
    if relative.is_absolute():
        raise error("RESOURCE_PATH", relative, "Resource must stay inside its root")
    path = root if base is None else base
    for part in relative.parts:
        if part == "..":
            if path == root:
                raise error("RESOURCE_PATH", relative, "Resource leaves its root")
            path = path.parent
        else:
            path /= part
            if path.is_symlink():
                raise error("RESOURCE_PATH", path, "Resource path cannot contain a symbolic link")
    return path


def _publication_path(root: Path, relative: Path, conflict_code: str) -> Path:
    if relative.is_absolute() or ".." in relative.parts:
        raise error("RESOURCE_PATH", relative, f"Published path must stay inside {root}")
    target = root
    for part in relative.parts:
        target /= part
        if target.is_symlink():
            raise error(conflict_code, target, "Published path cannot contain a symbolic link")
    return target


def verify_published_files(directory: Path, files: dict[Path, bytes], conflict_code: str) -> None:
    """Verify files beneath a previously checked directory."""
    for relative, raw in files.items():
        target = _publication_path(directory, relative, conflict_code)
        if not target.is_file() or target.read_bytes() != raw:
            raise error(conflict_code, target, "Published file differs from its expected bytes")


def publish_directory(
    project: Path, destination: Path, files: dict[Path, bytes], conflict_code: str,
) -> None:
    """Publish a complete immutable directory while the caller holds the write lock."""
    directory = _publication_path(project.resolve(strict=True), destination, conflict_code)
    if directory.exists():
        verify_published_files(directory, files, conflict_code)
        return

    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent, prefix=".staging-") as temporary:
        staged = Path(temporary) / "contents"
        for relative, raw in files.items():
            target = _publication_path(staged, relative, conflict_code)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        staged.rename(directory)


def atomic_write(path: Path, raw: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4()}.tmp")
    stream = temporary.open("xb")
    try:
        with stream:
            stream.write(raw)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
