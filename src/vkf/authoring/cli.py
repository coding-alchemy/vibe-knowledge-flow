"""Validate and export independent creative drafts."""

import argparse
import sys
from pathlib import Path

from ..common.serialization import canonical_json
from ..model.common import VkfError
from .export import export_authoring
from .validate import validate_authoring


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vkf authoring", description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    validate = commands.add_parser("validate")
    export = commands.add_parser("export")
    for command in (validate, export):
        command.add_argument("file", type=Path)
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--audience-only", action="store_true")
    args = parser.parse_args(argv)
    if args.operation == "validate":
        diagnostics = validate_authoring(args.file)
        print(canonical_json([item.model_dump(by_alias=True, mode="json") for item in diagnostics]).decode())
        return int(bool(diagnostics))
    try:
        print(canonical_json([str(path) for path in export_authoring(args.file, args.output, args.audience_only)]).decode())
        return 0
    except VkfError as exc:
        for item in exc.diagnostics:
            print(f"{item.code} {item.path}: {item.message}", file=sys.stderr)
    except (OSError, ValueError) as exc:
        print(f"AUTHORING_IO: {exc}", file=sys.stderr)
    return 1
