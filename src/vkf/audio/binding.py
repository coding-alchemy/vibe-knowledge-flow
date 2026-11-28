"""Compatibility entries for working with Film narration."""

from pathlib import Path
from typing import TYPE_CHECKING

from ..model.audio import NarrationBinding
from .models import AudioCandidate

if TYPE_CHECKING:
    from ..model.film import SpeechSegment
    from ..project.edit import Draft


def candidate_path(project: Path, candidate_id: str) -> Path:
    from ..project.audio import candidate_path as path
    return path(project, candidate_id)


def read_candidate(project: Path, candidate_id: str) -> AudioCandidate:
    from ..project.audio import read_candidate as read
    return read(project, candidate_id)


def validate_recording(segment: "SpeechSegment") -> NarrationBinding:
    from ..project.audio import validate_recording as validate
    return validate(segment)


def bind_candidates(project: Path, candidate_ids: list[str], expected: str) -> "Draft":
    from ..project.audio import bind_candidates as bind
    return bind(project, candidate_ids, expected)
