import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from ..config import config_path, read_private_config
from ..model.common import VkfError
from .assets import import_music
from .catalog import load_catalog, search_catalog
from .errors import music_error
from .models import MusicRequest
from .render import render_music


def resolve_catalog_path(explicit: Path | None, config: Path | None = None) -> Path:
    if explicit is not None:
        return explicit.expanduser().absolute()
    path = config_path(config)
    if config is None and not path.exists():
        raise music_error("MUSIC_CATALOG_MISSING", path, "Provide --catalog or configure bgm.catalogPath")
    try:
        section = read_private_config(path).get("bgm", {})
        if not isinstance(section, dict):
            raise ValueError
        value = section.get("catalogPath")
        if value is not None and (not isinstance(value, str) or not value.strip() or "\0" in value):
            raise ValueError
        if value is not None:
            return path.parent / Path(value).expanduser()
    except (OSError, ValueError, RuntimeError):
        raise music_error("MUSIC_CONFIG", path, "Invalid music configuration") from None
    raise music_error("MUSIC_CATALOG_MISSING", path, "Provide --catalog or configure bgm.catalogPath")


def add_music_arguments(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="music_command", required=True)
    search = commands.add_parser("search", help="Search a local catalog")
    search.add_argument("--query", required=True)
    search.add_argument("--catalog", type=Path)
    search.add_argument("--config", type=Path)
    adopt = commands.add_parser("import", help="Normalize and store an audio file with evidence")
    adopt.add_argument("--file", type=Path, required=True)
    adopt.add_argument("--metadata", type=Path, required=True)
    adopt.add_argument("--asset-root", type=Path, required=True)
    adopt.add_argument("--ffmpeg", type=Path)
    adopt.add_argument("--ffprobe", type=Path)
    render = commands.add_parser("render", help="Prepare a stereo music bed")
    render.add_argument("--request", type=Path, required=True)
    render.add_argument("--asset-root", type=Path, required=True)
    render.add_argument("--output", type=Path, required=True)


def _media_tool(name: str, explicit: Path | None) -> Path:
    selected = os.environ.get(f"{name.upper()}_PATH") or shutil.which(name) or f"/opt/homebrew/bin/{name}"
    return (explicit if explicit is not None else Path(selected)).expanduser().resolve()


def run_music_command(args: argparse.Namespace) -> int:
    if args.music_command == "import":
        asset = import_music(args.file, args.metadata, args.asset_root, ffmpeg=_media_tool("ffmpeg", args.ffmpeg),
                             ffprobe=_media_tool("ffprobe", args.ffprobe))
        print(asset.model_dump_json(by_alias=True))
        return 0
    if args.music_command == "render":
        try:
            request = MusicRequest.model_validate_json(args.request.read_bytes(), by_alias=True, by_name=False)
        except (OSError, ValueError) as exc:
            raise music_error("MUSIC_REQUEST", args.request, str(exc)) from exc
        print(render_music(request, args.asset_root, args.output).model_dump_json(by_alias=True))
        return 0
    catalog = load_catalog(resolve_catalog_path(args.catalog, args.config))
    results = search_catalog(catalog, args.query)
    print(json.dumps([track.model_dump(mode="json", by_alias=True) for track in results], ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vkf.music")
    add_music_arguments(parser)
    try:
        return run_music_command(parser.parse_args(argv))
    except VkfError as exc:
        for diagnostic in exc.diagnostics:
            print(diagnostic.model_dump_json(by_alias=True), file=sys.stderr)
        return 1
