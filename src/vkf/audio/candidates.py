import json
import re
import wave
from hashlib import file_digest
from pathlib import Path

from ..common.errors import error
from ..common.files import resource_path
from ..common.serialization import asset_ref, canonical_json
from ..model.audio import AnchorEvidence
from ..model.common import AssetRef, Diagnostic, JsonData, VkfError
from .adapter import adapter_output
from .alignment import check_anchors, read_evidence
from .jobs import job_path, list_audio_jobs, read_audio_job
from .models import AudioCandidate, EvidenceDocument, JobRecord, TimingResult, phrase_fingerprint, speech_text
from .task_models import SpeechCandidate

PROVIDER_TIMING_UNAVAILABLE = "PROVIDER_TIMING_UNAVAILABLE"
GENERATION_SUMMARY = "vkf/generation.json"


def generation_summary_refs(provenance: dict[str, JsonData], job_id: str) -> tuple[AssetRef, AssetRef]:
    current = canonical_json({**provenance, "generationJobId": job_id})
    return asset_ref(GENERATION_SUMMARY, current), asset_ref(GENERATION_SUMMARY, canonical_json(provenance))


def checked_file(root: Path, ref: AssetRef) -> Path:
    path = resource_path(root, Path(ref.path))
    try:
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() == ref.sha256:
                return path
    except OSError:
        pass
    raise error("RECORDING_INVALID", path, "Missing audio asset or its hash differs")


