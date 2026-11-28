import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

from music_fixtures import music_source
from test_music_assets import adopt
from test_music_render import request


def test_standalone_music_without_workflow(tmp_path):
    root = tmp_path / "assets"
    asset = adopt(*music_source(tmp_path / "source", [(300, -120)] * 3200), root)
    req = tmp_path / "request.json"
    req.write_text(request(asset).model_dump_json(by_alias=True))
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    (isolated / "sitecustomize.py").write_text("""
import sys
class NoWorkflow:
    def find_spec(self, name, *args):
        forbidden = ("project", "timeline", "build", "delivery", "worker", "audio", "model.film")
        if any(name == f"vkf.{part}" or name.startswith(f"vkf.{part}.") for part in forbidden):
            raise AssertionError(name)
sys.meta_path.insert(0, NoWorkflow())
""")
    env = os.environ.copy()
    for key in list(env):
        if key.endswith(("_KEY", "_TOKEN")) or key.startswith("PLAYWRIGHT"):
            del env[key]
    env.update({"PATH": "", "HOME": str(isolated), "PYTHONPATH": str(isolated)})
    code = """from pathlib import Path
import sys
from vkf.music.models import MusicRequest
from vkf.music.render import render_music
request, root, output = map(Path, sys.argv[1:])
render_music(MusicRequest.model_validate_json(request.read_bytes()), root, output)
"""
    subprocess.run([sys.executable, "-c", code, str(req), str(root), "api"], cwd=isolated, env=env, check=True)
    subprocess.run([sys.executable, "-m", "vkf.music", "render", "--request", str(req), "--asset-root", str(root),
                    "--output", "cli"], cwd=isolated, env=env, check=True)
    subprocess.run([sys.executable, "-m", "vkf", "music", "render", "--request", str(req), "--asset-root", str(root),
                    "--output", "root"], cwd=isolated, env=env, check=True)
    outputs = {kind: {name: sha256((isolated / kind / name).read_bytes()).hexdigest()
                      for name in ("bgm.wav", "music-credits.md", "result.json")} for kind in ("api", "cli", "root")}
    assert outputs["api"] == outputs["cli"] == outputs["root"]
    if target := os.getenv("VKF_VERIFY_EVIDENCE"):
        (Path(target) / "music-standalone.json").write_text(json.dumps({
            **outputs, "inputSha256": sha256(req.read_bytes()).hexdigest(), "independent": True,
        }, indent=2) + "\n")
