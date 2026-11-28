import json
import sys
import wave
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_bytes())
with wave.open(request["audioPath"], "rb") as audio:
    samples = audio.getnframes()
    rate = audio.getframerate()
spans = request["spans"]
width = samples // len(spans)
response = {
    "audioProtocolVersion": 1, "requestId": request["requestId"],
    "audioSha256": request["audioSha256"], "text": request["text"],
    "unit": "samples", "sampleRate": rate, "tool": "synthetic-aligner",
    "spans": [
        {"textStart": span["start"], "textEnd": span["end"], "start": str(i * width), "end": str((i + 1) * width)}
        for i, span in enumerate(spans)
    ],
}
Path(request["resultPath"]).write_text(json.dumps(response))
