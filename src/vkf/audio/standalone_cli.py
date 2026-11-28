"""Standalone voice preparation and read-only task status."""

import argparse
import sys
from pathlib import Path

from ..common.serialization import canonical_json, model_bytes
from ..model.common import VkfError
from .jobs import list_audio_jobs
from .speech import prepare_speech
from .task_models import SpeechOptions, SpeechTaskRequest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vkf speech", description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("task", type=Path)
    prepare.add_argument("--request", type=Path, required=True)
    source = prepare.add_mutually_exclusive_group(required=True)
    source.add_argument("--preset", type=Path)
    source.add_argument("--file", type=Path)
    source.add_argument("--candidate")
    timing = prepare.add_mutually_exclusive_group()
    timing.add_argument("--aligner")
    timing.add_argument("--evidence", type=Path)
    retry = prepare.add_mutually_exclusive_group()
    retry.add_argument("--retry-unknown")
    retry.add_argument("--regenerate", action="store_true")
    prepare.add_argument("--config", type=Path)
    status = commands.add_parser("status")
    status.add_argument("task", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.operation == "status":
            jobs = [job.model_dump(by_alias=True, mode="json") for job in list_audio_jobs(args.task)]
            print(canonical_json(jobs).decode())
            return 0
        request = SpeechTaskRequest.model_validate_json(args.request.read_bytes(), by_alias=True, by_name=False)
        report = prepare_speech(args.task, request, SpeechOptions(
            preset_path=args.preset, audio_file=args.file, candidate_id=args.candidate,
            config_path=args.config, aligner_id=args.aligner, evidence_file=args.evidence,
            retry_unknown_job_id=args.retry_unknown, regenerate=args.regenerate,
        ))
        print(model_bytes(report).decode())
        needs_timing = args.aligner is not None or args.evidence is not None
        return 0 if report.audio_ready and (not needs_timing or report.timing_ready) else 1
    except VkfError as exc:
        for issue in exc.diagnostics:
            print(f"{issue.code} {issue.path} {issue.message}", file=sys.stderr)
    except (OSError, ValueError):
        print("SPEECH_INPUT_INVALID Cannot read or validate speech inputs", file=sys.stderr)
    return 1
