import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .errors import error
from .process import stop_process_group


def _probe(root: Path, command: list[str]) -> str:
    try:
        with subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, start_new_session=True) as process:
            try:
                stdout, stderr = process.communicate(timeout=20)
            except BaseException:
                stop_process_group(process)
                raise
            if process.returncode:
                stop_process_group(process)
                raise error("RUNTIME_ENVIRONMENT", command[0],
                                    stderr.strip() or f"Tool exited with status {process.returncode}")
        return stdout.strip().splitlines()[0]
    except (OSError, subprocess.TimeoutExpired, IndexError) as exc:
        raise error("RUNTIME_ENVIRONMENT", command[0], str(exc)) from exc


@dataclass(frozen=True)
class MediaTools:
    ffmpeg: Path
    ffprobe: Path

    @classmethod
    def resolve(cls) -> "MediaTools":
        def executable(name: str) -> Path:
            selected = os.environ.get(f"{name.upper()}_PATH") or shutil.which(name)
            path = Path(selected) if selected else Path("/opt/homebrew/bin") / name
            try:
                return path.resolve()
            except (OSError, RuntimeError) as exc:
                raise error("RUNTIME_ENVIRONMENT", path, str(exc)) from exc

        return cls(ffmpeg=executable("ffmpeg"), ffprobe=executable("ffprobe"))

    def versions(self) -> tuple[str, str]:
        def probe(path: Path, name: str) -> str:
            version = _probe(Path.cwd(), [str(path), "-version"])
            if not version.startswith(f"{name} version "):
                raise error("RUNTIME_ENVIRONMENT", path, f"Expected {name} version output")
            return version

        return probe(self.ffmpeg, "ffmpeg"), probe(self.ffprobe, "ffprobe")
