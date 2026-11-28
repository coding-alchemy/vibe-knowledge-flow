import http.client
import json
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MODEL = "qwen3-tts-flash"
DIRECTED_MODEL = "qwen-audio-3.1-tts-flash"
IMPLEMENTATION = "vkf-qwen3-http-v1"
LANGUAGE = "zh-CN"
MAX_CHARACTERS = 600
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _url(value: str, *, download: bool = False) -> str:
    url = urlsplit(value)
    if url.username is not None or url.password is not None or not url.hostname:
        raise ValueError("Invalid URL")
    if url.scheme == "https" or (url.scheme == "http" and url.hostname in LOOPBACK):
        return value
    if download and url.scheme == "http" and url.hostname.endswith(".aliyuncs.com"):
        return urlunsplit(url._replace(scheme="https"))
    raise ValueError("Expected HTTPS or a loopback endpoint")


def _download(opener, value: str, output: Path) -> bool:
    try:
        url = _url(value, download=True)
    except ValueError:
        return False
    staged = output.with_suffix(".part")
    try:
        for _ in range(2):
            try:
                with opener.open(url, timeout=25) as response, staged.open("wb") as stream:
                    shutil.copyfileobj(response, stream)
                    length = response.headers.get("Content-Length")
                    if stream.tell() == 0 or (length is not None and stream.tell() != int(length)):
                        raise ValueError("Incomplete audio")
                staged.replace(output)
                return True
            except (OSError, ValueError, http.client.HTTPException):
                pass
        return False
    finally:
        staged.unlink(missing_ok=True)


def _synthesize(message: dict, result: dict) -> None:
    preset = message["preset"]
    text = message.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARACTERS:
        result["error"] = "unsupported"
        return
    secret = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if not secret:
        result["error"] = "authentication"
        return
    try:
        endpoint = _url(message["endpoint"])
    except (ValueError, KeyError):
        result["error"] = "unsupported"
        return
    model = preset["model"]
    inputs = {"text": text, "voice": preset["voice"]}
    if model == DIRECTED_MODEL:
        inputs.update(format="wav", sample_rate=24000, **preset.get("providerOptions", {}))
        url = urlsplit(endpoint)
        if url.path == "/api/v1/services/aigc/multimodal-generation/generation":
            endpoint = urlunsplit(url._replace(path="/api/v1/services/audio/tts/SpeechSynthesizer"))
    else:
        inputs["language_type"] = "Chinese"
    body = {"model": model, "input": inputs}
    opener = build_opener(NoRedirect(), ProxyHandler({})) if urlsplit(endpoint).hostname in LOOPBACK else build_opener(NoRedirect())
    try:
        request = Request(endpoint, data=json.dumps(body, ensure_ascii=True).encode(), headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {secret}",
        }, method="POST")
        with opener.open(request, timeout=60) as response:
            reply = json.load(response)
    except HTTPError as exc:
        if exc.code in (401, 403):
            result["error"] = "authentication"
        elif 400 <= exc.code < 500 and exc.code != 408:
            result["error"] = "failed"
        else:
            result["error"] = "unknown"
        return
    except (URLError, OSError, ValueError, http.client.HTTPException):
        result["error"] = "unknown"
        return

    if not isinstance(reply, dict):
        result["error"] = "unknown"
        return
    provenance = {"implementationId": IMPLEMENTATION, "model": model}
    result["provenance"] = provenance
    request_id = reply.get("request_id")
    if isinstance(request_id, str) and re.fullmatch(r"[\w-]{1,100}", request_id, re.ASCII) and secret not in request_id:
        provenance["requestId"] = request_id
    if reply.get("code"):
        result["error"] = "failed"
        return
    data = reply.get("output")
    if not isinstance(data, dict):
        result["error"] = "unknown"
        return
    if data.get("finish_reason") != "stop":
        result["error"] = "unknown"
        return
    provenance["finishReason"] = "stop"
    usage = reply.get("usage")
    if isinstance(usage, dict) and type(usage.get("characters")) is int:
        provenance["characters"] = usage["characters"]
    if isinstance(usage, dict):
        for source, target in (("input_tokens", "inputTokens"), ("output_tokens", "outputTokens")):
            if type(usage.get(source)) is int:
                provenance[target] = usage[source]
    audio = data.get("audio")
    output = Path(message["outputDir"]) / "original.wav"
    if not isinstance(audio, dict) or not isinstance(audio.get("url"), str) or not _download(opener, audio["url"], output):
        result["error"] = "unknown"
        return
    result.update(ok=True, audioFile=output.name)


def run(message: dict) -> dict:
    operation = message["operation"]
    result = {"audioProtocolVersion": 1, "requestId": message["requestId"], "operation": operation, "ok": False}
    if operation == "synthesize":
        result["requestFingerprint"] = message["requestFingerprint"]
    preset = message["preset"]
    options = preset.get("providerOptions", {})
    parameters = ["instruction"] if preset.get("model") == DIRECTED_MODEL else []
    valid_options = (isinstance(options, dict) and set(options) <= set(parameters)
                     and all(isinstance(value, str) and value.strip() for value in options.values()))
    supported = (message.get("audioProtocolVersion") == 1 and preset.get("schemaVersion") == 1
                 and preset.get("model") in (MODEL, DIRECTED_MODEL) and preset.get("language") == LANGUAGE
                 and valid_options and bool(preset.get("voice")))
    if not supported:
        result["error"] = "unsupported"
    elif operation == "describe":
        result.update(ok=True, description={
            "providerId": preset["providerId"], "implementationId": IMPLEMENTATION,
            "model": preset["model"], "languages": [LANGUAGE], "voices": [preset["voice"]],
            "parameters": parameters, "maxCharacters": MAX_CHARACTERS, "timing": "none",
        })
    elif operation == "synthesize":
        _synthesize(message, result)
    else:
        result["error"] = "unsupported"
    return result


def main() -> None:
    message = json.loads(Path(sys.argv[1]).read_bytes())
    result = run(message)
    path = Path(message["resultPath"])
    staged = path.with_suffix(".tmp")
    staged.write_text(json.dumps(result, ensure_ascii=True), encoding="utf-8")
    staged.replace(path)


if __name__ == "__main__":
    main()
