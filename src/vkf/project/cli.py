import argparse
import json
import re
import sys
from pathlib import Path

from .audio_cli import register_audio_commands, run_audio_command
from ..build.models import BuildManifest, BuildOptions
from ..build.resume import resume_build
from ..model.capabilities import capabilities
from ..model.common import FrameRange, VkfError
from . import project_error
from .edit import init_project, read_draft, save_draft
from .importer import import_markdown
from .storyboard import publish_storyboard
from .timeline import compile_project


def _render_options(ranges: list[str], drafts: int) -> BuildOptions:
    if len(ranges) > 1 or drafts > 1:
        raise project_error("RENDER_OPTIONS_INVALID", "/render", "--range and --draft may each be supplied once")
    if not ranges:
        return BuildOptions(draft=bool(drafts))
    match = re.fullmatch(r"([0-9]{1,16}):([0-9]{1,16})", ranges[0])
    if match is not None:
        try:
            frame_range = FrameRange(start_frame=int(match[1]), end_frame=int(match[2]))
            return BuildOptions(range=frame_range, draft=bool(drafts))
        except ValueError:
            pass
    raise project_error("RENDER_RANGE_INVALID", "/range", "Expected a nonempty increasing START:END frame range")


def _build_paths(project: Path, manifest: BuildManifest) -> dict[str, str]:
    directory = project.resolve() / "builds" / manifest.build_id
    result = {"buildDir": str(directory)}
    if manifest.finished_at:
        for ref in manifest.outputs:
            if ref.path == "video.mp4":
                result["videoPath"] = str(directory / ref.path)
            elif ref.path == "subtitles.srt":
                result["subtitlePath"] = str(directory / ref.path)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vkf")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("capabilities", help="Report available audio capabilities")
    register_audio_commands(commands)
    migrate = commands.add_parser("migrate", help="Copy a silent v1 project to a new v2 directory")
    migrate.add_argument("source", type=Path)
    migrate.add_argument("--to", dest="destination", type=Path, required=True)
    init = commands.add_parser("init", help="Initialize a Film v2 project")
    source = commands.add_parser("import", help="Import local Markdown and images")
    save = commands.add_parser("save", help="Save a Film draft if its byte hash still matches")
    validate = commands.add_parser("validate", help="Check Film structure and references")
    storyboard = commands.add_parser("storyboard", help="Publish outline and storyboard for the draft")
    timeline = commands.add_parser("timeline", help="Compile the draft and write diagnostic timeline and SRT")
    render = commands.add_parser("render", help="Freeze and render an MP4")
    resume = commands.add_parser("resume", help="Continue a build using its frozen runtime")
    export = commands.add_parser("export", help="Publish a reviewed build and its portable project")
    select = commands.add_parser("select-export", help="Select an existing verified delivery")
    status = commands.add_parser("status", help="List v2 build attempts and their stages")
    render.add_argument("--range", action="append", default=[], metavar="START:END")
    render.add_argument("--draft", action="count", default=0)
    review = commands.add_parser("review", help="Record a review of a completed build")
    review.add_argument("--from", dest="record", type=Path, required=True)
    preview = commands.add_parser("preview", help="Serve a local preview of frozen builds")
    preview.add_argument("--port", type=int, default=0)
    for command in (init, source, save, validate, storyboard, timeline, render, resume, status, review, preview,
                    export, select):
        command.add_argument("project", type=Path)
    for command in (resume, export, select):
        command.add_argument("build_id")
    resume.add_argument("--retry-unknown", action="store_true", help=argparse.SUPPRESS)
    source.add_argument("markdown", type=Path)
    save.add_argument("--from", dest="candidate", type=Path, required=True)
    save.add_argument("--expected", required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "capabilities":
            print(capabilities().model_dump_json(by_alias=True))
        elif args.command == "audio":
            return run_audio_command(args)
        elif args.command == "migrate":
            from .migrate import migrate_v1

            report = migrate_v1(args.source, args.destination)
            print(report.model_dump_json(by_alias=True))
            return 0 if report.supported else 1
        elif args.command == "init":
            init_project(args.project)
            print("Initialized Film v2.")
        elif args.command == "import":
            print(import_markdown(args.project, args.markdown).model_dump_json(by_alias=True))
        elif args.command == "save":
            saved = save_draft(args.project, args.expected, args.candidate.read_bytes())
            print(json.dumps({"draftHash": saved.sha256}))
        elif args.command == "validate":
            read_draft(args.project)
            print("Film v2 is valid.")
        elif args.command == "storyboard":
            print(publish_storyboard(args.project).model_dump_json(by_alias=True))
        elif args.command == "timeline":
            print(json.dumps(compile_project(args.project)))
        elif args.command in {"render", "resume"}:
            if args.command == "render":
                from ..build.run import run_build

                manifest = run_build(args.project, _render_options(args.range, args.draft))
            else:
                if args.retry_unknown:
                    raise project_error("AUDIO_FEATURE_NOT_IMPLEMENTED", "/resume",
                                        "--retry-unknown belongs to audio prepare")
                manifest = resume_build(args.project, args.build_id)
            print(json.dumps({
                "buildId": manifest.build_id, "revisionId": manifest.revision_id,
                "range": manifest.range.model_dump(by_alias=True) if manifest.range else None,
                **_build_paths(args.project, manifest),
            }))
        elif args.command == "preview":
            from ..web.server import start_preview

            server = start_preview(args.project, args.port)
            print(server.url, flush=True)
            try:
                server.wait()
            except KeyboardInterrupt:
                return 130
            finally:
                server.close()
        elif args.command == "review":
            from ..delivery.review import parse_review, save_review

            record = save_review(args.project, parse_review(args.record.read_bytes()))
            print(record.model_dump_json(by_alias=True))
        elif args.command in {"export", "select-export"}:
            from ..delivery.publish import publish_build, select_export

            action = publish_build if args.command == "export" else select_export
            print(action(args.project, args.build_id).model_dump_json(by_alias=True))
        elif args.command == "status":
            from ..build.run import build_status

            print(json.dumps([
                {**manifest.model_dump(by_alias=True, mode="json"), **_build_paths(args.project, manifest)}
                for manifest in build_status(args.project)
            ]))
        return 0
    except VkfError as exc:
        for issue in exc.diagnostics:
            deficit = "" if issue.deficit_frames is None else f" deficitFrames={issue.deficit_frames}"
            print(f"{issue.code} {issue.path}: {issue.message} ids={json.dumps(issue.ids, ensure_ascii=False)}{deficit}",
                  file=sys.stderr)
    except OSError as exc:
        print(f"PROJECT_IO: {exc}", file=sys.stderr)
    except KeyboardInterrupt:
        print("BUILD_INTERRUPTED: Build interrupted by SIGINT", file=sys.stderr)
        return 130
    return 1
