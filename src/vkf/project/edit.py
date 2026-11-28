import json
from hashlib import sha256
from pathlib import Path

from ..common.files import atomic_write as atomic_write
from ..model.common import ContractModel
from ..model.film import Film, Settings, Subtitles, parse_film
from ..themes import load_theme
from . import bounded_path, project_error
from .locking import project_lock

_FONT_DIRECTORY = Path("assets/fonts")


class Draft(ContractModel):
    film: Film
    bytes: bytes
    sha256: str


def read_draft(project: Path) -> Draft:
    raw = bounded_path(project, project / "film.json").read_bytes()
    return Draft(film=parse_film(raw), bytes=raw, sha256=sha256(raw).hexdigest())


def _write_draft(project: Path, candidate: Film | bytes) -> Draft:
    """Validate and replace a working draft while its caller holds the write lock."""
    film = parse_film(candidate) if isinstance(candidate, bytes) else candidate
    data = film.model_dump(by_alias=True, warnings=False)
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8", errors="backslashreplace")
    if isinstance(candidate, Film):
        film = parse_film(raw)
    draft = Draft(film=film, bytes=raw, sha256=sha256(raw).hexdigest())
    atomic_write(bounded_path(project, project / "film.json"), raw)
    return draft


def save_draft(project: Path, expected: str, candidate: Film | bytes) -> Draft:
    with project_lock(project, "write"):
        if read_draft(project).sha256 != expected:
            raise project_error("DRAFT_CONFLICT", "film.json", "Draft changed; reload before saving")
        return _write_draft(project, candidate)


def init_project(project: Path) -> Draft:
    project.mkdir(parents=True, exist_ok=True)
    with project_lock(project, "write"):
        path = project / "film.json"
        if path.exists() or path.is_symlink():
            raise project_error("PROJECT_EXISTS", path, "Project already contains a Film")
        bundled = Path(__file__).resolve().parents[3]
        fonts = bounded_path(project, project / _FONT_DIRECTORY)
        fonts.mkdir(parents=True, exist_ok=True)
        resources = dict.fromkeys(
            path for theme in ("warm-paper", "clear-diagram") for path in load_theme(theme).resource_paths
        )
        for resource in resources:
            raw = (bundled / resource).read_bytes()
            destination = bounded_path(project, project / resource)
            if destination.exists():
                if destination.read_bytes() != raw:
                    raise project_error("RESOURCE_CORRUPT", destination, "Existing file differs from the bundled font resource")
            else:
                atomic_write(destination, raw)

        return _write_draft(project, Film(
            schema_version=2, project_id=project.resolve().name,
            settings=Settings(width=1920, height=1080, fps=30, language="zh-CN",
                              theme_id="warm-paper", subtitles=Subtitles(burn_in=True), show_sources=True),
            sources=[], units=[], segments=[], entities=[], shots=[], actions=[], tracks=[],
        ))
