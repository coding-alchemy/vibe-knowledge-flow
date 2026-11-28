from typing import Literal

from .common import ContractModel, Diagnostic, VkfError
from .film import BgmTrack, Film, SpeechSegment


AudioKind = Literal["silent", "narration", "mixed"]


def audio_kind(film: Film) -> AudioKind:
    if any(isinstance(track, BgmTrack) for track in film.tracks):
        return "mixed"
    if any(isinstance(segment, SpeechSegment) for segment in film.segments):
        return "narration"
    return "silent"


class Capabilities(ContractModel):
    speech_synthesis: bool
    recorded_narration: bool
    background_music: bool
    sound_effects: bool


def capabilities() -> Capabilities:
    return Capabilities(
        speech_synthesis=True, recorded_narration=True,
        background_music=True, sound_effects=False,
    )


def audio_diagnostics(film: Film, *, allow_recording: bool = False, allow_music: bool = False) -> list[Diagnostic]:
    issues: list[Diagnostic] = []

    def unavailable(path: str, feature: str, *ids: str) -> None:
        issues.append(Diagnostic(
            code="AUDIO_FEATURE_NOT_IMPLEMENTED", path=path,
            message=f"{feature} is unavailable in this version", ids=list(ids),
        ))

    for i, segment in enumerate(film.segments):
        if isinstance(segment, SpeechSegment) and not allow_recording:
            unavailable(f"/segments/{i}/kind", "Speech synthesis", segment.id)
            if segment.recording is not None:
                unavailable(f"/segments/{i}/recording", "Recorded narration", segment.id)
    for i, track in enumerate(film.tracks):
        if track.kind == "sfx":
            unavailable(f"/tracks/{i}", "Track sound effects", track.id)
        elif not allow_music:
            unavailable(f"/tracks/{i}", "Background music", track.id)
    for i, action in enumerate(film.actions):
        if action.sfx_asset_path is not None:
            unavailable(f"/actions/{i}/sfxAssetPath", "Action sound effects", action.id, action.entity_id)
    return issues


def require_silent(film: Film) -> None:
    if issues := audio_diagnostics(film):
        raise VkfError(issues)


def require_supported_audio(film: Film) -> None:
    from ..audio.binding import validate_recording

    if issues := audio_diagnostics(film, allow_recording=True, allow_music=True):
        raise VkfError(issues)
    for segment in film.segments:
        if isinstance(segment, SpeechSegment):
            validate_recording(segment)
