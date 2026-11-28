"""Capture and verify synthetic compatibility evidence for the modular workflow."""

import argparse
import json
import subprocess
import sys
from hashlib import file_digest, sha256
from pathlib import Path
from shutil import copyfile, copytree

ROOT = Path(__file__).resolve().parents[1]


def hashes(root: Path) -> dict[str, str]:
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            with path.open("rb") as stream:
                files[path.relative_to(root).as_posix()] = file_digest(stream, "sha256").hexdigest()
    return files


def capture_baseline(output: Path) -> None:
    from vkf.build.models import BuildOptions, canonical_json
    from vkf.build.run import run_build
    from vkf.build.runtime import _REQUIRED
    from vkf.delivery.publish import publish_build, verify_export
    from vkf.delivery.review import KINDS, ReviewRecord, narration_review_context, save_review
    from vkf.model.common import FrameRange

    sys.path.insert(0, str(ROOT / "tests/python"))
    from factories import make_audio_project, make_drawing_project
    from music_fixtures import music_project

    if output.is_relative_to(ROOT):
        raise ValueError("Baseline output must be outside the checkout")
    if (ROOT / "src/vkf/common").exists():
        raise ValueError("Capture from the pre-refactor checkout")
    runtime_paths = ("src/vkf", "assets", "contracts", "renderer", "scripts/frozen_entry.py",
                     "pyproject.toml", "uv.lock", "package.json", "package-lock.json")
    if subprocess.check_output(["git", "status", "--porcelain", "--", *runtime_paths], cwd=ROOT):
        raise ValueError("Pre-refactor runtime must match the captured Git revision")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    output.mkdir(parents=True, exist_ok=False)
    copyfile(__file__, output / "capture.py")
    source_tree = hashes(ROOT / "src/vkf")
    cases = []
    for name, end, audio in (("silent", 8, None), ("narration", 5, "narration.wav"), ("mixed", 5, "mix.wav")):
        project = output / name
        if name == "silent":
            make_drawing_project(project)
        elif name == "narration":
            make_audio_project(project, total_samples=3210)
        else:
            music_project(project, narration=True)
        span = FrameRange(start_frame=0, end_frame=end)
        build = run_build(project, BuildOptions(range=span))
        directory = project / "builds" / build.build_id
        if (build.media is None or build.media.decode_errors or build.media.frame_count != end
                or (directory / "runtime/src/vkf/common").exists()):
            raise ValueError(f"Invalid historical build: {name}")
        narration = narration_review_context(directory, build)
        for kind in KINDS:
            context = narration if kind == "av" else None
            save_review(project, ReviewRecord(
                build_id=build.build_id, revision_id=build.revision_id, kind=kind, range=span,
                entity_ids=[], phrase_ids=["spoken"] if context else [],
                decision="pass", reviewer="fixture", reviewed_at="2026-11-13T00:00:00Z",
                notes="Synthetic compatibility fixture",
                **({"audio_sha256": context.audio_sha256} if context else {}),
            ))
        export = publish_build(project, build.build_id).export_dir
        verify_export(export)
        artifacts = hashes(directory)
        media = [audio or "silence.wav", "video.mp4", "subtitles.srt"]
        frames = {ref.path: artifacts[ref.path] for ref in build.stages["frames"].output_refs
                  if ref.path.endswith(".png")}
        if len(frames) != end:
            raise ValueError(f"Historical frames missing: {name}")
        cases.append({
            "project": name, "buildId": build.build_id, "revisionId": build.revision_id,
            "range": span.model_dump(by_alias=True), "runtimeSha256": build.toolchain.runtime_sha256,
            "runtimeManifest": json.loads((directory / "runtime.json").read_bytes()),
            "media": {path: artifacts[path] for path in media}, "frames": frames,
            "artifacts": artifacts, "export": export.relative_to(output).as_posix(),
            "exportFiles": hashes(export), "decoded": True,
        })
    report = {"commit": commit, "required": list(_REQUIRED), "sourceFiles": source_tree,
              "sourceTreeSha256": sha256(canonical_json(source_tree)).hexdigest(), "cases": cases}
    (output / "baseline.json").write_bytes(canonical_json(report) + b"\n")
    print(output / "baseline.json")


def verify_legacy(baseline: Path, output: Path) -> None:
    from vkf.build.models import canonical_json
    from vkf.build.resume import resume_build
    from vkf.build.runtime import _REQUIRED
    from vkf.delivery.publish import verify_export
    from vkf.project.edit import read_draft, save_draft

    if (output.is_relative_to(ROOT) or output.is_relative_to(baseline)
            or baseline.is_relative_to(output)):
        raise ValueError("Choose a separate output directory outside the checkout and baseline")
    raw = (baseline / "baseline.json").read_bytes()
    record = json.loads(raw)
    if (record["required"] != list(_REQUIRED)
            or sha256(canonical_json(record["sourceFiles"])).hexdigest() != record["sourceTreeSha256"]
            or [case["project"] for case in record["cases"]] != ["silent", "narration", "mixed"]):
        raise ValueError("Invalid baseline index")
    output.mkdir(parents=True, exist_ok=False)
    results = []
    for case in record["cases"]:
        source = baseline / case["project"]
        build_id = case["buildId"]
        frozen = source / "builds" / build_id
        exported = baseline / case["export"]
        old_runtime = frozen / "runtime/src/vkf"
        if ((old_runtime / "common").exists() or (old_runtime / "authoring").exists()
                or hashes(old_runtime) != record["sourceFiles"]
                or hashes(frozen) != case["artifacts"] or hashes(exported) != case["exportFiles"]):
            raise ValueError(f"Baseline files differ for {case['project']}")
        project = output / case["project"]
        copytree(source, project)
        directory = project / "builds" / build_id
        draft = read_draft(project)
        save_draft(project, draft.sha256, draft.film.model_copy(update={"project_id": "post-baseline-edit"}))
        first_frame = sorted(case["frames"])[0]
        (directory / first_frame).unlink()
        (directory / "video.mp4").unlink()
        rebuilt = resume_build(project, build_id)
        output_hashes = hashes(directory)
        media = {path: output_hashes[path] for path in case["media"]}
        frames = {path: output_hashes[path] for path in case["frames"]}
        runtime = json.loads((directory / "runtime.json").read_bytes())
        copied_export = project / exported.relative_to(source)
        verify_export(copied_export)
        if (media != case["media"] or frames != case["frames"] or runtime != case["runtimeManifest"]
                or rebuilt.toolchain.runtime_sha256 != case["runtimeSha256"]
                or rebuilt.revision_id != case["revisionId"]
                or hashes(copied_export) != case["exportFiles"]
                or hashes(frozen) != case["artifacts"] or hashes(exported) != case["exportFiles"]):
            raise ValueError(f"Legacy resume changed frozen identity or output for {case['project']}")
        results.append({"project": case["project"], "buildId": build_id, "runtimeSha256": rebuilt.toolchain.runtime_sha256,
                        "media": media, "frames": frames, "exportFiles": case["exportFiles"]})
    report = {"baselineCommit": record["commit"], "baselineSha256": sha256(raw).hexdigest(), "cases": results}
    (output / "legacy.json").write_bytes(canonical_json(report) + b"\n")
    print(output / "legacy.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture-baseline")
    capture.add_argument("--output", required=True, type=Path)
    legacy = commands.add_parser("verify-legacy")
    legacy.add_argument("--baseline", required=True, type=Path)
    legacy.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "capture-baseline":
        capture_baseline(args.output.resolve())
    else:
        verify_legacy(args.baseline.resolve(strict=True), args.output.resolve())


if __name__ == "__main__":
    main()
