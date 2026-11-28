"""Compatibility entry for preparing narration in an existing Film project."""

from pathlib import Path

from .models import PrepareOptions, PrepareReport


def prepare_audio(project: Path, options: PrepareOptions) -> PrepareReport:
    from ..project.audio import prepare_audio as prepare
    return prepare(project, options)
