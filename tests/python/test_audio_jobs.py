import json
import os
import subprocess
import sys
import time

from pathlib import Path

from vkf.audio.jobs import list_audio_jobs, run_job


def test_concurrent_same_key_and_unknown(project):
    code = """
import sys, time
from pathlib import Path
from vkf.audio.jobs import run_job

project = Path(sys.argv[1])
def submit(directory):
    (project / "submitted").open("a").write("call\\n")
    time.sleep(30)

print(run_job(project, "generate", "a" * 64, b"{}", submit).state, flush=True)
"""
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")}
    command = [sys.executable, "-c", code, str(project)]
    owner = subprocess.Popen(command, env=env, stdout=subprocess.PIPE)
    try:
        for _ in range(300):
            if (project / "submitted").exists():
                break
            time.sleep(0.01)
        else:
            raise AssertionError("Owner did not submit")
        second = subprocess.run(command, env=env, capture_output=True, check=True, timeout=5)
        assert second.stdout.strip() == b"running"
    finally:
        owner.kill()
        owner.communicate(timeout=5)
    third = subprocess.run(command, env=env, capture_output=True, check=True, timeout=5)
    assert third.stdout.strip() == b"unknown"
    assert (project / "submitted").read_text() == "call\n"
    assert [job.state for job in list_audio_jobs(project)] == ["unknown"]
    record, = (project / "audio/jobs").glob("*/job.json")
    assert json.loads(record.read_bytes())["state"] == "unknown"


def test_unknown_alignment_not_retried(project):
    from vkf.project import project_error

    calls = []

    def submit(directory):
        calls.append(directory)
        raise project_error("ADAPTER_UNKNOWN", directory, "Interrupted after submission")

    first = run_job(project, "align", "b" * 64, b"{}", submit)
    assert run_job(project, "align", "b" * 64, b"{}", submit).job_id == first.job_id
    assert len(calls) == 1
    assert run_job(project, "align", "b" * 64, b"{}", submit, retry=first.job_id).job_id != first.job_id
    assert len(calls) == 2
