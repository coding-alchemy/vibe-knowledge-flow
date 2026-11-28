from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, PrivateAttr, model_validator

from ..common.serialization import canonical_json
from ..model.audio import AnchorEvidence, AudioAsset, Phrase, PhraseAnchor, SpeechRequest, SpeechResult
from ..model.common import AssetRef, ContractModel, Count, Diagnostic, Id, JsonData, Omittable, Positive, PositiveCount, ResourcePath, Sha256
from ..common.errors import error as project_error


class VoicePreset(ContractModel):
    schema_version: Literal[1] = 1
    provider_id: Id
    model: Id
    voice: Id
    language: Id
    provider_options: dict[str, JsonData]


class PhraseSpan(ContractModel):
    phrase_id: Id
    start: Count
    end: Count


class SpeechText(ContractModel):
    text: str
    spans: list[PhraseSpan]


class NormalizedAudio(ContractModel):
    audio: AudioAsset
    diagnostics: list[Diagnostic]


def speech_text(phrases: list[Phrase]) -> SpeechText:
    if not phrases:
        raise project_error("SPEECH_TEXT_EMPTY", "/phrases", "At least one spoken phrase is required")
    parts: list[str] = []
    spans: list[PhraseSpan] = []
    start = 0
    for index, phrase in enumerate(phrases):
        if not phrase.speech_text.strip():
            raise project_error("SPEECH_TEXT_EMPTY", f"/phrases/{index}/speechText", "Spoken text must not be blank")
        end = start + len(phrase.speech_text)
        spans.append(PhraseSpan(phrase_id=phrase.id, start=start, end=end))
        parts.append(phrase.speech_text)
        start = end + 1
    return SpeechText(text="\n".join(parts), spans=spans)


def phrase_fingerprint(phrases: list[Phrase]) -> str:
    return sha256(canonical_json([{
        "id": phrase.id,
        "displayText": phrase.display_text,
        "speechText": phrase.speech_text,
        "critical": phrase.critical,
    } for phrase in phrases])).hexdigest()


class AdapterConfig(ContractModel):
    _config_path: Path | None = PrivateAttr(default=None)
    provider_id: Id
    command: Annotated[list[Id], Field(min_length=1)]
    cwd: Path
    timeout_seconds: Positive
    credential_env: list[Id]
    endpoint: Id


class ProviderDescription(ContractModel):
    provider_id: Id
    implementation_id: Id
    model: Id
    model_version: Omittable[Id] = None
    languages: list[Id]
    voices: list[Id]
    parameters: list[Id]
    max_characters: PositiveCount
    timing: Literal["none", "provider"]


class PluginRequest(ContractModel):
    audio_protocol_version: Literal[1] = 1
    request_id: Id
    operation: Literal["describe", "synthesize"]
    preset: VoicePreset
    endpoint: Id
    output_dir: Id
    result_path: Id
    text: Omittable[Id] = None
    request_fingerprint: Omittable[Sha256] = None

    @model_validator(mode="after")
    def check_operation(self) -> "PluginRequest":
        expected = self.operation == "synthesize"
        if (self.text is not None) != expected or (self.request_fingerprint is not None) != expected:
            raise ValueError("Text and fingerprint are required exactly for synthesize")
        return self


type AdapterError = Literal["unsupported", "authentication", "not-submitted", "failed", "unknown", "invalid"]


class PluginResult(ContractModel):
    audio_protocol_version: Literal[1]
    request_id: Id
    operation: Literal["describe", "synthesize"]
    ok: bool
    request_fingerprint: Omittable[Sha256] = None
    description: Omittable[ProviderDescription] = None
    audio_file: Omittable[ResourcePath] = None
    timing_file: Omittable[ResourcePath] = None
    provenance: dict[str, JsonData] = Field(default_factory=dict)
    error: Omittable[AdapterError] = None

    @model_validator(mode="after")
    def check_operation(self) -> "PluginResult":
        if (self.request_fingerprint is not None) != (self.operation == "synthesize"):
            raise ValueError("Result fingerprint must match operation")
        if self.ok:
            if self.error is not None or (self.description is not None) != (self.operation == "describe"):
                raise ValueError("Unexpected description or error")
            if (self.audio_file is not None) != (self.operation == "synthesize"):
                raise ValueError("Missing or unexpected audio")
            if self.timing_file is not None and self.audio_file is None:
                raise ValueError("Timing requires audio")
        elif (self.error is None or self.description is not None
              or self.audio_file is not None or self.timing_file is not None):
            raise ValueError("Invalid failed result")
        return self


class GeneratedAudio(ContractModel):
    request_fingerprint: Sha256
    audio_path: Path
    timing_path: Omittable[Path] = None
    provenance: dict[str, JsonData]


class TimingSpan(ContractModel):
    text_start: Count
    text_end: Count
    start: Annotated[str, Field(pattern=r"^-?[0-9]+(?:\.[0-9]+)?$", max_length=48)]
    end: Annotated[str, Field(pattern=r"^-?[0-9]+(?:\.[0-9]+)?$", max_length=48)]


