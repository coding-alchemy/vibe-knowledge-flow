from pydantic import model_validator

from .common import AssetRef, ContractModel, Count, Id, Omittable, PositiveCount, Sha256


class Phrase(ContractModel):
    id: Id
    display_text: str
    speech_text: str
    critical: bool


class SpeechRequest(ContractModel):
    segment_id: Id
    phrases: list[Phrase]
    language: Id
    voice_preset_ref: Omittable[AssetRef] = None


class AudioAsset(AssetRef):
    sample_rate: PositiveCount
    channels: PositiveCount
    total_samples: PositiveCount


class PhraseAnchor(ContractModel):
    phrase_id: Id
    start_sample: Count
    end_sample: Count

    @model_validator(mode="after")
    def check_range(self) -> "PhraseAnchor":
        if self.end_sample <= self.start_sample:
            raise ValueError("Anchor must cover a nonempty sample interval")
        return self


class AnchorEvidence(ContractModel):
    audio_sha256: Sha256
    phrase_content_sha256: Sha256
    items: list[PhraseAnchor]
    provenance: AssetRef


class SpeechResult(ContractModel):
    audio: AudioAsset
    phrase_content_sha256: Sha256
    anchors: Omittable[AnchorEvidence] = None

    @model_validator(mode="after")
    def check_evidence(self) -> "SpeechResult":
        if self.anchors is None:
            return self
        if self.anchors.audio_sha256 != self.audio.sha256:
            raise ValueError("Anchor evidence must identify the same audio asset")
        if self.anchors.phrase_content_sha256 != self.phrase_content_sha256:
            raise ValueError("Anchor evidence must identify the same phrase content")
        seen: set[str] = set()
        end = 0
        for anchor in self.anchors.items:
            if anchor.phrase_id in seen or anchor.start_sample < end:
                raise ValueError("Anchors must be unique, ordered, and nonoverlapping")
            if anchor.end_sample > self.audio.total_samples:
                raise ValueError("Anchor exceeds the audio sample count")
            end = anchor.end_sample
            seen.add(anchor.phrase_id)
        return self


class NarrationBinding(SpeechResult):
    segment_id: Id
    phrase_ids: list[Id]

    @model_validator(mode="after")
    def check_phrase_ids(self) -> "NarrationBinding":
        if len(set(self.phrase_ids)) != len(self.phrase_ids):
            raise ValueError("Binding phrase IDs must be unique")
        if self.anchors is not None:
            anchored = [anchor.phrase_id for anchor in self.anchors.items]
            anchored_ids = set(anchored)
            if [phrase_id for phrase_id in self.phrase_ids if phrase_id in anchored_ids] != anchored:
                raise ValueError("Anchors must follow the binding's phrase IDs")
        return self
