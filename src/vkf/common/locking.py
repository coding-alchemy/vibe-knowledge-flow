import os
import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from errno import EINVAL
from pathlib import Path
from random import uniform
from time import monotonic, sleep
from uuid import uuid4

from .errors import error
from .files import bounded_path

_OWNER = re.compile(r"([0-9]{1,10})\.[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
_WRITE_PREFIX = "vkf-write-owner."


def _pid(owner: str) -> int | None:
    match = _OWNER.fullmatch(owner)
    if match is not None and 1 <= (pid := int(match[1])) <= 2**31 - 1:
        return pid
    return None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@contextmanager
def owner_claim(directory: Path) -> Iterator[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    own = directory / f"{os.getpid()}.{uuid4()}"
    own.mkdir()
    try:
        yield own
    finally:
        shutil.rmtree(own)


@contextmanager
def unshared_claim(directory: Path) -> Iterator[Path | None]:
    # A peer's unique claim remains safe to remove after its PID exits.
    with owner_claim(directory) as own:
        with os.scandir(directory) as entries:
            for other in entries:
                if other.name == own.name:
                    continue
                pid = _pid(other.name)
                if pid is None:
                    yield None
                    return
                if not other.is_dir(follow_symlinks=False):
                    if not os.path.lexists(other.path):
                        continue
                    yield None
                    return
                if _alive(pid):
                    yield None
                    return
                try:
                    shutil.rmtree(other.path)
                except FileNotFoundError:
                    pass
        yield own


def _write_owner(lock: Path) -> str | None:
    try:
        return os.readlink(lock)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno != EINVAL:
            raise
        return ""  # Existing legacy directory or an unrecognized file.


def _acquire_write_lock(lock: Path, owner: str) -> bool:
    existing = _write_owner(lock)
    if existing is not None:
        pid = _pid(existing[len(_WRITE_PREFIX):]) if existing.startswith(_WRITE_PREFIX) else None
        if pid is None or _alive(pid):
            return False
        lock.unlink()
    try:
        lock.symlink_to(owner)
    except FileExistsError:
        return False
    return True


def lock_root(project: Path) -> Path:
    try:
        return project.resolve(strict=True)
    except RuntimeError as exc:  # Python 3.12 raises RuntimeError on a symlink loop.
        raise error("RESOURCE_PATH", project, "Cannot resolve project path") from exc


@contextmanager
def write_lock(root: Path) -> Iterator[None]:
    root = lock_root(root)
    cache = bounded_path(root, root / ".cache")
    directory = bounded_path(root, cache / "write-claims")
    lock = cache / "write.lock"
    deadline = monotonic() + 2
    while True:
        with unshared_claim(directory) as claim:
            if claim is not None:
                owner = _WRITE_PREFIX + claim.name
                if _acquire_write_lock(lock, owner):
                    try:
                        yield None
                    finally:
                        if _write_owner(lock) == owner:
                            lock.unlink()
                    return
        if monotonic() >= deadline:
            raise error("PROJECT_LOCKED", lock, "Another project write is active; retry after it finishes")
        sleep(uniform(0.01, 0.015))
