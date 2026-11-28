from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from ..model.audio import AudioAsset
from ..model.common import AssetRef, ContractModel, Count, Finite, Id, Omittable, Positive, PositiveCount, ResourcePath

LicenseId = Literal["CC0-1.0", "CC-BY-4.0"]


class CatalogTrack(ContractModel):
    id: Id
    title: Id
    source_url: Id
    license_id: LicenseId
    license_url: Id
    creator: Omittable[Id] = None
    album: Omittable[Id] = None
    duration_seconds: Omittable[Positive] = None
    narration_suitability: Omittable[Literal["high", "medium", "low"]] = None
    tags: list[Id] = Field(default_factory=list)


class MusicCatalog(ContractModel):
    schema_version: Literal[1]
    tracks: list[CatalogTrack]

    @model_validator(mode="after")
    def check_ids(self) -> "MusicCatalog":
        if len({track.id for track in self.tracks}) != len(self.tracks):
            raise ValueError("Track IDs must be unique")
        return self


class MusicAsset(ContractModel):
    audio: AudioAsset
    provenance: AssetRef

    @model_validator(mode="after")
    def check_format(self) -> "MusicAsset":
        if (self.audio.sample_rate, self.audio.channels) != (48000, 2):
            raise ValueError("Music must be stereo 48 kHz PCM")
        return self


class MusicSource(ContractModel):
    schema_version: Literal[1]
    title: Id
    creator: Id
    source_url: Id
    license_id: LicenseId
    license_url: Id
    acquired_at: Id
    checked_at: Id
    checked_by: Id
    attribution: Id
    usage_notes: Id

    @model_validator(mode="after")
    def check_dates(self) -> "MusicSource":
        for value in (self.acquired_at, self.checked_at):
            if datetime.fromisoformat(value).utcoffset() is None:
                raise ValueError("Source dates must include a time zone")
        return self


class MusicMetadata(MusicSource):
    evidence_files: list[ResourcePath] = Field(min_length=1)


class MusicProvenance(MusicSource):
    original: AssetRef
    audio: AudioAsset
    dependencies: list[AssetRef] = Field(min_length=1)
    peak_dbfs: Omittable[Finite] = None
    integrated_lufs: Omittable[Finite] = None
    measurement_notes: Omittable[Id] = None


class VerifiedMusic(ContractModel):
    provenance: MusicProvenance
    files: list[AssetRef]


class SampleRange(ContractModel):
    start_sample: Count
    end_sample: Count

    @model_validator(mode="after")
    def check_range(self) -> "SampleRange":
        if self.end_sample <= self.start_sample:
            raise ValueError("Sample range must be nonempty and increasing")
        return self


class MusicPlacement(SampleRange):
    id: Id
    music: MusicAsset
    gain_db: Finite
    source_start_sample: Count = 0
    source_end_sample: Omittable[Count] = None
    loop: bool = False
    loop_crossfade_samples: Count = 0
    fade_in_samples: Count = 0
    fade_out_samples: Count = 0
    ducking_db: Finite = Field(default=0, le=0)

    @property
    def source_stop(self) -> int:
        return self.music.audio.total_samples if self.source_end_sample is None else self.source_end_sample

    @model_validator(mode="after")
    def check_placement(self) -> "MusicPlacement":
        if not 0 <= self.source_start_sample < self.source_stop <= self.music.audio.total_samples:
            raise ValueError("Source sample range exceeds the music asset or is empty")
        duration = self.end_sample - self.start_sample
        length = self.source_stop - self.source_start_sample
        if not self.loop and (duration > length or self.loop_crossfade_samples):
            raise ValueError("Source is too short or a crossfade requires looping")
        if self.loop_crossfade_samples and 2 * self.loop_crossfade_samples >= length:
            raise ValueError("Loop crossfade must be shorter than half the selected source")
        if self.fade_in_samples + self.fade_out_samples > duration:
            raise ValueError("Music fades exceed the placement duration")
        self.linear_gain()
        return self

    def linear_gain(self) -> float:
        try:
            return 10 ** (self.gain_db / 20)
        except OverflowError:
            raise ValueError("Music gain cannot be represented as a finite amplitude") from None


class MusicRequest(ContractModel):
    schema_version: Literal[1]
    total_samples: PositiveCount
    placements: list[MusicPlacement]
    speech_intervals: list[SampleRange] = Field(default_factory=list)
    range: Omittable[SampleRange] = None

    @property
    def output_range(self) -> SampleRange:
        return self.range or SampleRange(start_sample=0, end_sample=self.total_samples)

    @model_validator(mode="after")
    def check_request(self) -> "MusicRequest":
        if self.output_range.end_sample > self.total_samples or any(
            item.end_sample > self.total_samples for item in self.speech_intervals
        ):
            raise ValueError("Sample range exceeds the timeline")
        previous = 0
        seen = set()
        for placement in sorted(self.placements, key=lambda item: item.start_sample):
            if placement.id in seen or placement.start_sample < previous or placement.end_sample > self.total_samples:
                raise ValueError("Music placements must be distinct, nonoverlapping and within the timeline")
            previous = placement.end_sample
            seen.add(placement.id)
        return self


class MusicResult(ContractModel):
    schema_version: Literal[1]
    audio: AudioAsset
    credits: AssetRef
    used_assets: list[MusicAsset]
