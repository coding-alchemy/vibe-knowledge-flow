import sys
from pathlib import Path

import pytest

from vkf.audio.adapter import describe_adapter, synthesize
from vkf.audio.models import AdapterConfig, PluginRequest, VoicePreset
from vkf.model.common import VkfError

FAKE = Path(__file__).resolve().parents[1] / "fixtures" / "audio" / "fake_adapter.py"


def fake_config(tmp_path, *, timeout=5.0):
    return AdapterConfig(provider_id="example", command=[sys.executable, str(FAKE)], cwd=tmp_path,
                         timeout_seconds=timeout, credential_env=[], endpoint="test")


def make_request(tmp_path, mode=None):
    preset = VoicePreset(provider_id="example", model="model", voice="voice", language="zh-CN",
                         provider_options={"mode": mode} if mode else {})
    return PluginRequest(request_id="request", operation="synthesize", preset=preset, endpoint="test",
                         output_dir=str(tmp_path), result_path=str(tmp_path / "result.json"),
                         text="合成", request_fingerprint="b" * 64)


def test_adapter_replacement(tmp_path):
    request = make_request(tmp_path)
    for provider in ("example", "another"):
        config = fake_config(tmp_path).model_copy(update={"provider_id": provider})
        preset = request.preset.model_copy(update={"provider_id": provider})
        description = describe_adapter(config, preset)
        assert description.provider_id == provider and description.timing == "none"
        output = tmp_path / provider
        result = synthesize(config, request.model_copy(update={"preset": preset}), output_dir=output)
        assert result.request_fingerprint == request.request_fingerprint
        assert result.audio_path.read_bytes().startswith(b"RIFF")


@pytest.mark.parametrize("mode", ["outside", "symlink", "wrong", "invalid", "timeout", "linked-timing", "outside-timing"])
def test_adapter_boundary(tmp_path, mode):
    with pytest.raises(VkfError, match="ADAPTER_(?:INVALID|UNKNOWN)"):
        synthesize(fake_config(tmp_path, timeout=0.2), make_request(tmp_path, mode), output_dir=tmp_path)
