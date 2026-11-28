import json

from test_audio_binding import audio_setup
from vkf.cli import main
from vkf.project.edit import read_draft


def test_audio_cli_workflow(project, tmp_path, capsys):
    _, config = audio_setup(project, tmp_path)
    assert main(["audio", "prepare", str(project), "--segment", "first", "--preset", "voice.json",
                 "--config", str(config)]) == 1
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report["items"][0]["state"] == "needs-alignment"
    assert "ALIGNMENT_REQUIRED" in captured.err
    assert main(["audio", "status", str(project)]) == 0
    jobs = json.loads(capsys.readouterr().out)
    assert len(jobs) == 1 and jobs[0]["state"] == "succeeded"
    assert read_draft(project).sha256 == report["draftHash"]
    assert main(["capabilities"]) == 0
    caps = json.loads(capsys.readouterr().out)
    assert caps["speechSynthesis"] and caps["recordedNarration"]
    assert caps["backgroundMusic"] and not caps["soundEffects"]


def test_alignment_unknown_reports_retryable_job(project, tmp_path, capsys):
    import sys
    from factories import write_test_pcm

    _, config = audio_setup(project, tmp_path)
    data = json.loads(config.read_bytes())
    data["aligners"] = [{
        "providerId": "unknown-aligner", "command": [sys.executable, "-c", "raise SystemExit(1)"],
        "cwd": str(tmp_path), "timeoutSeconds": 5, "credentialEnv": [], "endpoint": "test",
    }]
    config.write_text(json.dumps(data))
    source = tmp_path / "audio.wav"
    write_test_pcm(source, samples=3210)
    argv = ["audio", "prepare", str(project), "--segment", "first", "--file", str(source),
            "--aligner", "unknown-aligner", "--config", str(config)]
    assert main(argv) == 1
    first = json.loads(capsys.readouterr().out)["items"][0]
    assert first["state"] == "unknown" and first["candidateId"]
    assert main(argv) == 1
    assert json.loads(capsys.readouterr().out)["items"][0]["jobId"] == first["jobId"]
    assert main([*argv, "--retry-unknown", first["jobId"]]) == 1
    assert json.loads(capsys.readouterr().out)["items"][0]["jobId"] != first["jobId"]
