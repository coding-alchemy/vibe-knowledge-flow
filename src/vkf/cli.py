"""Route commands without loading unrelated creative or production modules."""

import argparse
import sys
from pathlib import Path


_PROJECT_COMMANDS = (
    "capabilities", "audio", "migrate", "init", "import", "save", "validate", "storyboard",
    "timeline", "render", "resume", "export", "select-export", "status", "review", "preview",
)
_INDEPENDENT_COMMANDS = ("music", "speech", "sources", "authoring", "materialize")


def _publish_timeline(project: Path) -> dict[str, str | int]:
    from .project.timeline import compile_project
    return compile_project(project)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        if args[0] in _PROJECT_COMMANDS:
            from .project.cli import main as run_project
            return run_project(args)
        if args[0] == "music":
            from .music.cli import main as run_music
            return run_music(args[1:])
        if args[0] == "speech":
            from .audio.standalone_cli import main as run_speech
            return run_speech(args[1:])
        if args[0] == "sources":
            from .sources.cli import main as run_sources
            return run_sources(args[1:])
        if args[0] == "authoring":
            from .authoring.cli import main as run_authoring
            return run_authoring(args[1:])
        if args[0] == "materialize":
            from .project.materialize_cli import main as run_materialize
            return run_materialize(args[1:])
    parser = argparse.ArgumentParser(prog="vkf", description=__doc__)
    parser.add_argument("command", choices=(*_INDEPENDENT_COMMANDS, *_PROJECT_COMMANDS))
    parser.parse_args(args)
    return 2
