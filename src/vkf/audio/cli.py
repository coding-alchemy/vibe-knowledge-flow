"""Compatibility entry for the Film project's audio commands."""

from __future__ import annotations

import argparse


def register_audio_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    from ..project.audio_cli import register_audio_commands as register
    register(commands)


def run_audio_command(args: argparse.Namespace) -> int:
    from ..project.audio_cli import run_audio_command as run
    return run(args)
