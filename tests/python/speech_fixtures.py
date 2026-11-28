from pathlib import Path

from factories import write_test_pcm


def speech_wav(path: Path) -> Path:
    write_test_pcm(path, samples=3210)
    return path


def speech_config(tmp_path: Path, *, provider: str = "fixture", record: bool = False):
    import json
    import sys

    fixtures = Path(__file__).resolve().parents[1] / "fixtures/audio"
    log = tmp_path / "provider-calls.txt"
    config = tmp_path / "speech-config.json"
    preset = tmp_path / "speech-voice.json"
    command = [sys.executable, str(fixtures / "fake_adapter.py")]
    if record:
        command.extend(("--record", str(log)))
    config.write_text(json.dumps({
        "audio": {
            "adapters": [{"providerId": provider, "command": command, "cwd": str(tmp_path),
                          "timeoutSeconds": 5, "credentialEnv": ["VKF_FAKE_CREDENTIAL"] if record else [],
                          "endpoint": "test"}],
            "aligners": [
                {"providerId": "fixture-align", "command": [sys.executable, str(fixtures / "fake_aligner.py")],
                 "cwd": str(tmp_path), "timeoutSeconds": 5, "credentialEnv": [], "endpoint": "test"},
                {"providerId": "broken-align", "command": [sys.executable, "-c", "raise SystemExit(1)"],
                 "cwd": str(tmp_path), "timeoutSeconds": 5, "credentialEnv": [], "endpoint": "test"},
            ],
        },
        "credentials": {"VKF_FAKE_CREDENTIAL": "SENTINEL_ONLY_FOR_TEST"} if record else {},
    }))
    preset.write_text(json.dumps({
        "schemaVersion": 1, "providerId": provider, "model": "fixture", "voice": "voice", "language": "zh-CN",
        "providerOptions": {},
    }))
    return config, preset, log
