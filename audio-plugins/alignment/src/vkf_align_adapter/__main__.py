import json
import os
import sys
from decimal import Decimal
from hashlib import file_digest, sha256
from importlib.metadata import version
from pathlib import Path
from unicodedata import category

MODEL = "mlx-community/Qwen3-ForcedAligner-0.6B-8bit"
REVISION = "0e1a68e91d815300c7c9754b2a7639378b23db15"
WEIGHTS_SHA256 = "be19ef8ac4326d032e7673342930b14c2df30bd68c1632493b0f563e30829f91"


def _spoken(char: str) -> bool:
    return not char.isspace() and not category(char).startswith("P")


def phrase_timings(text, phrases, words):
    """Assign exact sequential token matches to authored phrases."""
    offsets = [offset for offset, char in enumerate(text) if _spoken(char)]
    spoken = "".join(text[offset] for offset in offsets)
    cursor = index = 0
    previous = Decimal(0)
    times = [[] for _ in phrases]
    for word in words:
        token = "".join(char for char in word["text"] if _spoken(char))
        start, end = Decimal(str(word["start"])), Decimal(str(word["end"]))
        if not start.is_finite() or not end.is_finite() or not previous <= start <= end:
            raise ValueError("Nonmonotone engine timings")
        previous = end
        if not token:
            continue
        if not spoken.startswith(token, cursor):
            raise ValueError("Engine token cannot be mapped to the exact text")
        first = offsets[cursor]
        cursor += len(token)
        last = offsets[cursor - 1] + 1
        while index < len(phrases) and first >= phrases[index]["end"]:
            index += 1
        if index == len(phrases) or not phrases[index]["start"] <= first < last <= phrases[index]["end"]:
            raise ValueError("Engine token crosses a phrase boundary")
        times[index].append((start, end))
    if cursor != len(offsets):
        raise ValueError("Engine omitted part of the exact text")
    spans = []
    for phrase, timing in zip(phrases, times, strict=True):
        if not timing or timing[0][0] >= timing[-1][1]:
            raise ValueError("Engine did not give a nonempty phrase interval")
        spans.append({"textStart": phrase["start"], "textEnd": phrase["end"],
                      "start": format(timing[0][0], "f"), "end": format(timing[-1][1], "f")})
    return spans


def _write(path: Path, value: dict) -> bytes:
    raw = json.dumps(value, ensure_ascii=True, allow_nan=False).encode()
    staged = path.with_suffix(".tmp")
    staged.write_bytes(raw)
    staged.replace(path)
    return raw


def _run(message: dict) -> dict:
    if message["audioProtocolVersion"] != 1 or message["operation"] != "align":
        raise ValueError("Unsupported alignment protocol")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from mlx_audio.stt import load

    model = Path(message["endpoint"])
    if not model.is_absolute() or model.name != REVISION:
        raise ValueError("Expected the pinned local snapshot directory")
    with (model / "model.safetensors").open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != WEIGHTS_SHA256:
            raise ValueError("Model weight hash differs")
    audio = Path(message["audioPath"])
    with audio.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != message["audioSha256"]:
            raise ValueError("Audio hash differs from request")
    alignment = load(str(model)).generate(audio=str(audio), text=message["text"], language="Chinese")
    words = [{"text": item.text, "start": item.start_time, "end": item.end_time} for item in alignment]
    engine = f"mlx-audio/{version('mlx-audio')}:{MODEL}@{REVISION}"
    raw_path = Path(message["outputDir"]) / "engine-timing.json"
    raw = _write(raw_path, {"tool": engine, "words": words})
    spans = phrase_timings(message["text"], message["spans"], words)
    return {
        "audioProtocolVersion": 1, "requestId": message["requestId"], "audioSha256": message["audioSha256"],
        "text": message["text"], "unit": "seconds", "sampleRate": 48000, "originOffset": "0",
        "tool": engine, "spans": spans, "rawEvidence": {"path": raw_path.name, "sha256": sha256(raw).hexdigest()},
    }


def main() -> None:
    message = json.loads(Path(sys.argv[1]).read_bytes())
    try:
        response = _run(message)
    except (OSError, ValueError, ArithmeticError, RuntimeError):
        response = {"ok": False, "requestId": message["requestId"], "error": "invalid"}
    _write(Path(message["resultPath"]), response)


if __name__ == "__main__":
    main()
