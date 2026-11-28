import json
from pathlib import Path
from typing import Any

from vkf.model.film import Film, parse_film

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "refactor"


def film_data(case: str) -> dict[str, Any]:
    film = json.loads((FIXTURES / "silent-v2.json").read_bytes())
    asset = {"path": "test.wav", "sha256": "a" * 64}
    if case in {"speech", "recording"}:
        segment = film["segments"][0]
        del segment["durationFrames"]
        segment.update(kind="speech", phrases=[
            {"id": "phrase", "displayText": "圆片", "speechText": "圆片", "critical": True}
        ], trailingHoldFrames=30)
        if case == "recording":
            segment["recording"] = {
                "segmentId": "first", "phraseIds": ["phrase"],
                "audio": dict(asset, sampleRate=48000, channels=1, totalSamples=1600),
                "phraseContentSha256": "b" * 64,
                "anchors": {
                    "audioSha256": asset["sha256"], "phraseContentSha256": "b" * 64,
                    "items": [{"phraseId": "phrase", "startSample": 0, "endSample": 1600}],
                    "provenance": {"path": "anchors.json", "sha256": "c" * 64},
                },
            }
    elif case in {"bgm", "sfx"}:
        film["tracks"].append({
            "id": "track", "kind": case, "asset": asset, "gainDb": 0,
            "start": film["shots"][0]["start"], "end": film["shots"][-1]["end"],
        })
    elif case == "action-sfx":
        film["actions"][0]["sfxAssetPath"] = asset["path"]
    elif case != "silent":
        raise ValueError(f"Unknown fixture case {case}")
    return film


def silent_film() -> Film:
    return parse_film(json.dumps(film_data("silent")).encode())


def make_drawing_project(root: Path, width: int = 55) -> Path:
    from vkf.project.edit import init_project, save_draft

    draft = init_project(root)
    (root / "draw").mkdir()
    (root / "draw/data.json").write_text(json.dumps({"width": width}))
    (root / "draw/main.ts").write_text("""
import data from './data.json';
export default (owner) => [{
  ...owner, id: owner.id + '-child', parentId: owner.id, type: 'rect', semanticRole: 'accent',
  geometry: { ...owner.geometry, x: 0, y: 0, width: data.width, height: 40 },
}];
""")
    film = film_data("silent")
    owner = film["entities"][0]
    owner.update(id="owner", drawingPath="draw/main.ts")
    film["entities"] = [owner]
    film["actions"] = []
    for unit in film["units"]:
        unit["visualEvidence"] = ["owner"]
    for shot in film["shots"]:
        shot["entityIds"] = ["owner"]
        shot["observation"] = []
    save_draft(root, draft.sha256, json.dumps(film).encode())
    # The v2 fixture references a source. Keep both paths self-contained for later freeze tests.
    for source in film["sources"]:
        for key in ("originalPath", "snapshotPath"):
            destination = root / source[key]
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes((FIXTURES / "source.md").read_bytes())
    return root


def scene_packet(theme_id: str = "warm-paper", background: str | None = None, *, film: Film | None = None):
    from hashlib import sha256

    from vkf.model.common import AssetRef
    from vkf.themes import load_theme
    from vkf.timeline.compile import compile_timeline
    from vkf.timeline.packet import build_scene_packet

    film = film if film is not None else silent_film()
    theme = load_theme(theme_id, background)
    resources = [
        AssetRef(path=path, sha256=sha256((FIXTURES.parents[2] / path).read_bytes()).hexdigest())
        for path in theme.font_paths
    ]
    return build_scene_packet(film, compile_timeline(film, theme), theme, resources, "build", "revision")


def write_test_pcm(path: Path, *, samples: int, sample_rate: int = 48000, channels: int = 1) -> None:
    import math
    import struct
    import wave

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setparams((channels, 2, sample_rate, samples, "NONE", "not compressed"))
        wav.writeframes(b"".join(
            struct.pack("<h", int(6000 * math.sin(i * 2 * math.pi * 440 / sample_rate))) * channels
            for i in range(samples)
        ))


def make_audio_project(root: Path, *, total_samples: int = 3210) -> Path:
    from hashlib import sha256

    from vkf.audio.models import phrase_fingerprint
    from vkf.build.models import canonical_json
    from vkf.model.audio import Phrase

    make_drawing_project(root)
    path = root / "film.json"
    film = json.loads(path.read_bytes())
    segment = film["segments"][0]
    segment.pop("durationFrames")
    phrase = Phrase(id="spoken", display_text="两个圆片", speech_text="两个圆片", critical=True)
    content_hash = phrase_fingerprint([phrase])
    segment.update(kind="speech", trailingHoldFrames=2, phrases=[phrase.model_dump(by_alias=True)])
    film["segments"] = [segment]
    film["shots"] = [film["shots"][0]]
    end = {"kind": "segment", "segmentId": "first", "edge": "end", "offsetFrames": 0}
    film["shots"][0]["end"] = end
    film["entities"][0]["visible"]["end"] = end
    film["actions"] = [dict(film_data("silent")["actions"][0], entityId="owner", durationFrames=1,
                            start={"kind": "phrase", "phraseId": "spoken", "edge": "start", "offsetFrames": 0})]
    audio_path = root / "audio/assets/narration.wav"
    write_test_pcm(audio_path, samples=total_samples)
    audio_hash = sha256(audio_path.read_bytes()).hexdigest()
    evidence = root / "audio/evidence/fixture/evidence.json"
    dependency = evidence.parent / "raw/timing.json"
    dependency.parent.mkdir(parents=True)
    dependency.write_bytes(b'{"synthetic":true}')
    items = [{"phraseId": "spoken", "startSample": 800, "endSample": 2401}]
    raw = canonical_json({
        "schemaVersion": 1, "method": "manual", "tool": "synthetic-fixture",
        "audioSha256": audio_hash, "phraseContentSha256": content_hash, "items": items,
        "dependencies": [{"path": "raw/timing.json", "sha256": sha256(dependency.read_bytes()).hexdigest()}],
    })
    evidence.write_bytes(raw)
    segment["recording"] = {
        "segmentId": "first", "phraseIds": ["spoken"], "phraseContentSha256": content_hash,
        "audio": {"path": str(audio_path.relative_to(root)), "sha256": audio_hash,
                  "sampleRate": 48000, "channels": 1, "totalSamples": total_samples},
        "anchors": {"audioSha256": audio_hash, "phraseContentSha256": content_hash, "items": items,
                    "provenance": {"path": str(evidence.relative_to(root)), "sha256": sha256(raw).hexdigest()}},
    }
    path.write_bytes(canonical_json(film))
    return root