def candidate_path(root: Path, candidate_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", candidate_id):
        raise error("AUDIO_CANDIDATE_INVALID", candidate_id, "Invalid candidate identifier")
    return resource_path(root, Path(f"audio/results/{candidate_id}.json"))


def evidence_files(root: Path, evidence: AssetRef) -> list[AssetRef]:
    path = checked_file(root, evidence)
    document = read_evidence(path)
    return [evidence, *[
        AssetRef(path=resource_path(path.parent, Path(item.path)).relative_to(root).as_posix(), sha256=item.sha256)
        for item in document.dependencies
    ]]


def read_provider_timing(root: Path, timing: AssetRef) -> tuple[TimingResult, bytes, list[AssetRef]]:
    root = root.resolve(strict=True)
    path = checked_file(root, timing)
    try:
        raw = path.read_bytes()
        document = TimingResult.model_validate_json(raw, by_alias=True, by_name=False)
    except (OSError, ValueError) as exc:
        raise error("ALIGNMENT_INVALID", timing.path, "Cannot read provider timing") from exc
    if document.raw_evidence is None:
        return document, raw, [timing]
    source = adapter_output(path.parent, document.raw_evidence.path)
    ref = AssetRef(path=source.relative_to(root).as_posix(), sha256=document.raw_evidence.sha256)
    checked_file(root, ref)
    return document, raw, [timing, ref]


def provider_request_issue(timing: TimingResult, ref: AssetRef, job_id: str) -> Diagnostic | None:
    if timing.request_id == job_id:
        return None
    return Diagnostic(code=PROVIDER_TIMING_UNAVAILABLE, path=ref.path, message="Provider timing request ID differs",
                      ids=[])


def job_result_files(root: Path, job: JobRecord) -> list[AssetRef]:
    files = [job.request]
    if job.result is not None:
        files.append(job.result.audio)
        if job.result.original is not None:
            files.append(job.result.original)
        if job.result.evidence is not None:
            files.extend(evidence_files(root, job.result.evidence.provenance))
    return files


def _generation_snapshot_issue(
    root: Path, job_id: str, candidate: AudioCandidate | SpeechCandidate, generation_key: object, *, has_summary: bool,
    registered: dict[str, str] | None,
) -> Diagnostic | None:
    path = resource_path(job_path(root, job_id), Path("request.json"))
    relative = path.relative_to(root).as_posix()
    if (registered is not None and relative not in registered) or not path.exists():
        return None
    try:
        raw = path.read_bytes()
        snapshot = json.loads(raw)
        request = candidate.request if isinstance(candidate, AudioCandidate) else candidate.request.speech_request()
        preset = candidate.preset
        if (not isinstance(snapshot, dict) or preset is None
                or snapshot.get("text") != speech_text(request.phrases).text
                or snapshot.get("preset") != preset.model_dump(by_alias=True, mode="json")
                or (registered is not None and asset_ref(relative, raw).sha256 != registered[relative])):
            raise ValueError("Request snapshot does not identify the selected preset and text")
        fingerprint = snapshot.get("requestFingerprint")
        if isinstance(fingerprint, str) and re.fullmatch(r"[a-f0-9]{64}", fingerprint):
            if generation_key == fingerprint:
                return None
            message = ("Generation summary fingerprint differs from the source request snapshot" if has_summary
                       else f"Missing {GENERATION_SUMMARY} for the source generation request")
        else:
            message = "Source request snapshot has no valid generation fingerprint"
    except (OSError, ValueError):
        message = "Cannot verify the source generation request snapshot"
    return Diagnostic(code="ALIGNMENT_INVALID", path=relative, ids=[job_id], message=message)


def _alignment_jobs(
    root: Path, candidate: AudioCandidate | SpeechCandidate, anchor: AnchorEvidence, jobs: list[JobRecord] | None,
    appended_summary: EvidenceDocument | None = None,
) -> list[JobRecord]:
    selected = candidate.alignment_job_id
    if selected is not None and jobs is None:
        job = read_audio_job(root, selected)
        jobs = [job] if job is not None else []
    candidates = jobs if jobs is not None else list_audio_jobs(root)
    matches = []
    for job in candidates:
        if (job.operation != "align" or job.result is None or job.result.evidence is None
                or (selected is not None and job.job_id != selected)):
            continue
        evidence = job.result.evidence
        if evidence == anchor:
            matches.append(job)
        elif appended_summary is not None and evidence.model_copy(update={"provenance": anchor.provenance}) == anchor:
            # The older host published the underlying alignment, then appended this candidate's generation summary.
            document = read_evidence(checked_file(root, evidence.provenance))
            if document == appended_summary:
                matches.append(job)
    return matches


def _external_evidence_hash(
    root: Path, job: JobRecord, anchor: AnchorEvidence, timing: AssetRef | None = None,
) -> str | None:
    raw = checked_file(root, job.request).read_bytes()
    if asset_ref(job.request.path, raw).sha256 != job.request_key:
        return None
    snapshot = json.loads(raw)
    if not isinstance(snapshot, dict):
        return None
    if timing is not None:
        assert job.result is not None and job.result.evidence is not None
        evidence = read_evidence(checked_file(root, job.result.evidence.provenance))
        if timing not in evidence.dependencies:
            return None
    evidence_sha256 = snapshot.get("evidenceSha256")
    if (isinstance(evidence_sha256, str) and re.fullmatch(r"[a-f0-9]{64}", evidence_sha256)
            and snapshot.get("audioSha256") == anchor.audio_sha256
            and snapshot.get("phraseContentSha256") == anchor.phrase_content_sha256):
        return evidence_sha256
    return None


def _without_timing[T: (AudioCandidate, SpeechCandidate)](candidate: T, issue: Diagnostic) -> T:
    diagnostics = list(candidate.diagnostics)
    if issue not in diagnostics:
        diagnostics.append(issue)
    return candidate.model_copy(update={"result": candidate.result.model_copy(update={"anchors": None}),
                                        "diagnostics": diagnostics})


def _has_import_request(root: Path, job_id: str, registered: dict[str, str] | None) -> bool:
    path = resource_path(job_path(root, job_id), Path("request.json"))
    relative = path.relative_to(root).as_posix()
    if not path.is_file() or (registered is not None and relative not in registered):
        return False
    raw = path.read_bytes()
    if registered is not None and asset_ref(relative, raw).sha256 != registered[relative]:
        return False
    snapshot = json.loads(raw)
    digest = snapshot.get("originalSha256") if isinstance(snapshot, dict) else None
    return isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest) is not None


