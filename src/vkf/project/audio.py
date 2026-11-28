import re
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..audio.alignment import check_anchors
from ..audio.candidates import candidate_path as speech_candidate_path, checked_file, read_speech_candidate, verify_candidate_origin
from ..audio.config import load_audio_config
from ..audio.jobs import list_audio_jobs, read_audio_job
from ..audio.models import (
    AudioCandidate, AudioConfig, EvidenceDocument, JobRecord, PrepareItem, PrepareOptions, PrepareReport,
    phrase_fingerprint, speech_text,
)
from ..audio.speech import _PreparedSpeech, _generation, _prepare_request, _read_preset
from ..audio.task_models import SpeechOptions
from ..common.files import atomic_write, verify_published_files
from ..common.serialization import asset_ref, canonical_json, model_bytes
from ..model.audio import AnchorEvidence, AudioAsset, NarrationBinding, SpeechRequest
from ..model.common import AssetRef, Diagnostic, VkfError
from ..model.film import SpeechSegment
from . import project_error, resource_path
from .edit import Draft, _write_draft, read_draft
from .locking import project_lock


def candidate_path(project: Path, candidate_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", candidate_id):
        raise project_error("AUDIO_CANDIDATE_INVALID", candidate_id, "Invalid candidate identifier")
    return resource_path(project, Path(f"audio/candidates/{candidate_id}.json"))


def read_candidate(project: Path, candidate_id: str) -> AudioCandidate:
    path = candidate_path(project, candidate_id)
    try:
        candidate = AudioCandidate.model_validate_json(path.read_bytes(), by_alias=True, by_name=False)
        if candidate.candidate_id != candidate_id:
            raise ValueError("Candidate ID differs")
        source = read_audio_job(project, candidate.job_id)
        return verify_candidate_origin(project, candidate, source)
    except (OSError, ValueError) as exc:
        raise project_error("AUDIO_CANDIDATE_INVALID", path, "Cannot read audio candidate") from exc


def validate_recording(segment: SpeechSegment) -> NarrationBinding:
    binding = segment.recording
    if binding is None:
        raise project_error("ALIGNMENT_REQUIRED", segment.id, "Speech segment has no bound recording")
    speech_text(segment.phrases)
    if (binding.segment_id != segment.id or binding.phrase_ids != [phrase.id for phrase in segment.phrases]
            or binding.phrase_content_sha256 != phrase_fingerprint(segment.phrases)):
        raise project_error("RECORDING_STALE", segment.id, "Recording does not identify the current phrases")
    if binding.anchors is None:
        raise project_error("ALIGNMENT_REQUIRED", segment.id, "Recording has no timing evidence")
    if binding.audio.sample_rate != 48000 or binding.audio.channels != 1:
        raise project_error("RECORDING_INVALID", segment.id, "Recording is not mono 48 kHz audio")
    check_anchors(binding.audio, SpeechRequest(segment_id=segment.id, phrases=segment.phrases, language="und"),
                  binding.anchors.items)
    return binding


def prepare_audio(project: Path, options: PrepareOptions) -> PrepareReport:
    project = project.resolve(strict=True)
    config = (load_audio_config(options.config_path)
              if options.config_path is not None or options.preset_path is not None or options.aligner_id is not None
              else AudioConfig(adapters=[]))
    with project_lock(project, "write"):
        draft = read_draft(project)
        segments = _segments(draft)
        requests = []
        for id in options.segment_ids:
            if id not in segments:
                raise project_error("AUDIO_SEGMENT", id, "Expected an existing speech segment")
            requests.append(SpeechRequest(segment_id=id, phrases=segments[id].phrases,
                                          language=draft.film.settings.language))
        preset_path = None
        preset = None
        if options.preset_path is not None:
            preset_path = resource_path(project, Path(options.preset_path))
            raw, preset = _read_preset(preset_path)
            for request in requests:
                request.voice_preset_ref = asset_ref(options.preset_path, raw)
        previous = read_candidate(project, options.candidate_id) if options.candidate_id else None
    prior = None
    if previous is not None:
        if previous.request.segment_id != requests[0].segment_id:
            raise project_error("RECORDING_STALE", previous.candidate_id, "Candidate refers to another segment")
        source = next((job for job in list_audio_jobs(project) if job.job_id == previous.job_id), None)
        prior = _PreparedSpeech(previous.request, previous.preset, previous.result, [], [],
                                previous.diagnostics, source, "needs-alignment")
    for request in requests:
        speech_text(request.phrases)
    generation = _generation(config, preset, requests) if preset is not None else None
    task_options = SpeechOptions(
        preset_path=preset_path, audio_file=options.audio_file, candidate_id=options.candidate_id,
        config_path=options.config_path, aligner_id=options.aligner_id, evidence_file=options.evidence_file,
        retry_unknown_job_id=options.retry_unknown_job_id, regenerate=options.regenerate,
    )
    rows = []
    reused: dict[str, JobRecord] = {}
    for request in requests:
        item = _prepare_request(project, request, task_options, prior, config=config, generation=generation, reused=reused)
        assert item.source_job is not None
        status_job = item.source_job if item.state == "ready" else item.jobs[-1]
        if item.result is None:
            rows.append(PrepareItem(segment_id=request.segment_id, job_id=status_job.job_id,
                                    diagnostics=item.diagnostics, state=item.state))
            continue
        candidate = AudioCandidate.model_validate(dict(
            candidate_id=uuid4().hex, job_id=item.source_job.job_id, draft_hash=draft.sha256,
            request=item.request, result=item.result, diagnostics=item.diagnostics,
            **({"alignment_job_id": item.jobs[-1].job_id} if item.result.anchors is not None else {}),
            **({"preset": item.preset} if item.preset is not None else {}),
        ))
        state = item.state
        diagnostics = list(item.diagnostics)
        with project_lock(project, "write"):
            path = candidate_path(project, candidate.candidate_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, model_bytes(candidate))
            if read_draft(project).sha256 != draft.sha256:
                state = "conflict"
                diagnostics.append(Diagnostic(code="DRAFT_CONFLICT", path="film.json",
                                              message="Draft changed while preparing the candidate", ids=[]))
        rows.append(PrepareItem(
            segment_id=request.segment_id, job_id=status_job.job_id, candidate_id=candidate.candidate_id,
            state=state, listening_path=item.result.audio.path, diagnostics=diagnostics,
        ))
    return PrepareReport(draft_hash=draft.sha256, items=rows)


def _segments(draft: Draft) -> dict[str, SpeechSegment]:
    return {segment.id: segment for segment in draft.film.segments if isinstance(segment, SpeechSegment)}


def _draft_for_bind(project: Path, expected: str) -> Draft:
    draft = read_draft(project)
    if draft.sha256 != expected:
        raise project_error("DRAFT_CONFLICT", "film.json", "Draft changed; reload before binding")
    return draft


def _commit_bindings(
    project: Path, expected: str, bindings: Callable[[Draft], list[NarrationBinding]],
) -> Draft:
    from .resources import narration_resources

    with project_lock(project, "write"):
        draft = _draft_for_bind(project, expected)
        segments = _segments(draft)
        for binding in bindings(draft):
            target = segments[binding.segment_id]
            target.recording = binding
            narration_resources(project, validate_recording(target))
        return _write_draft(project, draft.film)


def _missing_candidate_timing(candidate_id: str, diagnostics: list[Diagnostic]) -> VkfError:
    required = project_error("ALIGNMENT_REQUIRED", candidate_id, "Candidate needs valid timing evidence before binding")
    return VkfError([*required.diagnostics, *(issue for issue in diagnostics if issue.code != "ALIGNMENT_REQUIRED")])


def bind_candidates(project: Path, candidate_ids: list[str], expected: str) -> Draft:
    project = project.resolve(strict=True)
    if not candidate_ids:
        raise project_error("AUDIO_CANDIDATE_INVALID", "audio bind", "At least one candidate is required")

    def bindings(draft: Draft) -> list[NarrationBinding]:
        segments = _segments(draft)
        seen = set()
        output = []
        for candidate_id in candidate_ids:
            candidate = read_candidate(project, candidate_id)
            target = segments.get(candidate.request.segment_id)
            if target is None or target.id in seen:
                raise project_error("AUDIO_CANDIDATE_INVALID", candidate_id, "Unknown or repeated target segment")
            if candidate.request.language != draft.film.settings.language:
                raise project_error("RECORDING_STALE", target.id, "Candidate language differs from the current draft")
            if candidate.result.anchors is None:
                raise _missing_candidate_timing(candidate.request.segment_id, candidate.diagnostics)
            seen.add(target.id)
            output.append(NarrationBinding(
                **candidate.result.model_dump(), segment_id=target.id,
                phrase_ids=[phrase.id for phrase in candidate.request.phrases],
            ))
        return output

    return _commit_bindings(project, expected, bindings)


def adopt_speech(
    project: Path, task_dir: Path, candidate_id: str, segment_id: str, phrase_map: dict[str, str], expected: str,
) -> Draft:
    project = project.resolve(strict=True)
    task_dir = task_dir.resolve(strict=True)
    draft = _draft_for_bind(project, expected)
    target = _segments(draft).get(segment_id)
    if target is None:
        raise project_error("AUDIO_SEGMENT", segment_id, "Expected an existing speech segment")
    candidate = read_speech_candidate(task_dir, candidate_id)
    result = candidate.result
    if result.anchors is None:
        raise _missing_candidate_timing(candidate_id, candidate.diagnostics)
    source_phrases = candidate.request.phrases
    target_ids = [phrase.id for phrase in target.phrases]
    if (candidate.request.language != draft.film.settings.language
            or set(phrase_map) != {phrase.id for phrase in source_phrases}
            or [phrase_map[phrase.id] for phrase in source_phrases] != target_ids
            or [phrase.speech_text for phrase in source_phrases] != [phrase.speech_text for phrase in target.phrases]):
        raise project_error("RECORDING_STALE", segment_id, "Candidate language, phrase map, or spoken phrases differ")
    refs: list[AssetRef] = []
    files: dict[Path, bytes] = {}
    for ref in candidate.files:
        data = checked_file(task_dir, ref).read_bytes()
        if sha256(data).hexdigest() != ref.sha256:
            raise project_error("INPUT_CHANGED", ref.path, "Speech dependency changed during adoption")
        path = Path("source") / ref.path
        files[path] = data
        refs.append(asset_ref(path.as_posix(), data))
    # The selected result identifies the active evidence among retained historical jobs.
    candidate_index = speech_candidate_path(task_dir, candidate_id).relative_to(task_dir)
    for name, data in {
        (Path("source") / candidate_index).as_posix(): model_bytes(candidate),
        "request.json": model_bytes(candidate.request),
        "phrase-map.json": canonical_json(phrase_map),
    }.items():
        files[Path(name)] = data
        refs.append(asset_ref(name, data))

    fingerprint = phrase_fingerprint(target.phrases)
    items = [item.model_copy(update={"phrase_id": phrase_map[item.phrase_id]}) for item in result.anchors.items]
    evidence = EvidenceDocument(method="manual", tool="verified-phrase-mapping",
                                audio_sha256=result.audio.sha256, phrase_content_sha256=fingerprint,
                                items=items, dependencies=refs)
    raw = model_bytes(evidence)
    files[Path("evidence.json")] = raw
    relative = Path("audio/adopted") / sha256(raw).hexdigest()
    audio = AudioAsset.model_validate(result.audio.model_dump() | {
        "path": (relative / "source" / result.audio.path).as_posix(),
    })
    binding = NarrationBinding(
        segment_id=target.id, phrase_ids=target_ids, audio=audio, phrase_content_sha256=fingerprint,
        anchors=AnchorEvidence(audio_sha256=audio.sha256, phrase_content_sha256=fingerprint, items=items,
                               provenance=asset_ref((relative / "evidence.json").as_posix(), raw)),
    )
    check_anchors(audio, SpeechRequest(segment_id=target.id, phrases=target.phrases,
                                      language=draft.film.settings.language), items)
    with TemporaryDirectory(dir=project, prefix=".speech-adopt-") as temporary:
        staged = Path(temporary) / "payload"
        for path, data in files.items():
            output = staged / path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(data)

        def adopt(current: Draft) -> list[NarrationBinding]:
            destination = resource_path(project, relative)
            if destination.exists():
                verify_published_files(destination, files, "AUDIO_CANDIDATE_INVALID")
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                staged.rename(destination)
            return [binding]

        return _commit_bindings(project, expected, adopt)
