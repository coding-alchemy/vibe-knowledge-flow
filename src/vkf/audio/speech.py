from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
from time import monotonic
from uuid import uuid4

from ..common.errors import error as project_error
from ..common.files import atomic_write, publish_directory, resource_path
from ..common.locking import write_lock
from ..common.media_tools import MediaTools
from ..common.serialization import asset_ref, canonical_json, model_bytes
from ..model.audio import AnchorEvidence, AudioAsset, PhraseAnchor, SpeechRequest, SpeechResult
from ..model.common import AssetRef, Diagnostic, JsonData, VkfError
from .adapter import describe_adapter, synthesize
from .alignment import align_audio, import_evidence, map_timing, publish_evidence, publish_timing, read_evidence
from .candidates import (
    GENERATION_SUMMARY, PROVIDER_TIMING_UNAVAILABLE, candidate_path, checked_file as _checked,
    evidence_files, generation_summary_refs, job_result_files, provider_request_issue, read_provider_timing, read_speech_candidate,
    verify_candidate,
)
from .config import load_audio_config
from .jobs import list_audio_jobs, run_job, terminal_job_files
from .models import (
    AdapterConfig, AudioConfig, AudioJobResult, JobRecord, PluginRequest, PrepareState, ProviderDescription,
    SpeechText, TimingResult, VoicePreset, generation_key, phrase_fingerprint, speech_text,
)
from .normalize import normalize_audio
from .task_models import SpeechCandidate, SpeechOptions, SpeechReport, SpeechTaskRequest


def _configured(configs: list[AdapterConfig], id: str) -> AdapterConfig:
    for config in configs:
        if config.provider_id == id:
            return config
    raise project_error("AUDIO_CONFIG", id, "No configured command for this provider or aligner")