def verify_candidate_origin[T: (AudioCandidate, SpeechCandidate)](
    root: Path, candidate: T, source: JobRecord | None, jobs: list[JobRecord] | None = None,
    registered: dict[str, str] | None = None,
) -> T:
    result = candidate.result
    anchor = result.anchors
    if anchor is None:
        return candidate
    evidence_path = checked_file(root, anchor.provenance)
    document = read_evidence(evidence_path)
    if (document.audio_sha256, document.phrase_content_sha256, document.items) != (
        anchor.audio_sha256, anchor.phrase_content_sha256, anchor.items,
    ):
        raise ValueError("Candidate evidence differs")
    if source is not None and (source.result is None or source.result.audio != result.audio
                               or source.operation not in ("generate", "import")):
        raise ValueError("Candidate source job does not identify the selected audio")

    deps = {ref.path: ref for ref in document.dependencies}
    summary = deps.get(GENERATION_SUMMARY)
    raw_timing = deps.get("raw/timing.json")
    generated = source.operation == "generate" if source is not None else candidate.preset is not None
    job_id = source.job_id if source is not None else (
        candidate.job_id if isinstance(candidate, AudioCandidate) else next(iter(candidate.job_ids), None)
    )
    timing = source.result.timing if source is not None and source.result is not None else None
    check_host_timing = source is None or (timing is not None and raw_timing is not None and raw_timing.sha256 == timing.sha256)
    issue = None
    if (generated and job_id is not None and document.method == "provider" and raw_timing is not None
            and (candidate.alignment_job_id is None or check_host_timing)):
        base = document.model_copy(update={"dependencies": [ref for ref in document.dependencies if ref != summary]})
        alignments = _alignment_jobs(root, candidate, anchor, jobs, base if summary is not None else None)
        external = [job for job in alignments if _external_evidence_hash(root, job, anchor, raw_timing)]
        if external and len(alignments) > 1:
            issue = Diagnostic(code="ALIGNMENT_INVALID", path=anchor.provenance.path,
                               ids=[job.job_id for job in alignments],
                               message="Ambiguous alignment origin; restore any missing generation job, then prepare again with --evidence")
        elif not external and check_host_timing:
            raw = checked_file(evidence_path.parent, raw_timing).read_bytes()
            parsed = TimingResult.model_validate_json(raw, by_alias=True, by_name=False)
            issue = provider_request_issue(parsed, timing or raw_timing, job_id)
    if issue is None and generated:
        mismatched = False
        if source is not None and source.result is not None:
            mismatched = summary not in generation_summary_refs(source.result.provenance, source.job_id)
        elif candidate.preset is not None:
            # Older copies may lack job records. Check the fields still bound to the candidate.
            values = json.loads(checked_file(evidence_path.parent, summary).read_bytes()) if summary is not None else {}
            preset = candidate.preset
            declared = {"model": preset.model, "voice": preset.voice, "providerId": preset.provider_id}
            if job_id is not None:
                declared["generationJobId"] = job_id
            mismatched = not isinstance(values, dict) or any(key in values and values[key] != value
                                                             for key, value in declared.items())
            if job_id is not None and not mismatched:
                issue = _generation_snapshot_issue(root, job_id, candidate, values.get("generationKey"),
                                                   has_summary=summary is not None, registered=registered)
        if mismatched:
            message = (f"Missing {GENERATION_SUMMARY} for the source generation job" if summary is None
                       else "Generation summary does not identify the candidate's source job")
            issue = Diagnostic(code="ALIGNMENT_INVALID", path=anchor.provenance.path, ids=[job_id] if job_id else [],
                               message=message)
    elif issue is None and summary is not None and not generated:
        alignments = _alignment_jobs(root, candidate, anchor, jobs)
        inherited = []
        for job in alignments:
            assert job.result is not None
            if (job.result.provenance and summary == asset_ref(GENERATION_SUMMARY, canonical_json(job.result.provenance))
                    and _external_evidence_hash(root, job, anchor) != anchor.provenance.sha256):
                inherited.append(job.job_id)
        if candidate.alignment_job_id is not None and not alignments and (
                source is not None or (job_id is not None and _has_import_request(root, job_id, registered))):
            issue = Diagnostic(code="ALIGNMENT_INVALID", path=anchor.provenance.path, ids=[candidate.alignment_job_id],
                               message="Cannot verify the selected alignment; prepare again with --evidence")
        elif inherited:
            message = ("Ambiguous alignment origin; prepare this candidate again with --evidence"
                       if len(inherited) < len(alignments) else
                       "Imported recording carries generation provenance from a cached alignment; prepare again with --evidence")
            issue = Diagnostic(code="ALIGNMENT_INVALID", path=anchor.provenance.path, ids=inherited, message=message)
    if issue is None:
        return candidate
    return _without_timing(candidate, issue)


