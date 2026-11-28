import json
import os
import runpy
import subprocess
import sys

from speech_fixtures import speech_wav


GUARD = """
import sys
from importlib.abc import MetaPathFinder

class Guard(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        forbidden = ('project', 'build', 'timeline', 'delivery', 'worker', 'model.film')
        if any(fullname == 'vkf.' + name or fullname.startswith('vkf.' + name + '.') for name in forbidden):
            raise AssertionError(fullname)

sys.meta_path.insert(0, Guard())
"""


def test_independent_speech_cli(tmp_path):
    from vkf.common.media_tools import MediaTools

    tools = MediaTools.resolve()
    env = {**os.environ, "PATH": str(tmp_path), "FFMPEG_PATH": str(tools.ffmpeg), "FFPROBE_PATH": str(tools.ffprobe)}
    script = GUARD + "\nimport runpy\nrunpy.run_module('vkf.audio', run_name='__main__', alter_sys=True)"
    command = [sys.executable, "-c", script]
    task = tmp_path / "task"
    result = subprocess.run([*command, "status", str(task)], env=env, text=True, capture_output=True, check=True)
    assert json.loads(result.stdout) == [] and not task.exists()
    subprocess.run([*command, "--help"], env=env, capture_output=True, check=True)
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"requestId": "note", "language": "zh-CN",
                                  "phrases": [{"id": "p", "speechText": "说明"}]}))
    audio = speech_wav(tmp_path / "note.wav")
    result = subprocess.run([*command, "prepare", str(task), "--request", str(request), "--file", str(audio)],
                            env=env, text=True, capture_output=True, check=True)
    assert json.loads(result.stdout)["audioReady"]
