import json
import wave
from pathlib import Path
from struct import pack


def write_pcm(path: Path, frames: list[tuple[int, ...]], sample_rate: int = 48000) -> None:
    with wave.open(str(path), "wb") as stream:
        channels = len(frames[0])
        stream.setparams((channels, 2, sample_rate, 0, "NONE", "not compressed"))
        stream.writeframes(b"".join(pack("<" + "h" * channels, *frame) for frame in frames))


def read_pcm(path: Path) -> list[tuple[int, ...]]:
    with wave.open(str(path), "rb") as stream:
        from struct import iter_unpack
        return list(iter_unpack("<" + "h" * stream.getnchannels(), stream.readframes(stream.getnframes())))


def music_source(root: Path, frames: list[tuple[int, ...]], sample_rate: int = 48000, title: str = "Fixture") -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    original = root / "original.wav"
    write_pcm(original, frames, sample_rate)
    (root / "evidence.html").write_text("<p>Synthetic source evidence</p>")
    metadata = root / "metadata.json"
    metadata.write_text(json.dumps({
        "schemaVersion": 1, "title": title, "creator": "Fixture Artist", "sourceUrl": "https://example.com/music",
        "licenseId": "CC-BY-4.0", "licenseUrl": "https://example.com/license", "attribution": "Fixture Artist",
        "acquiredAt": "2026-11-10T11:00:00+08:00", "checkedAt": "2026-11-10T11:01:00+08:00",
        "checkedBy": "Fixture", "usageNotes": "Synthetic evidence for soundtrack and portable project",
        "evidenceFiles": ["evidence.html"],
    }))
    return original, metadata


def music_project(root: Path, *, narration: bool = False, first: int = 1, last: int = 3,
                  theme: str = "warm-paper", background: str | None = None):
    from math import sin, tau
    from factories import make_audio_project, make_drawing_project
    from test_music_assets import adopt
    from vkf.project.edit import read_draft, save_draft

    project = make_audio_project(root) if narration else make_drawing_project(root)
    draft = read_draft(project)
    film = json.loads(draft.bytes)
    film["settings"]["themeId"] = theme
    if background is not None:
        film["settings"]["background"] = background
    end = dict(kind="segment", segmentId="first", edge="end", offsetFrames=0)
    if not narration:
        film["segments"] = [film["segments"][0]]
        film["segments"][0]["durationFrames"] = 6
        film["shots"] = [film["shots"][0]]
        film["shots"][0]["end"] = end
        film["entities"][0]["visible"]["end"] = end
    frames = [(int(1700 * sin(tau * i / 120)), int(900 * sin(tau * i / 149))) for i in range(6400)]
    asset = adopt(*music_source(root.parent / f"{root.name}-music-source", frames), root / "music")
    film["tracks"] = [{
        "kind": "bgm", "id": "bed", "asset": asset.audio.model_dump(by_alias=True) | {"path": f"music/{asset.audio.path}"},
        "licenseRef": asset.provenance.model_dump(by_alias=True) | {"path": f"music/{asset.provenance.path}"},
        "gainDb": -3,
        "start": end | {"edge": "start", "offsetFrames": first},
        "end": end | {"edge": "start", "offsetFrames": last},
    }]
    saved = save_draft(project, draft.sha256, json.dumps(film).encode())
    return project, saved


def music_transition_project(root: Path):
    from vkf.project.edit import save_draft

    project, draft = music_project(root, narration=True, first=0)
    film = json.loads(draft.bytes)
    first = film["shots"][0]
    boundary = first["start"] | {"offsetFrames": 3}
    second = first | {"id": "transition-target", "start": boundary, "transitionFrames": 1,
                      "camera": {"x": 16, "y": 0, "zoom": 1.05}}
    first["end"] = boundary
    film["shots"].append(second)
    track = film["tracks"][0]
    track.update(end=second["end"], loop=True, loopCrossfadeFrames=1, fadeInFrames=1, duckingDb=-8)
    return project, save_draft(project, draft.sha256, json.dumps(film).encode())