def _recording_closure(
    root: Path, candidate: SpeechCandidate, source: JobRecord | None, jobs: list[JobRecord],
) -> SpeechCandidate:
    if not candidate.job_ids:
        return candidate
    source_id = candidate.job_ids[0]
    original = source.result.original if source is not None and source.result is not None else None
    foreign = [job for job in jobs if job.operation == "align" and job.result is not None
               and job.result.original is not None
               and (job.result.original.sha256 != original.sha256 if original is not None
                    else Path(job.result.original.path).parent.name != source_id)]
    # Old candidates could retain a copied import original even without the owning job record.
    foreign_paths = {ref.path for ref in candidate.files
                     if re.fullmatch(r"audio/jobs/[a-f0-9]{32}/original\.[^/]+", ref.path)
                     and Path(ref.path).parent.name != source_id
                     and (original is None or ref.sha256 != original.sha256)}
    if not foreign and not foreign_paths:
        return candidate
    valid_source = source is not None and original is not None and source.operation == "generate"
    if source is not None and source.operation == "import" and original is not None:
        snapshot = json.loads(checked_file(root, source.request).read_bytes())
        valid_source = (isinstance(snapshot, dict) and snapshot.get("originalSha256") == original.sha256
                        and source.request_key == original.sha256)
    if not valid_source or original is None:
        return _without_timing(candidate, Diagnostic(
            code="ALIGNMENT_INVALID", path=candidate.candidate_id, ids=[],
            message="Cannot verify the selected original recording; prepare again with --file and the original WAV",
        ))
    drop = {job.job_id for job in foreign}
    kept_paths = {original.path, candidate.result.audio.path}
    if candidate.result.anchors is not None:
        kept_paths.update(ref.path for ref in evidence_files(root, candidate.result.anchors.provenance))
    for job in jobs:
        if job.job_id not in drop:
            kept_paths.update(ref.path for ref in job_result_files(root, job))
            continue
        assert job.result is not None and job.result.original is not None
        foreign_paths.update((job.request.path, job.result.audio.path, job.result.original.path))
        foreign_paths.add((job_path(root, job.job_id) / "job.json").relative_to(root).as_posix())
        if job.result.evidence is not None:
            provenance = job.result.evidence.provenance
            foreign_paths.add(provenance.path)
            directory = Path(provenance.path).parent
            # Published evidence and its dependencies occupy a directory for this exact hash.
            if directory == Path("audio/evidence") / provenance.sha256:
                foreign_paths.update(ref.path for ref in candidate.files if Path(ref.path).is_relative_to(directory))
    projected = candidate.model_copy(update={
        "job_ids": [job_id for job_id in candidate.job_ids if job_id not in drop],
        "files": [ref for ref in candidate.files if ref.path not in foreign_paths - kept_paths],
    })
    if candidate.alignment_job_id in drop:
        del projected.alignment_job_id
        return _without_timing(projected, Diagnostic(
            code="ALIGNMENT_INVALID", path=candidate.candidate_id, ids=sorted(drop),
            message="Selected alignment contains another original recording; prepare again with --aligner or --evidence",
        ))
    return projected.model_copy(update={"diagnostics": [*projected.diagnostics, Diagnostic(
        code="CANDIDATE_REPREPARE", path=candidate.candidate_id, ids=[],
        message="Before migrating, prepare again with --aligner or --evidence and copy the new candidate ID and files",
    )]})


