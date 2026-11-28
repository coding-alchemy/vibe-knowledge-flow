import io
import json
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from test_audio_adapter import make_request
from vkf.audio.adapter import describe_adapter, synthesize
from vkf.audio.config import load_audio_config
from vkf.audio.models import AdapterConfig
from vkf.model.common import VkfError

ADAPTER = Path(__file__).resolve().parents[2] / "audio-plugins/qwen3-tts/src"


@pytest.fixture
def stub():
    calls = {"posts": 0, "gets": 0, "mode": "success", "requests": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            calls["posts"] += 1
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls["requests"].append((self.path, body))
            assert self.headers["Authorization"] == "Bearer fixture-secret"
            if calls["mode"] == "disconnect":
                return
            if calls["mode"] == "auth":
                self.send_error(401, "fixture-secret")
                return
            data = json.dumps({
                "request_id": "qwen-1", "output": {"finish_reason": "stop", "audio": {
                    "url": f"http://127.0.0.1:{self.server.server_port}/audio?secret=signed",
                }}, "usage": {"characters": len(body["input"]["text"]), "input_tokens": 7, "output_tokens": 12},
            }).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            calls["gets"] += 1
            assert self.headers.get("Authorization") is None
            if calls["gets"] == 1 or calls["mode"] == "download-failed":
                self.send_error(503)
                return
            self.send_response(200)
            self.end_headers()
            audio = io.BytesIO()
            with wave.open(audio, "wb") as wav:
                wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                wav.writeframes(b"\x01\x00" * 2400)
            self.wfile.write(audio.getvalue())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield calls, f"http://127.0.0.1:{server.server_port}/synthesis"
        finally:
            server.shutdown()
            thread.join()


def qwen_request(tmp_path, endpoint):
    request = make_request(tmp_path)
    preset = request.preset.model_copy(update={"provider_id": "qwen3-api", "model": "qwen3-tts-flash", "voice": "Cherry"})
    config = AdapterConfig(provider_id="qwen3-api", command=[sys.executable, "-m", "vkf_qwen3_adapter"],
                           cwd=ADAPTER, timeout_seconds=5, credential_env=["DASHSCOPE_API_KEY"],
                           endpoint=endpoint)
    return config, request.model_copy(update={"preset": preset, "endpoint": endpoint})


def test_qwen_limits_and_parameters(tmp_path, stub, monkeypatch):
    calls, endpoint = stub
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture-secret")
    config, request = qwen_request(tmp_path, endpoint)
    assert describe_adapter(config, request.preset).timing == "none"
    assert calls["posts"] == 0
    for request_update in ({"text": "文" * 601}, {"preset": request.preset.model_copy(
        update={"provider_options": {"unsupported": 1}},
    )}):
        with pytest.raises(VkfError, match="ADAPTER_UNSUPPORTED"):
            synthesize(config, request.model_copy(update=request_update), output_dir=tmp_path)
    assert calls["posts"] == 0
    result = synthesize(config, request.model_copy(update={"text": "文" * 600}), output_dir=tmp_path)
    assert result.request_fingerprint == request.request_fingerprint
    assert calls["posts"] == 1 and calls["gets"] == 2
    assert result.provenance["requestId"] == "qwen-1"
    assert calls["requests"][0][1]["input"]["language_type"] == "Chinese"
    assert "secret" not in result.model_dump_json()


def test_qwen_uses_private_config_credentials(tmp_path, stub, monkeypatch):
    calls, endpoint = stub
    config, request = qwen_request(tmp_path, endpoint)
    path = tmp_path / "config"
    path.write_text(json.dumps({
        "audio": {"adapters": [config.model_dump(by_alias=True, mode="json")]},
        "credentials": {"DASHSCOPE_API_KEY": "fixture-secret"},
    }))
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture-wrong-environment")
    loaded = load_audio_config(path).adapters[0]
    result = synthesize(loaded, request, output_dir=tmp_path / "output")
    assert calls["posts"] == 1
    assert "fixture-secret" not in result.model_dump_json()


@pytest.mark.parametrize(("mode", "error", "gets"), [
    ("auth", "AUTHENTICATION", 0), ("disconnect", "UNKNOWN", 0), ("download-failed", "UNKNOWN", 2),
])
@pytest.mark.parametrize("model", ["qwen3-tts-flash", "qwen-audio-3.1-tts-flash"])
def test_qwen_submit_once_on_failure(tmp_path, stub, monkeypatch, mode, error, gets, model):
    calls, endpoint = stub
    calls["mode"] = mode
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture-secret")
    config, request = qwen_request(tmp_path, endpoint)
    request = request.model_copy(update={"preset": request.preset.model_copy(update={"model": model})})
    with pytest.raises(VkfError, match=f"ADAPTER_{error}"):
        synthesize(config, request, output_dir=tmp_path)
    assert calls["posts"] == 1 and calls["gets"] == gets


def test_qwen_audio_instruction_and_generation_reuse(tmp_path, stub, monkeypatch):
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions, SpeechTaskRequest, SpokenPhrase

    calls, endpoint = stub
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture-secret")
    config, request = qwen_request(tmp_path, endpoint)
    preset = request.preset.model_copy(update={
        "model": "qwen-audio-3.1-tts-flash", "voice": "fixture-voice",
        "provider_options": {"instruction": "用普通话，像朋友聊天。"},
    })
    preset_path = tmp_path / "voice.json"
    preset_path.write_text(preset.model_dump_json(by_alias=True))
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"adapters": [config.model_dump(by_alias=True, mode="json")]}))
    description = describe_adapter(config, preset)
    assert description.parameters == ["instruction"] and description.timing == "none"
    task = tmp_path / "speech-task"
    spoken = SpeechTaskRequest(request_id="explanation", language="zh-CN", phrases=[
        SpokenPhrase(id="one", speech_text="两个圆片。"),
    ])
    options = SpeechOptions(preset_path=preset_path, config_path=config_path)
    first = prepare_speech(task, spoken, options)
    assert first.audio_ready and not first.timing_ready
    candidate = read_speech_candidate(task, first.candidate_id)
    assert candidate.result.audio.total_samples == 4800
    assert candidate.preset == preset
    assert calls["requests"] == [("/synthesis", {
        "model": preset.model, "input": {"text": "两个圆片。", "voice": "fixture-voice",
        "format": "wav", "sample_rate": 24000, "instruction": "用普通话，像朋友聊天。"},
    })]
    assert first.jobs[0].result.provenance["inputTokens"] == 7
    assert first.jobs[0].result.provenance["outputTokens"] == 12
    prepare_speech(task, spoken, options)
    assert calls["posts"] == 1
    changed = preset.model_copy(update={"provider_options": {"instruction": "用普通话，轻声说明。"}})
    preset_path.write_text(changed.model_dump_json(by_alias=True))
    prepare_speech(task, spoken, options)
    assert calls["posts"] == 2


@pytest.mark.parametrize("options", [{"instruction": 1}, {"instruction": " "}, {"rate": 1.2}])
def test_qwen_audio_rejects_unsupported_options(tmp_path, stub, options):
    calls, endpoint = stub
    config, request = qwen_request(tmp_path, endpoint)
    preset = request.preset.model_copy(update={"model": "qwen-audio-3.1-tts-flash", "provider_options": options})
    with pytest.raises(VkfError, match="ADAPTER_UNSUPPORTED"):
        describe_adapter(config, preset)
    assert calls["posts"] == 0


def test_qwen_audio_routes_legacy_endpoint_without_changing_host(tmp_path, stub, monkeypatch):
    calls, endpoint = stub
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture-secret")
    endpoint = endpoint.removesuffix("/synthesis") + "/api/v1/services/aigc/multimodal-generation/generation"
    config, request = qwen_request(tmp_path, endpoint)
    request = request.model_copy(update={"preset": request.preset.model_copy(update={
        "model": "qwen-audio-3.1-tts-flash",
    })})
    synthesize(config, request, output_dir=tmp_path)
    assert calls["requests"][0][0] == "/api/v1/services/audio/tts/SpeechSynthesizer"
    assert calls["posts"] == 1
