import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from ..common.locking import _pid, lock_root, owner_claim, unshared_claim, write_lock
from . import bounded_path, project_error

_BUILD_HELD = "held"


@contextmanager
def _claim(directory: Path, parent_build_claim: str | None) -> Iterator[Path | None]:
    if parent_build_claim is None:
        with unshared_claim(directory) as claim:
            yield claim
        return
    with owner_claim(directory) as own:
        # The fresh launcher already acquired the lock and keeps its claim
        # while waiting. Establish the writer's claim before checking the
        # overlap so it can protect writes if the launcher later dies.
        parent_pid = _pid(parent_build_claim)
        if parent_pid is not None and parent_pid == os.getppid():
            parent = directory / parent_build_claim
            held = parent / _BUILD_HELD
            if (not parent.is_symlink() and held.is_file() and not held.is_symlink()
                    and parent_pid == os.getppid()):
                yield own
                return
        yield None
        return



@contextmanager
def project_lock(
    project: Path, kind: Literal["write", "build"], *, parent_build_claim: str | None = None,
) -> Iterator[Path | None]:
    if kind == "write":
        with write_lock(project):
            yield None
        return

    root = lock_root(project)
    cache = bounded_path(root, root / ".cache")
    directory = bounded_path(root, cache / "build-lock")
    with _claim(directory, parent_build_claim) as claim:
        if claim is None:
            message = ("Another build holds the project lock" if parent_build_claim is None
                       else "The fresh launcher no longer holds the project lock")
            raise project_error("BUILD_BUSY", directory, message)
        # A contender creates its directory before checking other claims.
        # Only a confirmed owner can delegate to its frozen child.
        (claim / _BUILD_HELD).touch(exist_ok=False)
        yield claim
