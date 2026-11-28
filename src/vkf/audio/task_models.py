from pathlib import Path
from typing import Literal

from pydantic import model_validator

from ..model.audio import Phrase, SpeechRequest, SpeechResult
from ..model.common import AssetRef, ContractModel, Diagnostic, Id, Omittable
from .models import JobRecord, VoicePreset


class SpokenPhrase(ContractModel):
    id: Id
    speech_text: str

    @model_validator(mode="after")
    def check_text(self) -> "SpokenPhrase":
        if not self.speech_text.strip():
            raise ValueError("Spoken text must not be blank")
        return self


class SpeechTaskRequest(ContractModel):
    request_id: Id
    language: Id
    phrases: list[SpokenPhrase]

    @model_validator(mode="after")
    def check_phrases(self) -> "SpeechTaskRequest":
        if not self.phrases or len({phrase.id for phrase in self.phrases}) != len(self.phrases):
            raise ValueError("Specify nonempty phrases with unique IDs")
        return self

    def speech_request(self) -> SpeechRequest:
        return SpeechRequest(segment_id=self.request_id, language=self.language, phrases=[
            Phrase(id=phrase.id, display_text=phrase.speech_text, speech_text=phrase.speech_text, critical=False)
            for phrase in self.phrases
        ])


class SpeechOptions(ContractModel):
    preset_path: Path | None = None
    audio_file: Path | None = None
    candidate_id: Id | None = None
    config_path: Path | None = None
    aligner_id: Id | None = None
    evidence_file: Path | None = None
    retry_unknown_job_id: Id | None = None
    regenerate: bool = False

    @model_validator(mode="after")
    def check_inputs(self) -> "SpeechOptions":
        if sum(item is not None for item in (self.preset_path, self.audio_file, self.candidate_id)) != 1:
            raise ValueError("Specify exactly one preset, audio file, or candidate")
        if self.evidence_file is not None and (self.aligner_id is not None or self.preset_path is not None):
            raise ValueError("Import evidence against an existing file or candidate without an aligner")
        if self.regenerate and (self.preset_path is None or self.retry_unknown_job_id is not None):
            raise ValueError("Regenerate requires a preset and excludes retry-unknown")
        return self


class SpeechCandidate(ContractModel):
    schema_version: Literal[1] = 1
    candidate_id: Id
    request: SpeechTaskRequest
    preset: Omittable[VoicePreset] = None
    job_ids: list[Id]
    alignment_job_id: Omittable[Id] = None
    result: SpeechResult
    files: list[AssetRef]
    diagnostics: list[Diagnostic]


class SpeechReport(ContractModel):
    candidate_id: Id | None
    jobs: list[JobRecord]
    audio_ready: bool
    timing_ready: bool
    diagnostics: list[Diagnostic]