class TimingResult(ContractModel):
    audio_protocol_version: Literal[1]
    request_id: Id
    audio_sha256: Sha256
    text: str
    unit: Literal["seconds", "samples"]
    sample_rate: PositiveCount
    origin_offset: Annotated[str, Field(pattern=r"^-?[0-9]+(?:\.[0-9]+)?$", max_length=48)] = "0"
    spans: list[TimingSpan]
    tool: Id
    raw_evidence: Omittable[AssetRef] = None


class AlignmentRequest(ContractModel):
    audio_protocol_version: Literal[1] = 1
    operation: Literal["align"] = "align"
    request_id: Id
    audio_path: Id
    audio_sha256: Sha256
    text: str
    spans: list[PhraseSpan]
    output_dir: Id
    result_path: Id
    endpoint: Id


class EvidenceDocument(ContractModel):
    schema_version: Literal[1] = 1
    method: Literal["provider", "forced", "manual"]
    tool: Id
    audio_sha256: Sha256
    phrase_content_sha256: Sha256
    items: list[PhraseAnchor]
    dependencies: list[AssetRef]


class AudioConfig(ContractModel):
    adapters: list[AdapterConfig]
    aligners: list[AdapterConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_ids(self) -> "AudioConfig":
        for configs in (self.adapters, self.aligners):
            if len({item.provider_id for item in configs}) != len(configs):
                raise ValueError("Duplicate configured adapter ID")
        return self


type JobState = Literal["reserved", "running", "succeeded", "failed", "unknown"]


class AudioJobResult(ContractModel):
    audio: AudioAsset
    original: Omittable[AssetRef] = None
    timing: Omittable[AssetRef] = None
    evidence: Omittable[AnchorEvidence] = None
    provenance: dict[str, JsonData] = Field(default_factory=dict)
    diagnostics: list[Diagnostic] = Field(default_factory=list)


class JobRecord(ContractModel):
    job_id: Id
    operation: Literal["generate", "align", "import"]
    request_key: Sha256
    attempt_id: Id
    state: JobState
    owner_pid: PositiveCount
    created_at: Id
    request: AssetRef
    result: Omittable[AudioJobResult] = None
    diagnostics: list[Diagnostic] = Field(default_factory=list)


class AudioCandidate(ContractModel):
    candidate_id: Id
    job_id: Id
    alignment_job_id: Omittable[Id] = None
    draft_hash: Sha256
    request: SpeechRequest
    preset: Omittable[VoicePreset] = None
    result: SpeechResult
    diagnostics: list[Diagnostic]


class PrepareOptions(ContractModel):
    segment_ids: Annotated[list[Id], Field(min_length=1)]
    preset_path: ResourcePath | None = None
    audio_file: Path | None = None
    candidate_id: Id | None = None
    config_path: Path | None = None
    aligner_id: Id | None = None
    evidence_file: Path | None = None
    retry_unknown_job_id: Id | None = None
    regenerate: bool = False

    @model_validator(mode="after")
    def check_inputs(self) -> "PrepareOptions":
        if sum(item is not None for item in (self.preset_path, self.audio_file, self.candidate_id)) != 1:
            raise ValueError("Specify exactly one preset, audio file, or candidate")
        if len(set(self.segment_ids)) != len(self.segment_ids):
            raise ValueError("Segment IDs must be unique")
        if self.preset_path is None and len(self.segment_ids) != 1:
            raise ValueError("Audio file or candidate preparation accepts one segment")
        if self.preset_path is not None and self.evidence_file is not None:
            raise ValueError("Import evidence against an existing file or candidate")
        if self.aligner_id is not None and self.evidence_file is not None:
            raise ValueError("Specify at most one aligner or evidence file")
        if self.regenerate and (self.preset_path is None or self.retry_unknown_job_id is not None):
            raise ValueError("Regenerate requires a preset and excludes retry-unknown")
        if self.retry_unknown_job_id is not None and len(self.segment_ids) != 1:
            raise ValueError("Retry-unknown accepts one segment")
        return self


type PrepareState = Literal["ready", "needs-alignment", "in-progress", "failed", "unknown", "conflict"]


class PrepareItem(ContractModel):
    segment_id: Id
    job_id: Omittable[Id] = None
    candidate_id: Omittable[Id] = None
    state: PrepareState
    listening_path: Omittable[ResourcePath] = None
    diagnostics: list[Diagnostic]


class PrepareReport(ContractModel):
    draft_hash: Sha256
    items: list[PrepareItem]


def generation_key(description: ProviderDescription, preset: VoicePreset, text: SpeechText, endpoint: str) -> str:
    return sha256(canonical_json({
        "audioProtocolVersion": 1, "implementation": description.implementation_id,
        "modelVersion": description.model_version, "preset": preset.model_dump(by_alias=True, mode="json"),
        "text": text.text, "endpoint": endpoint,
    })).hexdigest()