def _hash(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _finish(
    project: Path, directory: Path, source: Path, *, timing: Path | None = None,
    provenance: dict[str, JsonData] | None = None,
) -> AudioJobResult:
    if not source.is_file():
        raise project_error("AUDIO_NORMALIZE", source, "Expected a regular audio file")
    original = source
    if not source.is_relative_to(directory):
        original = directory / ("original" + source.suffix.lower())
        atomic_write(original, source.read_bytes())
    raw_hash = _hash(original)
    normalized = directory / "normalized.wav"
    result = normalize_audio(original, normalized, tools=MediaTools.resolve())
    relative = Path("audio/assets") / (result.audio.sha256 + ".wav")
    with write_lock(project):
        target = resource_path(project, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            _checked(project, AssetRef(path=relative.as_posix(), sha256=result.audio.sha256))
        else:
            normalized.replace(target)
    refs: dict[str, AssetRef] = {}
    diagnostics = list(result.diagnostics)
    if timing is not None:
        path = timing.relative_to(project).as_posix()
        try:
            if timing.is_file() and timing.stat().st_size > 0:
                refs["timing"] = AssetRef(path=path, sha256=_hash(timing))
        except OSError:
            pass
        if "timing" not in refs:
            diagnostics.append(Diagnostic(code=PROVIDER_TIMING_UNAVAILABLE, path=path,
                                          message="Provider timing is missing or unreadable", ids=[]))
    job = AudioJobResult(
        audio=result.audio.model_copy(update={"path": relative.as_posix()}),
        original=AssetRef(path=original.relative_to(project).as_posix(), sha256=raw_hash),
        provenance=provenance or {}, diagnostics=diagnostics,
    )
    return job.model_copy(update=refs)


def _generation_evidence(
    project: Path, audio: AudioAsset, request: SpeechRequest, evidence: AnchorEvidence,
    provenance: dict[str, JsonData], job_id: str,
) -> AnchorEvidence:
    path = _checked(project, evidence.provenance)
    document = read_evidence(path)
    ref, legacy = generation_summary_refs(provenance, job_id)
    for summary in (ref, legacy):
        if summary in document.dependencies:
            _checked(path.parent, summary)
            return evidence
    destination = resource_path(path.parent, Path(GENERATION_SUMMARY))
    if destination.exists() or destination.parent.is_file():
        raise project_error("ALIGNMENT_INVALID", GENERATION_SUMMARY,
                            "An alignment dependency conflicts with the candidate generation summary")
    dependencies: dict[str, Path | bytes] = {item.path: resource_path(path.parent, Path(item.path))
                                              for item in document.dependencies}
    dependencies[ref.path] = canonical_json({**provenance, "generationJobId": job_id})
    document = document.model_copy(update={"dependencies": [*document.dependencies, ref]})
    return publish_evidence(project, audio, request, evidence.items, document, dependencies)


def _reuse_legacy_alignment(project: Path, request: SpeechRequest, cached: AudioJobResult) -> AudioJobResult:
    """Keep verified anchors from an older alignment that copied the producing job's result."""
    assert cached.evidence is not None
    path = _checked(project, cached.evidence.provenance)
    document = read_evidence(path)
    if cached.provenance:
        summary = asset_ref(GENERATION_SUMMARY, canonical_json(cached.provenance))
        if summary not in document.dependencies:
            raise project_error("ALIGNMENT_INVALID", GENERATION_SUMMARY, "Cached generation summary differs from its job")
        _checked(path.parent, summary)
        document = document.model_copy(update={"dependencies": [ref for ref in document.dependencies if ref != summary]})
    sources = {ref.path: resource_path(path.parent, Path(ref.path)) for ref in document.dependencies}
    anchors = publish_evidence(project, cached.audio, request, cached.evidence.items, document, sources)
    return AudioJobResult(audio=cached.audio, evidence=anchors)


@dataclass
class _PreparedSpeech:
    request: SpeechRequest
    preset: VoicePreset | None
    result: SpeechResult | None
    jobs: list[JobRecord]
    files: list[AssetRef]
    diagnostics: list[Diagnostic]
    source_job: JobRecord | None
    state: PrepareState


def _candidate_jobs(jobs: list[JobRecord], prior: _PreparedSpeech | None) -> list[JobRecord]:
    history = {} if prior is None else {job.job_id: job for job in prior.jobs}
    history.update((job.job_id, job) for job in jobs)
    return list(history.values())


@dataclass(frozen=True)
class _Generation:
    adapter: AdapterConfig
    description: ProviderDescription
    preset: VoicePreset


def _generation(config: AudioConfig, preset: VoicePreset, requests: list[SpeechRequest]) -> _Generation:
    adapter = _configured(config.adapters, preset.provider_id)
    description = describe_adapter(adapter, preset)
    if (preset.language not in description.languages or preset.voice not in description.voices
            or not set(preset.provider_options) <= set(description.parameters)
            or any(preset.language != request.language
                   or len(speech_text(request.phrases).text) > description.max_characters for request in requests)):
        raise project_error("ADAPTER_UNSUPPORTED", preset.provider_id, "Batch exceeds provider capabilities")
    return _Generation(adapter, description, preset)


def _read_preset(path: Path) -> tuple[bytes, VoicePreset]:
    try:
        raw = path.read_bytes()
        return raw, VoicePreset.model_validate_json(raw, by_alias=True, by_name=False)
    except (OSError, ValueError) as exc:
        raise project_error("AUDIO_CONFIG", path, "Invalid voice preset") from exc


def _prepare_request(
    task_dir: Path, request: SpeechRequest, options: SpeechOptions, prior: _PreparedSpeech | None = None,
    *, config: AudioConfig | None = None, generation: _Generation | None = None,
    reused: dict[str, JobRecord] | None = None,
) -> _PreparedSpeech:
    project = task_dir
    text = speech_text(request.phrases)
    if config is None:
        config = (load_audio_config(options.config_path)
                  if options.preset_path is not None or options.aligner_id is not None else AudioConfig(adapters=[]))
    aligner = _configured(config.aligners, options.aligner_id) if options.aligner_id else None
    if generation is None and options.preset_path is not None:
        raw, voice = _read_preset(options.preset_path)
        generation = _generation(config, voice, [request])
        relative = Path("audio/presets") / sha256(raw).hexdigest()
        with write_lock(project):
            publish_directory(project, relative, {Path("voice.json"): raw}, "AUDIO_CONFIG")
        request.voice_preset_ref = asset_ref((relative / "voice.json").as_posix(), raw)
    preset = generation.preset if generation else None
    adapter = generation.adapter if generation else None
    description = generation.description if generation else None
    if reused is None:
        reused = {}
    retry = None
    if options.retry_unknown_job_id is not None:
        retry = next((job for job in list_audio_jobs(project) if job.job_id == options.retry_unknown_job_id), None)
        if retry is None or retry.state != "unknown":
            raise project_error("AUDIO_RETRY_INVALID", options.retry_unknown_job_id, "Expected a matching unknown job")
    if prior is not None:
        if prior.request.language != request.language or speech_text(prior.request.phrases).text != text.text:
            raise project_error("RECORDING_STALE", request.segment_id, "Candidate does not match the current spoken text")
        if retry is not None and retry.operation != "align":
            raise project_error("AUDIO_RETRY_INVALID", retry.job_id, "Existing candidates can only retry alignment")
        if prior.request.voice_preset_ref is not None:
            request.voice_preset_ref = prior.request.voice_preset_ref

    if preset is not None:
        assert adapter is not None and description is not None
        key = generation_key(description, preset, text, adapter.endpoint)
        if retry is not None and retry.operation not in ("generate", "align"):
            raise project_error("AUDIO_RETRY_INVALID", retry.job_id, "Expected generation or alignment retry")

        selected_preset: VoicePreset = preset

        def generate(directory: Path, text: SpeechText = text, key: str = key,
                     preset: VoicePreset = selected_preset) -> AudioJobResult:
            start = monotonic()
            response = synthesize(adapter, PluginRequest(
                request_id=directory.name, operation="synthesize", preset=preset, endpoint=adapter.endpoint,
                text=text.text, request_fingerprint=key, output_dir=str(directory),
                result_path=str(directory / "result.json"),
            ), output_dir=directory)
            provenance = {**response.provenance, "providerId": preset.provider_id,
                          "model": preset.model, "voice": preset.voice, "generationKey": key,
                          "durationSeconds": monotonic() - start}
            try:
                return _finish(project, directory, response.audio_path, timing=response.timing_path,
                               provenance=provenance)
            except VkfError as exc:
                raise project_error("ADAPTER_INVALID", adapter.provider_id,
                                    "Generated audio is invalid; inspect the saved original before retry") from exc

        if key not in reused:
            reused[key] = run_job(
                project, "generate", key, canonical_json({"text": text.text, "preset": preset.model_dump(
                    by_alias=True, mode="json"), "requestFingerprint": key}), generate, fresh=options.regenerate,
                retry=retry.job_id if retry is not None and retry.operation == "generate" else None,
                reuse_only=retry is not None and retry.operation == "align",
            )
        job = reused[key]
    elif options.audio_file is not None:
        source = options.audio_file.resolve()
        try:
            digest = _hash(source)
        except OSError as exc:
            raise project_error("AUDIO_NORMALIZE", source, "Cannot read external audio") from exc
        if retry is not None and retry.operation not in ("import", "align"):
            raise project_error("AUDIO_RETRY_INVALID", retry.job_id, "Expected import or alignment retry")

        def import_audio(directory: Path) -> AudioJobResult:
            result = _finish(project, directory, source)
            if result.original is None or result.original.sha256 != digest:
                raise project_error("INPUT_CHANGED", source, "Audio file changed during import")
            return result

        job = run_job(project, "import", digest, canonical_json({"originalSha256": digest}), import_audio,
                      retry=retry.job_id if retry is not None and retry.operation == "import" else None,
                      reuse_only=retry is not None and retry.operation == "align")
    else:
        if prior is None or prior.source_job is None or prior.source_job.result is None:
            raise project_error("AUDIO_JOB_INVALID", request.segment_id, "Candidate has no producing job")
        job = prior.source_job

    jobs = [job]
    if job.result is None:
        return _PreparedSpeech(request, preset, None, jobs, [], job.diagnostics, job,
                               "in-progress" if job.state in ("reserved", "running") else
                               "unknown" if job.state == "unknown" else "failed")
    result = job.result
    try:
        _checked(project, result.audio)
    except VkfError as exc:
        return _PreparedSpeech(request, preset, None, jobs, [], exc.diagnostics, job, "failed")
    evidence = None
    diagnostics = list(result.diagnostics)
    timing_files: list[AssetRef] = []
    provider: tuple[TimingResult, bytes, list[PhraseAnchor], Path] | None = None
    if result.timing is not None:
        try:
            timing, raw_timing, timing_files = read_provider_timing(project, result.timing)
            issue = provider_request_issue(timing, result.timing, job.job_id)
            if issue is not None:
                raise VkfError([issue])
            origin = None
            if timing.audio_sha256 != result.audio.sha256 and result.original is not None:
                _checked(project, result.original)
                origin = result.original.sha256
            items = map_timing(result.audio, request, timing, original_audio_sha256=origin)
            if preset is not None and options.evidence_file is None:
                provider = timing, raw_timing, items, resource_path(project, Path(result.timing.path)).parent
        except VkfError as exc:
            diagnostics.append(Diagnostic(code=PROVIDER_TIMING_UNAVAILABLE, path=result.timing.path,
                                          message=exc.diagnostics[0].message, ids=[]))
    state: PrepareState = "needs-alignment"
    wants_alignment = aligner is not None or options.evidence_file is not None or provider is not None
    if retry is not None and retry.operation == "align" and not wants_alignment:
        raise project_error("AUDIO_RETRY_INVALID", retry.job_id, "Matching alignment options are required")
    evidence_file = options.evidence_file
    try:
        identity = None if evidence_file is None else _hash(evidence_file)
    except OSError:
        identity = None
        wants_alignment = False
        diagnostics.append(Diagnostic(code="ALIGNMENT_INVALID", path=str(evidence_file),
                                      message="Cannot read external timing evidence", ids=[]))
    if wants_alignment:
        alignment_identity = {
            "audioSha256": result.audio.sha256, "text": text.text,
            "phraseContentSha256": phrase_fingerprint(request.phrases),
            "aligner": None if aligner is None else aligner.model_dump(by_alias=True, mode="json"),
            "evidenceSha256": identity, "providerTiming": result.timing.sha256 if result.timing else None,
        }
        snapshot = canonical_json(alignment_identity)
        align_key = sha256(snapshot).hexdigest()
        legacy_result: AudioJobResult | None = None

        def reusable_alignment(cached: AudioJobResult) -> bool:
            nonlocal legacy_result
            if cached.audio != result.audio or cached.evidence is None:
                return False
            if result.timing is not None and provider is None and evidence_file is None:
                # A replayed timing file can match the key of an older provider alignment.
                if read_evidence(_checked(project, cached.evidence.provenance)).method != "forced":
                    return False
            if cached.original is not None or cached.timing is not None or cached.provenance or cached.diagnostics:
                # Record a clean successor under the same key, without running the aligner again.
                legacy_result = cached
                return False
            return True

        def align(directory: Path) -> AudioJobResult:
            if evidence_file is not None:
                assert identity is not None
                anchors = import_evidence(project, result.audio, request, evidence_file, expected_sha256=identity)
            elif legacy_result is not None:
                return _reuse_legacy_alignment(project, request, legacy_result)
            elif provider is not None:
                timing, raw_timing, items, source = provider
                anchors = publish_timing(project, result.audio, request, timing, items, raw_timing,
                                         directory, method="provider", dependency_root=source)
            else:
                assert aligner is not None
                anchors = align_audio(project, aligner, _checked(project, result.audio), result.audio,
                                      request, output_dir=directory)
            return AudioJobResult(audio=result.audio, evidence=anchors)

        alignment_job = run_job(project, "align", align_key, snapshot, align,
                                retry=retry.job_id if retry is not None and retry.operation == "align" else None,
                                accept_cached=reusable_alignment)
        if alignment_job.result is not None:
            evidence = alignment_job.result.evidence
            if evidence is not None and job.operation == "generate":
                try:
                    evidence = _generation_evidence(project, result.audio, request, evidence, result.provenance, job.job_id)
                except VkfError as exc:
                    evidence = None
                    diagnostics.extend(exc.diagnostics)
        jobs.append(alignment_job)
        if evidence is not None:
            state = "ready"
        else:
            diagnostics.extend(alignment_job.diagnostics)
            state = "unknown" if alignment_job.state == "unknown" else (
                "in-progress" if alignment_job.state in ("running", "reserved") else "needs-alignment"
            )
    if not wants_alignment:
        diagnostics.append(Diagnostic(code="ALIGNMENT_REQUIRED", path=request.segment_id,
                                      message="Candidate needs actual phrase timing", ids=[]))

    speech_result = SpeechResult(audio=result.audio, phrase_content_sha256=phrase_fingerprint(request.phrases),
                                 **({"anchors": evidence} if evidence is not None else {}))
    history = _candidate_jobs(jobs, prior)
    files = [result.audio, *[item.request for item in history]]
    for terminal_job, record in terminal_job_files(project, history):
        files.append(record)
        files.extend(job_result_files(project, terminal_job))
    if request.voice_preset_ref is not None:
        files.append(request.voice_preset_ref)
    if evidence is not None:
        files.extend(evidence_files(project, evidence.provenance))
    files.extend(timing_files)
    candidate_preset = preset if preset is not None else prior.preset if prior is not None else None
    return _PreparedSpeech(request, candidate_preset, speech_result, jobs,
                           list({ref.path: ref for ref in files}.values()), diagnostics, job, state)


def prepare_speech(task_dir: Path, request: SpeechTaskRequest, options: SpeechOptions) -> SpeechReport:
    task_dir.mkdir(parents=True, exist_ok=True)
    task_dir = task_dir.resolve(strict=True)
    prior = None
    if options.candidate_id is not None:
        candidate = read_speech_candidate(task_dir, options.candidate_id)
        selected = {job.job_id: job for job in list_audio_jobs(task_dir)}
        jobs = [selected[id] for id in candidate.job_ids if id in selected]
        source_id = next(iter(candidate.job_ids), None)
        source = next((job for job in jobs if job.job_id == source_id), None)
        if (candidate.request == request and options.aligner_id is None and options.evidence_file is None
                and options.retry_unknown_job_id is None):
            return SpeechReport(candidate_id=candidate.candidate_id, jobs=jobs, audio_ready=True,
                                timing_ready=candidate.result.anchors is not None, diagnostics=candidate.diagnostics)
        if any(id not in selected for id in candidate.job_ids):
            raise project_error("AUDIO_JOB_INVALID", candidate.candidate_id,
                                "Candidate is missing job history; restore it from the original task before aligning")
        previous = candidate.request.speech_request()
        preset_ref = next((ref for ref in candidate.files if Path(ref.path).is_relative_to("audio/presets")), None)
        if preset_ref is not None:
            previous.voice_preset_ref = preset_ref
        prior = _PreparedSpeech(previous, candidate.preset, candidate.result, jobs,
                                [], candidate.diagnostics, source, "needs-alignment")
        if source is not None and source.result is not None and source.result.audio != candidate.result.audio:
            raise project_error("AUDIO_JOB_INVALID", source.job_id, "Candidate and source audio differ")
    prepared = _prepare_request(task_dir, request.speech_request(), options, prior)
    if prepared.result is None:
        return SpeechReport(candidate_id=None, jobs=prepared.jobs, audio_ready=False, timing_ready=False,
                            diagnostics=prepared.diagnostics)
    id = uuid4().hex
    candidate = SpeechCandidate.model_validate(dict(
        candidate_id=id, request=request, result=prepared.result,
        job_ids=[job.job_id for job in _candidate_jobs(prepared.jobs, prior)],
        **({"alignment_job_id": prepared.jobs[-1].job_id} if prepared.result.anchors is not None else {}),
        files=prepared.files, diagnostics=prepared.diagnostics,
        **({"preset": prepared.preset} if prepared.preset is not None else {}),
    ))
    candidate = verify_candidate(task_dir, candidate)
    with write_lock(task_dir):
        path = candidate_path(task_dir, id)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise project_error("AUDIO_CANDIDATE_INVALID", id, "Candidate already published")
        atomic_write(path, model_bytes(candidate))
    return SpeechReport(candidate_id=id, jobs=prepared.jobs, audio_ready=True,
                        timing_ready=candidate.result.anchors is not None, diagnostics=candidate.diagnostics)
