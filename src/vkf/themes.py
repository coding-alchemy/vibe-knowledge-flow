from pathlib import Path
from typing import get_args

from pydantic import ValidationError

from .model.common import ContractModel, PositiveCount, ResourcePath
from .model.film import ThemeId
from .project import project_error

_ASSETS = Path(__file__).resolve().parents[2] / "assets"
THEMES: tuple[ThemeId, ...] = get_args(ThemeId)


class ThemeColors(ContractModel):
    text: str
    muted: str
    panel: str
    accent: str
    clue: str


class MotionDefaults(ContractModel):
    x: PositiveCount
    y: PositiveCount
    width: PositiveCount
    height: PositiveCount
    scale: PositiveCount
    rotation: PositiveCount
    opacity: PositiveCount


class Theme(ContractModel):
    id: ThemeId
    colors: ThemeColors
    font_paths: list[ResourcePath]
    line_width: PositiveCount
    spacing: PositiveCount
    background: str
    texture_seed: PositiveCount
    motion_defaults: MotionDefaults
    resource_paths: list[ResourcePath]


def load_theme(theme_id: str, background: str | None = None, *, assets: Path = _ASSETS) -> Theme:
    if theme_id not in THEMES:
        raise project_error("THEME_UNKNOWN", "/settings/themeId", f"Unknown theme: {theme_id}")
    path = assets / "themes" / f"{theme_id}.json"
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise project_error("THEME_INVALID", path, "Cannot load bundled theme") from exc
    return parse_theme(raw, theme_id, path, background)


def parse_theme(raw: bytes, theme_id: str, path: Path, background: str | None = None) -> Theme:
    try:
        theme = Theme.model_validate_json(raw, by_alias=True, by_name=False)
    except ValidationError as exc:
        raise project_error("THEME_INVALID", path, "Cannot load bundled theme") from exc
    if theme.id != theme_id:
        raise project_error("THEME_INVALID", path, "Bundled theme ID differs from its filename")
    return theme if background is None else theme.model_copy(update={"background": background})
