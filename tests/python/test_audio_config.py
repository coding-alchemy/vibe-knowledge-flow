import json
import os
import sys
import traceback
from pathlib import Path

import pytest

from vkf.audio.adapter import invoke_command
from vkf.audio.config import init_audio_config, load_audio_config, resolve_credentials
from vkf.cli import main
from vkf.model.common import VkfError
from vkf.model.audio import SpeechRequest


def config_data(tmp_path):
    return {
        "audio": {"adapters": [{
            "providerId": "example", "command": [sys.executable], "cwd": str(tmp_path),
            "timeoutSeconds": 5, "credentialEnv": ["TEST_SPEECH_KEY"], "endpoint": "test",
        }], "aligners": []},
        "credentials": {"TEST_SPEECH_KEY": "fixture-file-secret", "UNRELATED_KEY": "fixture-unrelated"},
    }


def test_default_config_and_private_runtime_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = init_audio_config()
    assert path == tmp_path / ".config/vibe_config/config"
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    path.write_text(json.dumps(config_data(tmp_path)))
    monkeypatch.setenv("TEST_SPEECH_KEY", "fixture-environment-secret")
    config = load_audio_config(None)
    adapter = config.adapters[0]
    assert resolve_credentials(adapter) == {"TEST_SPEECH_KEY": "fixture-file-secret"}
    assert "fixture-file-secret" not in repr(config) + config.model_dump_json()
    assert os.environ["TEST_SPEECH_KEY"] == "fixture-environment-secret"
    data = config_data(tmp_path)
    data["credentials"]["TEST_SPEECH_KEY"] = "fixture-rotated-secret"
    path.write_text(json.dumps(data))
    assert resolve_credentials(adapter)["TEST_SPEECH_KEY"] == "fixture-rotated-secret"
    with pytest.raises(VkfError, match="AUDIO_CONFIG_EXISTS"):
        init_audio_config()
    assert json.loads(path.read_bytes()) == data


def test_child_only_injection_and_response_guard(tmp_path, monkeypatch):
    path = tmp_path / "config"
    data = config_data(tmp_path)
    script = tmp_path / "adapter.py"
    script.write_text('''
import json, os, sys
from pathlib import Path
request = json.loads(Path(sys.argv[-1]).read_bytes())
assert "fixture-file-secret" not in json.dumps(request)
assert os.environ["TEST_SPEECH_KEY"] == "fixture-file-secret"
assert "UNRELATED_KEY" not in os.environ
Path(request["resultPath"]).write_text(json.dumps({"received": True}))
''')
    data["audio"]["adapters"][0]["command"] = [sys.executable, str(script)]
    path.write_text(json.dumps(data))
    monkeypatch.delenv("TEST_SPEECH_KEY", raising=False)
    adapter = load_audio_config(path).adapters[0]
    request = SpeechRequest(segment_id="s", phrases=[], language="zh-CN")
    assert json.loads(invoke_command(adapter, request, output_dir=tmp_path / "out")) == {"received": True}
    assert "TEST_SPEECH_KEY" not in os.environ
    script.write_text('''
import json, os, sys
from pathlib import Path
request = json.loads(Path(sys.argv[-1]).read_bytes())
Path(request["resultPath"]).write_text(json.dumps({"leaked": os.environ["TEST_SPEECH_KEY"]}))
''')
    with pytest.raises(VkfError, match="ADAPTER_INVALID") as error:
        invoke_command(adapter, request, output_dir=tmp_path / "out")
    assert "fixture-file-secret" not in str(error.value)


@pytest.mark.parametrize("raw", [
    '{"credentials": {"TEST_SPEECH_KEY": "fixture-file-secret"',
    json.dumps({"audio": {"adapters": "fixture-file-secret"}}),
    json.dumps({"audio": {"adapters": []}, "credentials": {"TEST_SPEECH_KEY": ["fixture-file-secret"]}}),
])
def test_config_errors_do_not_disclose_input(tmp_path, raw):
    path = tmp_path / "config"
    path.write_text(raw)
    with pytest.raises(VkfError, match="AUDIO_CONFIG") as error:
        load_audio_config(path)
    assert "fixture-file-secret" not in "".join(traceback.format_exception(error.value))


def test_legacy_explicit_config_and_missing_default(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert load_audio_config(None).adapters == []
    with pytest.raises(VkfError, match="AUDIO_CONFIG"):
        load_audio_config(tmp_path / "missing")
    path = tmp_path / "old-audio.json"
    path.write_text(json.dumps(config_data(tmp_path)["audio"]))
    monkeypatch.setenv("TEST_SPEECH_KEY", "fixture-environment-secret")
    assert resolve_credentials(load_audio_config(path).adapters[0]) == {
        "TEST_SPEECH_KEY": "fixture-environment-secret",
    }


def test_config_cli_is_redacted_and_blank_value_overrides_environment(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert main(["audio", "config", "init"]) == 0
    path = Path(json.loads(capsys.readouterr().out)["configPath"])
    data = config_data(tmp_path)
    path.write_text(json.dumps(data))
    assert main(["audio", "providers"]) == 0
    output = capsys.readouterr()
    assert "fixture-file-secret" not in output.out + output.err
    assert json.loads(output.out)[0]["readyToStart"]
    data["credentials"]["TEST_SPEECH_KEY"] = ""
    path.write_text(json.dumps(data))
    monkeypatch.setenv("TEST_SPEECH_KEY", "fixture-environment-secret")
    assert main(["audio", "providers"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["missingCredentialEnv"] == ["TEST_SPEECH_KEY"]
