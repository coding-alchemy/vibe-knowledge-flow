"""Capture local Markdown and its images as a reusable source bundle."""

import argparse
import sys
from pathlib import Path

from ..common.files import atomic_write
from ..common.serialization import model_bytes
from ..model.common import VkfError
from .capture import capture_markdown


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vkf sources", description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    capture = sub.add_parser("capture")
    capture.add_argument("source", type=Path)
    capture.add_argument("--task-dir", type=Path, required=True)
    capture.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        bundle = capture_markdown(args.source, args.task_dir)
        raw = model_bytes(bundle) + b"\n"
        if args.output is None:
            print(raw.decode(), end="")
        else:
            output = args.output.absolute()
            root = args.task_dir.resolve(strict=True)
            if (output.is_symlink() or output.exists()
                    or output.resolve().is_relative_to(root / "sources")):
                raise ValueError("Choose a new output file outside the source snapshot tree")
            atomic_write(output, raw)
        return 0
    except VkfError as exc:
        for diagnostic in exc.diagnostics:
            print(f"{diagnostic.code} {diagnostic.path}: {diagnostic.message}", file=sys.stderr)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"SOURCE_CAPTURE_INVALID: {exc}", file=sys.stderr)
    return 1
