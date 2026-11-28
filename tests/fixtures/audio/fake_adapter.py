from hashlib import sha256
import json
import os
import sys
import time
import wave
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_bytes())
output = Path(request["outputDir"])
mode = request["preset"]["providerOptions"].get("mode")
response = {
    "audioProtocolVersion": 1, "requestId": request["requestId"],
    "operation": request["operation"], "ok": True,
}
if request["operation"] == "describe":
    response["description"] = {
        "providerId": request["preset"]["providerId"], "implementationId": "fake-v1",
        "model": request["preset"]["model"], "languages": ["zh-CN"], "voices": ["voice"],
        "parameters": ["mode"], "maxCharacters": 600, "timing": "none",
    }
else:
    if len(sys.argv) == 4 and sys.argv[1] == "--record":
        assert os.environ.get("VKF_FAKE_CREDENTIAL") == "SENTINEL_ONLY_FOR_TEST"
        with Path(sys.argv[2]).open("a") as log:
            log.write("synthesize\n")
    if mode == "timeout":
        time.sleep(30)
    wav_path = output / "result.wav"
    if mode == "symlink":
        wav_path.symlink_to(sys.argv[-1])
    else:
        with wave.open(str(wav_path), "wb") as wav:
            wav.setparams((1, 2, 48000, 3210, "NONE", "not compressed"))
            wav.writeframes(b"\x40\x01" * 3210)
    response.update(audioFile="../outside" if mode == "outside" else wav_path.name,
                    requestFingerprint="a" * 64 if mode == "wrong" else request["requestFingerprint"])
    if mode in {"provider-timing", "wrong-timing-request", "long-timing", "replay-timing"}:
        request_id = "cloud-trace" if mode == "wrong-timing-request" else request["requestId"]
        if mode == "replay-timing":
            first_request = Path("first-request-id")
            if first_request.exists():
                request_id = first_request.read_text()
            else:
                first_request.write_text(request_id)
        timing = output / "timing.json"
        timing.write_text(json.dumps({
            "audioProtocolVersion": 1,
            "requestId": request_id,
            "audioSha256": sha256(wav_path.read_bytes()).hexdigest(), "text": request["text"],
            "unit": "samples", "sampleRate": 48000, "tool": "fixture",
            "spans": [{"textStart": 0, "textEnd": len(request["text"]), "start": "0",
                       "end": "3211" if mode == "long-timing" else "3210"}],
        }))
        response.update(timingFile=timing.name, provenance={"requestId": "cloud-trace"})
    if mode in {"missing-timing", "empty-timing", "linked-timing", "outside-timing"}:
        timing = output / "timing.json"
        if mode == "empty-timing":
            timing.touch()
        elif mode == "linked-timing":
            timing.symlink_to(wav_path)
        response["timingFile"] = "../timing.json" if mode == "outside-timing" else timing.name
Path(request["resultPath"]).write_text("{" if mode == "invalid" else json.dumps(response))