def verify_candidate(root: Path, candidate: SpeechCandidate) -> SpeechCandidate:
    result = candidate.result
    request = candidate.request.speech_request()
    if result.phrase_content_sha256 != phrase_fingerprint(request.phrases):
        raise ValueError("Candidate phrase fingerprint differs")
    registered = {item.path: item.sha256 for item in candidate.files}
    if len(registered) != len(candidate.files):
        raise ValueError("Duplicate candidate file references")
    unavailable = {issue.path for issue in candidate.diagnostics if issue.code == PROVIDER_TIMING_UNAVAILABLE}
    if result.anchors is not None:
        check_anchors(result.audio, request, result.anchors.items)
    jobs: list[JobRecord] = []
    source_id = next(iter(candidate.job_ids), None)
    missing_source_record = None
    for id in candidate.job_ids:
        directory = job_path(root, id)
        record_path = resource_path(directory, Path("job.json"))
        path = record_path.relative_to(root).as_posix()
        if path in registered:
            if (id == source_id and not record_path.exists() and (candidate.preset is None
                    or (directory / "request.json").relative_to(root).as_posix() in registered)):
                # The recorded request can still establish generation identity for a detached candidate.
                missing_source_record = path
                continue
            record = checked_file(root, AssetRef(path=path, sha256=registered[path]))
            job = JobRecord.model_validate_json(record.read_bytes())
            if job.job_id != id:
                raise ValueError("Candidate job identity differs")
            jobs.append(job)
    source = next((job for job in jobs if job.job_id == source_id), None)
    if missing_source_record is not None:
        candidate = candidate.model_copy(update={
            "files": [item for item in candidate.files if item.path != missing_source_record],
        })
    candidate = verify_candidate_origin(root, candidate, source, jobs, registered)
    candidate = _recording_closure(root, candidate, source, jobs)

    required: list[AssetRef] = [result.audio]
    if candidate.result.anchors is not None:
        required.extend(evidence_files(root, candidate.result.anchors.provenance))
    retained_jobs = set(candidate.job_ids)
    for job in jobs:
        if job.job_id not in retained_jobs:
            continue
        required.extend(job_result_files(root, job))
        if job.operation == "generate" and job.result is not None and job.result.timing is not None:
            timing = job.result.timing
            if timing.path in registered or timing.path not in unavailable:
                _, _, timing_refs = read_provider_timing(root, timing)
                required.extend(timing_refs)
    retained_files = {item.path: item.sha256 for item in candidate.files}
    if any(retained_files.get(item.path) != item.sha256 for item in required):
        raise ValueError("Missing candidate dependencies")
    for item in candidate.files:
        try:
            checked_file(root, item)
        except VkfError as exc:
            if exc.diagnostics[0].code != "RECORDING_INVALID":
                raise
            raise error("RECORDING_INVALID", item.path,
                        f"Restore the required file with SHA-256 {item.sha256} before preparing or adopting") from exc
    with wave.open(str(checked_file(root, result.audio)), "rb") as stream:
        if (stream.getframerate(), stream.getnchannels(), stream.getsampwidth(), stream.getnframes()) != (
            48000, 1, 2, result.audio.total_samples,
        ) or (result.audio.sample_rate, result.audio.channels) != (48000, 1):
            raise ValueError("Candidate audio format differs")
        if len(stream.readframes(result.audio.total_samples)) != 2 * result.audio.total_samples:
            raise ValueError("Candidate audio is truncated")
    return candidate


def read_speech_candidate(task_dir: Path, candidate_id: str) -> SpeechCandidate:
    path = candidate_path(task_dir, candidate_id)
    try:
        candidate = SpeechCandidate.model_validate_json(path.read_bytes(), by_alias=True, by_name=False)
        if candidate.candidate_id != candidate_id:
            raise ValueError("Candidate ID differs")
        return verify_candidate(task_dir, candidate)
    except VkfError as exc:
        invalid = error("AUDIO_CANDIDATE_INVALID", path, "Cannot verify speech candidate and its files")
        raise VkfError([*invalid.diagnostics, *exc.diagnostics]) from exc
    except (OSError, ValueError, EOFError, wave.Error) as exc:
        raise error("AUDIO_CANDIDATE_INVALID", path, "Cannot verify speech candidate and its files") from exc
