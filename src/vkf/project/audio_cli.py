from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from pydantic import ValidationError

from . import project_error
from .audio import adopt_speech, bind_candidates, prepare_audio
from ..audio.config import init_audio_config, load_audio_config, resolve_credentials
from ..audio.jobs import list_audio_jobs
from ..audio.models import PrepareOptions
from ..audio.candidates import read_speech_candidate


def register_audio_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    audio = commands.add_parser("audio", help="Prepare and bind narration candidates")
    operations = audio.add_subparsers(dest="audio_operation", required=True)
    config = operations.add_parser("config", help="Manage private local audio configuration")
    config_operations = config.add_subparsers(dest="config_operation", required=True)
    init = config_operations.add_parser("init", help="Create a private empty configuration without overwriting")
    init.add_argument("--config", type=Path)
    providers = operations.add_parser("providers", help="List configured provider and aligner commands")
    providers.add_argument("--config", type=Path)
    prepare = operations.add_parser("prepare", help="Generate, import, or realign narration")
    bind = operations.add_parser("bind", help="Apply aligned candidates using draft CAS")
    status = operations.add_parser("status", help="Read project audio job status")
    for command in (prepare, bind, status):
        command.add_argument("project", type=Path)
    prepare.add_argument("--segment", action="append", required=True)
    source = prepare.add_mutually_exclusive_group(required=True)
    source.add_argument("--preset")
    source.add_argument("--file", type=Path)
    source.add_argument("--candidate")
    alignment = prepare.add_mutually_exclusive_group()
    alignment.add_argument("--aligner")
    alignment.add_argument("--evidence", type=Path)
    prepare.add_argument("--config", type=Path)
    attempt = prepare.add_mutually_exclusive_group()
    attempt.add_argument("--regenerate", action="store_true")
    attempt.add_argument("--retry-unknown")
    bind.add_argument("--candidate", action="append", required=True)
    bind.add_argument("--expected", required=True)
    bind.add_argument("--from", dest="task_dir", type=Path)
    bind.add_argument("--segment")
    bind.add_argument("--phrase-map", type=Path)


def run_audio_command(args: argparse.Namespace) -> int:
    operation = args.audio_operation
    if operation == "config":
        print(json.dumps({"configPath": str(init_audio_config(args.config))}))
    elif operation == "providers":
        config = load_audio_config(args.config)
        result = []
        for kind, entries in (("speech", config.adapters), ("alignment", config.aligners)):
            for item in entries:
                executable = Path(item.command[0])
                command = str(item.cwd / executable) if executable.parent != Path(".") or "/" in item.command[0] else str(executable)
                credentials = resolve_credentials(item)
                missing = [key for key in item.credential_env if key not in credentials]
                result.append({"id": item.provider_id, "kind": kind, "missingCredentialEnv": missing,
                               "readyToStart": not missing and item.cwd.is_dir() and bool(shutil.which(command))})
        print(json.dumps(result))
    elif operation == "status":
        jobs = list_audio_jobs(args.project.resolve(strict=True))
        print(json.dumps([job.model_dump(by_alias=True, mode="json") for job in jobs], ensure_ascii=False))
    elif operation == "bind":
        if args.task_dir is None:
            if args.segment is not None or args.phrase_map is not None:
                raise project_error("AUDIO_OPTIONS", "audio bind", "Segment and phrase map require --from")
            draft = bind_candidates(args.project, args.candidate, args.expected)
        else:
            if len(args.candidate) != 1 or args.segment is None:
                raise project_error("AUDIO_OPTIONS", "audio bind", "Cross-root adoption requires one candidate and --segment")
            candidate_id = args.candidate[0]
            if args.phrase_map is None:
                candidate = read_speech_candidate(args.task_dir, candidate_id)
                phrase_map = {phrase.id: phrase.id for phrase in candidate.request.phrases}
            else:
                try:
                    phrase_map = json.loads(args.phrase_map.read_bytes())
                    if not isinstance(phrase_map, dict) or not all(isinstance(value, str) for value in phrase_map.values()):
                        raise ValueError
                except (OSError, ValueError) as exc:
                    raise project_error("AUDIO_OPTIONS", args.phrase_map, "Expected a JSON object mapping phrase IDs") from exc
            draft = adopt_speech(args.project, args.task_dir, candidate_id, args.segment, phrase_map, args.expected)
        print(json.dumps({"draftHash": draft.sha256}))
    elif operation == "prepare":
        try:
            options = PrepareOptions(
                segment_ids=args.segment, preset_path=args.preset, audio_file=args.file, candidate_id=args.candidate,
                config_path=args.config, aligner_id=args.aligner, evidence_file=args.evidence,
                retry_unknown_job_id=args.retry_unknown, regenerate=args.regenerate,
            )
        except ValidationError as exc:
            raise project_error("AUDIO_OPTIONS", "audio prepare", str(exc)) from exc
        report = prepare_audio(args.project, options)
        print(report.model_dump_json(by_alias=True))
        for row in report.items:
            for diagnostic in row.diagnostics:
                print(f"{diagnostic.code} {row.segment_id}: {diagnostic.message}", file=sys.stderr)
        return 0 if all(item.state == "ready" for item in report.items) else 1
    return 0
