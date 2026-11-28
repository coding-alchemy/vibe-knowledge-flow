"""Verify the current candidate in a clean macOS copy with loopback-only tests."""

import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
from hashlib import file_digest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    ".node-version", ".python-version", "package.json", "package-lock.json", "pyproject.toml",
    "uv.lock", "tsconfig.json", "vitest.config.ts", "scripts/frozen_entry.py",
    "scripts/generate-contracts.mjs", "scripts/verify-clean-copy.py", "scripts/verify-modular-workflow.py",
)
DIRECTORIES = ("assets/fonts", "assets/themes", "contracts", "renderer", "src/vkf",
               "tests/python", "tests/fixtures/refactor", "tests/fixtures/audio", "tests/fixtures/modular",
               "audio-plugins/qwen3-tts", "audio-plugins/alignment")
LOCKS = ("uv.lock", "package-lock.json")
ENV = (
    "PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "FFMPEG_PATH", "FFPROBE_PATH",
    "PLAYWRIGHT_BROWSERS_PATH", "UV_CACHE_DIR", "npm_config_cache",
)
UV_RUN = ("uv", "run", "--locked", "--no-sync")
CHECKS = (
    ("uv", "lock", "--check"),
    ("uv", "lock", "--check", "--project", "audio-plugins/qwen3-tts"),
    ("uv", "lock", "--check", "--project", "audio-plugins/alignment"),
    (*UV_RUN, "pytest", "tests/python", "-k",
     "not test_music_portable_and_tamper and not test_modular_portable_without_origin", "-q"),
    (*UV_RUN, "mypy", "src/vkf"),
    (*UV_RUN, "python", "-m", "vkf.contracts", "--check"),
    ("npm", "run", "contracts:check"),
    ("npm", "run", "typecheck"),
    ("npm", "test"),
)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def copy_candidate(destination: Path) -> None:
    def copy_file(source: Path, target: Path) -> None:
        relative = source.relative_to(ROOT)
        if any((ROOT / parent).is_symlink() for parent in (relative, *relative.parents)):
            raise ValueError(f"Unexpected symbolic link: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    for name in FILES:
        copy_file(ROOT / name, destination / name)
    for name in DIRECTORIES:
        for directory, subdirs, files in os.walk(ROOT / name):
            subdirs[:] = [item for item in subdirs if not item.startswith(".") and item not in {
                "projects", "node_modules", "__pycache__",
            } and not item.endswith(".egg-info")]
            for file in files:
                if not file.startswith(".") and not file.endswith((".pyc", ".pyo")):
                    source = Path(directory) / file
                    copy_file(source, destination / source.relative_to(ROOT))


def loopback_profile() -> str:
    skills = Path.home() / ".codex/skills"
    blocked = " ".join(f"(subpath {json.dumps(str(path), ensure_ascii=False)})" for path in (ROOT, skills, Path.home() / ".config/vibe_config"))
    return f"""(version 1)
(allow default)
(deny file-read* {blocked})
(deny network*)
(allow network-bind (local ip "localhost:*"))
(allow network-inbound (local ip "localhost:*"))
(allow network-outbound (remote ip "localhost:*"))
"""


_MUSIC_EVIDENCE = ("music-standalone.json", "music-workflow.json", "music-appearances/index.json")


def _verify_music_evidence(output: Path) -> None:
    standalone, workflow, appearances = [json.loads((output / name).read_bytes()) for name in _MUSIC_EVIDENCE]
    if (standalone["independent"] is not True or len(standalone["inputSha256"]) != 64
            or set(standalone["api"]) != {"bgm.wav", "music-credits.md", "result.json"}
            or standalone["api"] != standalone["cli"]):
        raise ValueError("Independent music API and CLI evidence differs")
    if (workflow["sourcePngs"] != workflow["portablePngs"] or len(workflow["sourcePngs"]) != 3
            or workflow["sourceMedia"] != workflow["portableMedia"]
            or set(workflow["sourceMedia"]) != {"mix.wav", "video.mp4", "subtitles.srt", "music-credits.md"}
            or workflow["sourceAssets"] != workflow["portableAssets"] or len(workflow["sourceAssets"]) < 4
            or workflow["range"] != {"startFrame": 1, "endFrame": 4}
            or workflow["decoded"] is not True or workflow["isolated"] is not True
            or workflow["audioChannels"] != 2 or workflow["providerCalls"] != 0
            or "(deny network*)" not in workflow["sandbox"]):
        raise ValueError("Expected actual isolated mixed-audio rerender and intact assets")
    checks = appearances["checks"]
    combinations = {(check["theme"], check["color"], check["width"], check["frame"]) for check in checks}
    expected = {(theme, color, width, 2) for width in (390, 1280) for theme, color in (
        ("warm-paper", "#f5eddf"), ("clear-diagram", "#ffffff"), ("warm-paper", "#E8F0F8"),
    )}
    if (len(checks) != 6 or combinations != expected or len({item["buildId"] for item in checks}) != 3
            or {item["audioSha256"] for item in checks} != {workflow["sourceMedia"]["mix.wav"]}):
        raise ValueError("Expected the same mixed candidate in all six appearance screenshots")
    for check in checks:
        if Path(check["file"]).name != check["file"] or digest(
            output / "music-appearances" / check["file"]
        ) != check["sha256"]:
            raise ValueError("Music appearance screenshot hash mismatch")


def _verify_modular_evidence(output: Path) -> Path:
    path = output / "modular-portable.json"
    report = json.loads(path.read_bytes())
    if (report["sourcePngs"] != report["portablePngs"] or len(report["sourcePngs"]) != 60
            or report["sourceMedia"] != report["portableMedia"]
            or set(report["sourceMedia"]) != {"video.mp4", "mix.wav", "subtitles.srt", "music-credits.md"}
            or report["sourceAssets"] != report["portableAssets"] or not report["sourceAssets"]
            or report["range"] != {"startFrame": 0, "endFrame": 60}
            or not report["isolated"] or not report["synthetic"]):
        raise ValueError("Expected isolated modular media and asset equality")
    appearances = report["appearances"]
    expected = {
        (theme, color, frame, width) for theme, color in (
            ("warm-paper", "#f5eddf"), ("clear-diagram", "#ffffff"), ("warm-paper", "#E8F0F8"),
        ) for frame in (0, 15, 29, 59) for width in (390, 1280)
    }
    actual = {(item["theme"], item["background"], item["frame"], item["width"]) for item in appearances}
    if len(appearances) != len(expected) or actual != expected or len({item["buildId"] for item in appearances}) != 3:
        raise ValueError("Expected 24 modular appearance screenshots across three builds")
    for item in appearances:
        if (Path(item["file"]).name != item["file"]
                or digest(output / "modular-appearances" / item["file"]) != item["sha256"]):
            raise ValueError("Modular appearance screenshot hash mismatch")
    return path


def verify(output: Path, checkout: Path, sandbox: str, modular_baseline: Path | None) -> None:
    env = {key: os.environ[key] for key in ENV if key in os.environ}
    env["PATH"] = os.pathsep.join(path for path in env["PATH"].split(os.pathsep)
                                  if Path(path).is_absolute() and not Path(path).resolve().is_relative_to(ROOT))
    results: list[dict[str, object]] = []
    report = {
        "syntheticOnly": True, "platform": platform.platform(),
        "lockSha256": {name: digest(checkout / name) for name in LOCKS},
        "checks": results,
    }

    def record() -> None:
        (output / "checks.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    def run(phase: str, command: tuple[str, ...], prefix: tuple[str, ...] = ()) -> None:
        log = f"{len(results) + 1:02d}-{phase}.log"
        print(f"{phase} · {' '.join(command)}", flush=True)
        started = time.monotonic()
        with (output / log).open("wb") as stream:
            result = subprocess.run([*prefix, *command], cwd=checkout, env=env,
                                    stdout=stream, stderr=subprocess.STDOUT, check=False)
        results.append({
            "phase": phase, "command": command, "exitCode": result.returncode,
            "seconds": round(time.monotonic() - started, 3), "log": log,
        })
        record()
        result.check_returncode()

    run("prepare", ("uv", "--version"))
    run("prepare", ("node", "--version"))
    run("prepare", ("npm", "--version"))
    run("prepare", ("uv", "sync", "--locked", "--offline"))
    run("prepare", ("npm", "ci", "--offline", "--no-audit", "--no-fund"))
    run("prepare", ("npm", "exec", "--", "playwright", "--version"))

    # macOS ps is setuid and sandbox-exec rejects it. Recovery tests need
    # process ancestry and zombie status, so prepare a copy without setuid.
    ps = checkout / ".test-tools/ps"
    ps.parent.mkdir()
    shutil.copyfile("/bin/ps", ps)
    ps.chmod(0o755)
    run("prepare", ("/usr/bin/codesign", "--force", "--sign", "-", str(ps)))
    env["PATH"] = str(ps.parent) + os.pathsep + env["PATH"]

    profile = output / "loopback.sb"
    profile.write_text(loopback_profile(), encoding="utf-8")
    env.update(UV_OFFLINE="1", npm_config_offline="true", VKF_VERIFY_EVIDENCE=str(output))
    prefix = (sandbox, "-f", str(profile))
    for command in CHECKS:
        run("test", command, prefix)

    # macOS forbids applying a second profile from within sandbox-exec.
    # This test prepares synthetic inputs and offline dependencies, then starts
    # the portable launcher under its own stricter file and network profile.
    env["VKF_VERIFY_ORIGIN"] = str(ROOT)
    run("test", (*UV_RUN, "pytest", "tests/python/test_music_portable.py", "-k",
                 "test_music_portable_and_tamper", "-q"))
    run("test", (*UV_RUN, "pytest", "tests/python/test_modular_portable.py", "-q"))

    extra = [_verify_modular_evidence(output)]
    if modular_baseline is not None:
        copied = output / "historical-baseline"
        shutil.copytree(modular_baseline, copied)
        run("test", (*UV_RUN, "python", "scripts/verify-modular-workflow.py", "verify-legacy",
                     "--baseline", str(copied), "--output", str(output / "legacy")), prefix)
        legacy = output / "legacy/legacy.json"
        historical = json.loads(legacy.read_bytes())
        if (historical["baselineSha256"] != digest(copied / "baseline.json")
                or [case["project"] for case in historical["cases"]] != ["silent", "narration", "mixed"]):
            raise ValueError("Historical compatibility evidence is incomplete")
        extra.append(legacy)

    workflow = output / "workflow.json"
    appearances = output / "appearances/index.json"
    workflow_data = json.loads(workflow.read_bytes())
    appearance_data = json.loads(appearances.read_bytes())
    if not (workflow_data["sourcePngs"] == workflow_data["portablePngs"]
            and len(workflow_data["sourcePngs"]) == 60
            and workflow_data["sourceMedia"] == workflow_data["portableMedia"]
            and len(appearance_data["checks"]) == 24):
        raise ValueError("Expected actual workflow and appearance evidence")
    for check in appearance_data["checks"]:
        if digest(appearances.parent / check["file"]) != check["sha256"]:
            raise ValueError("Appearance screenshot hash mismatch")
    audio = output / "audio-workflow.json"
    audio_data = json.loads(audio.read_bytes())
    audio_appearances = output / "audio-appearances/index.json"
    audio_checks = json.loads(audio_appearances.read_bytes())["checks"]
    if not (audio_data["sourcePngs"] == audio_data["portablePngs"]
            and len(audio_data["sourcePngs"]) == 3
            and audio_data["sourceMedia"] == audio_data["portableMedia"]
            and set(audio_data["sourceMedia"]) == {"narration.wav", "subtitles.srt", "video.mp4"}
            and len(audio_checks) == 6):
        raise ValueError("Expected actual narrated rerender and appearance evidence")
    for check in audio_checks:
        if digest(audio_appearances.parent / check["file"]) != check["sha256"]:
            raise ValueError("Narration appearance screenshot hash mismatch")
    _verify_music_evidence(output)
    report.update(toolchain=workflow_data["toolchain"], evidenceSha256={
        path.relative_to(output).as_posix(): digest(path) for path in (
            workflow, appearances, audio, audio_appearances, *(output / name for name in _MUSIC_EVIDENCE), *extra,
        )
    })
    record()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New directory outside the repository")
    parser.add_argument("--modular-baseline", type=Path, help="Captured pre-refactor synthetic baseline")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT):
        parser.error("--output must be outside the original repository")
    baseline = args.modular_baseline.resolve() if args.modular_baseline is not None else None
    if baseline is not None and (output.is_relative_to(baseline) or not (baseline / "baseline.json").is_file()):
        parser.error("--modular-baseline must contain baseline.json and be separate from --output")
    sandbox = shutil.which("sandbox-exec")
    if platform.system() != "Darwin" or sandbox is None:
        parser.error("The loopback-only clean-copy verifier requires macOS sandbox-exec")
    try:
        output.mkdir(parents=True, exist_ok=False)
        with tempfile.TemporaryDirectory(prefix="vkf-clean-copy-") as directory:
            checkout = Path(directory).resolve()
            copy_candidate(checkout)
            verify(output, checkout, sandbox, baseline)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Verification failed: {exc}\nEvidence directory: {output}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
