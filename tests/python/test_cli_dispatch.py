import json
import os
import subprocess
import sys

from test_speech_independence import GUARD


def test_root_commands_are_lazy(tmp_path):
    script = GUARD + "\nfrom vkf.cli import main\nraise SystemExit(main())"
    command = [sys.executable, "-c", script]
    env = {**os.environ, "PATH": str(tmp_path)}
    subprocess.run([*command, "--help"], env=env, capture_output=True, check=True)
    subprocess.run([*command, "music", "search", "--help"], env=env, capture_output=True, check=True)
    task = tmp_path / "no-film"
    result = subprocess.run([*command, "speech", "status", str(task)], env=env, capture_output=True, check=True)
    assert json.loads(result.stdout) == [] and not task.exists()


def test_compile_project_matches_cli(project, capsys):
    from vkf.cli import main
    from vkf.project.timeline import compile_project

    result = compile_project(project)
    files = [project / "timeline.json", project / "subtitles.srt"]
    before = [path.read_bytes() for path in files]
    assert main(["timeline", str(project)]) == 0
    assert json.loads(capsys.readouterr().out) == result
    assert [path.read_bytes() for path in files] == before
