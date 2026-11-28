"""Copy verified source, visual or music resources into a project."""

import argparse
import sys
from pathlib import Path

from ..authoring.models import VISUAL
from ..common.serialization import model_bytes
from ..model.common import ContractModel, VkfError
from ..music.models import MusicAsset
from ..sources.models import SourceBundle
from .materialize import materialize_music, materialize_sources, materialize_visual


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vkf materialize", description=__doc__)
    sub = parser.add_subparsers(dest="kind", required=True)
    for kind in ("sources", "visual", "music"):
        command = sub.add_parser(kind)
        command.add_argument("project", type=Path)
        command.add_argument("--task-dir", type=Path, required=True)
        command.add_argument("--from", dest="file", type=Path, required=True)
    args = parser.parse_args(argv)
    result: ContractModel
    try:
        raw = args.file.read_bytes()
        if args.kind == "sources":
            bundle = SourceBundle.model_validate_json(raw, by_alias=True, by_name=False)
            result = materialize_sources(args.project, args.task_dir, bundle)
        elif args.kind == "visual":
            visual = VISUAL.validate_json(raw, by_alias=True, by_name=False)
            result = materialize_visual(args.project, args.task_dir, visual)
        else:
            music = MusicAsset.model_validate_json(raw, by_alias=True, by_name=False)
            result = materialize_music(args.project, args.task_dir, music)
        print(model_bytes(result).decode())
        return 0
    except VkfError as exc:
        for diagnostic in exc.diagnostics:
            print(f"{diagnostic.code} {diagnostic.path}: {diagnostic.message}", file=sys.stderr)
    except (OSError, ValueError):
        print("MATERIALIZE_INVALID Cannot read or validate the task result", file=sys.stderr)
    return 1
