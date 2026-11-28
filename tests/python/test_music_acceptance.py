import importlib.util
import json
from hashlib import sha256

import pytest

from vkf.build.runtime import RUNTIME_ROOT


def check(tmp_path):
    spec = importlib.util.spec_from_file_location("verify_clean_copy", RUNTIME_ROOT / "scripts/verify-clean-copy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._verify_music_evidence(tmp_path)


@pytest.mark.parametrize("variant", ["valid", "missing", "api-mismatch", "rerender-mismatch", "few", "bad-image"])
def test_music_acceptance_evidence(tmp_path, variant):
    digest = sha256(b"test").hexdigest()
    wrong = "0" * 64
    outputs = {"bgm.wav": digest, "music-credits.md": digest, "result.json": digest}
    index = {"api": outputs, "cli": outputs.copy(), "inputSha256": digest, "independent": True}
    if variant == "api-mismatch":
        index["cli"]["bgm.wav"] = wrong
    (tmp_path / "music-standalone.json").write_text(json.dumps(index))
    pngs = {f"{i:08}.png": digest for i in range(3)}
    media = {name: digest for name in ("mix.wav", "subtitles.srt", "video.mp4", "music-credits.md")}
    resources = {f"file-{i}": digest for i in range(4)}
    workflow = {
        "range": {"startFrame": 1, "endFrame": 4}, "decoded": True, "isolated": True,
        "audioChannels": 2, "providerCalls": 0, "sandbox": "(deny network*)",
        "sourcePngs": pngs, "portablePngs": pngs.copy(), "sourceMedia": media, "portableMedia": media,
        "sourceAssets": resources, "portableAssets": resources,
    }
    if variant == "rerender-mismatch":
        workflow["portablePngs"]["00000001.png"] = wrong
    if variant != "missing":
        (tmp_path / "music-workflow.json").write_text(json.dumps(workflow))
    directory = tmp_path / "music-appearances"
    directory.mkdir()
    checks = []
    for theme, color in [("warm-paper", "#f5eddf"), ("clear-diagram", "#ffffff"), ("warm-paper", "#E8F0F8")]:
        for width in [390, 1280]:
            file = f"{theme}-{color[1:]}-{width}.png"
            (directory / file).write_bytes(b"test")
            checks.append({"file": file, "sha256": digest, "theme": theme, "color": color,
                           "width": width, "frame": 2, "buildId": theme + color, "audioSha256": digest})
    if variant == "few":
        checks.pop()
    if variant == "bad-image":
        (directory / checks[-1]["file"]).write_bytes(b"broken")
    (directory / "index.json").write_text(json.dumps({"checks": checks}))
    if variant == "valid":
        check(tmp_path)
    else:
        with pytest.raises((OSError, ValueError)):
            check(tmp_path)
