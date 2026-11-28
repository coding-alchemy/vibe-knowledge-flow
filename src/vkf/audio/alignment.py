from collections.abc import Mapping
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from unicodedata import category
from uuid import uuid4

from ..common.serialization import asset_ref, model_bytes
from ..model.audio import AnchorEvidence, AudioAsset, PhraseAnchor, SpeechRequest
from ..model.common import AssetRef, VkfError
from ..common.errors import error as project_error
from ..common.files import publish_directory, resource_path
from ..common.locking import write_lock
from .adapter import adapter_output, invoke_command
from .models import AdapterConfig, AlignmentRequest, EvidenceDocument, TimingResult, phrase_fingerprint, speech_text


def _ignorable(text: str) -> bool:
    return all(char.isspace() or category(char).startswith("P") for char in text)


def _invalid(request: SpeechRequest, message: str) -> VkfError:
    return project_error("ALIGNMENT_INVALID", request.segment_id, message)


def check_anchors(audio: AudioAsset, request: SpeechRequest, items: list[PhraseAnchor]) -> None:
    if [anchor.phrase_id for anchor in items] != [phrase.id for phrase in request.phrases] or not items:
        raise _invalid(request, "Alignment must cover all phrases in their authored order")
    previous = 0
    for item in items:
        if not previous <= item.start_sample < item.end_sample <= audio.total_samples:
            raise _invalid(request, "Phrase timing overlaps, is empty, or exceeds the audio")
        previous = item.end_sample


def map_timing(
    audio: AudioAsset, request: SpeechRequest, timing: TimingResult, *, original_audio_sha256: str | None = None,
) -> list[PhraseAnchor]:
    text = speech_text(request.phrases)
    expected_hash = original_audio_sha256 if original_audio_sha256 is not None else audio.sha256
    if timing.audio_sha256 != expected_hash or timing.text != text.text:
        raise _invalid(request, "Timing does not identify the exact audio and spoken text")
    ratio = Fraction(audio.sample_rate, timing.sample_rate if timing.unit == "samples" else 1)
    origin = Fraction(timing.origin_offset)
    previous_sample = Fraction(0)
    pending = iter(timing.spans)
    piece = next(pending, None)
    anchors: list[PhraseAnchor] = []
    for phrase in text.spans:
        position = phrase.start
        first = last = None
        while piece is not None and piece.text_start < phrase.end:
            if not position <= piece.text_start < piece.text_end <= phrase.end or not _ignorable(
                text.text[position:piece.text_start]
            ):
                raise _invalid(request, "Timing spans do not match the authored phrase boundaries")
            start = (Fraction(piece.start) + origin) * ratio
            end = (Fraction(piece.end) + origin) * ratio
            if not previous_sample <= start < end or end > audio.total_samples + Fraction(1, 2):
                raise _invalid(request, "Timing spans overlap, are empty, or exceed the audio")
            if first is None:
                first = (start + Fraction(1, 2)).__floor__()
            last = (end + Fraction(1, 2)).__floor__()
            previous_sample = end
            position = piece.text_end
            piece = next(pending, None)
        if first is None or last is None or last <= first or not _ignorable(text.text[position:phrase.end]):
            raise _invalid(request, "Timing is incomplete or empty after sample conversion")
        anchors.append(PhraseAnchor(phrase_id=phrase.phrase_id, start_sample=first, end_sample=last))
    if piece is not None:
        raise _invalid(request, "Unmapped timing span")
    check_anchors(audio, request, anchors)
    return anchors


def read_evidence(path: Path, *, expected_sha256: str | None = None) -> EvidenceDocument:
    if not path.is_file():
        raise project_error("ALIGNMENT_REQUIRED", path, "Missing alignment evidence")
    try:
        raw = path.read_bytes()
        if expected_sha256 is not None and sha256(raw).hexdigest() != expected_sha256:
            raise project_error("INPUT_CHANGED", path, "Evidence changed during prepare")
        return EvidenceDocument.model_validate_json(raw, by_alias=True, by_name=False)
    except (OSError, ValueError) as exc:
        raise project_error("ALIGNMENT_INVALID", path, "Invalid alignment evidence document") from exc


def publish_evidence(
    project: Path, audio: AudioAsset, request: SpeechRequest, items: list[PhraseAnchor],
    document: EvidenceDocument, dependencies: Mapping[str, Path | bytes],
) -> AnchorEvidence:
    fingerprint = phrase_fingerprint(request.phrases)
    check_anchors(audio, request, items)
    if (document.audio_sha256, document.phrase_content_sha256, document.items) != (audio.sha256, fingerprint, items):
        raise _invalid(request, "Evidence identity or anchors differ from the current speech")
    files: dict[Path, bytes] = {Path("evidence.json"): model_bytes(document)}
    try:
        refs = {ref.path: ref for ref in document.dependencies}
        if len(refs) != len(document.dependencies) or set(refs) != set(dependencies):
            raise ValueError("Duplicate or missing evidence dependencies")
        for name, source in dependencies.items():
            relative = Path(name)
            if str(relative) != name or relative == Path("evidence.json"):
                raise ValueError("Invalid evidence dependency path")
            if isinstance(source, Path):
                if source.is_symlink() or not source.is_file():
                    raise ValueError("Invalid evidence dependency path")
                raw = source.read_bytes()
            else:
                raw = source
            if asset_ref(name, raw) != refs[name]:
                raise ValueError("Evidence dependency hash mismatch")
            files[relative] = raw
    except (OSError, ValueError) as exc:
        raise _invalid(request, str(exc)) from exc
    digest = sha256(files[Path("evidence.json")]).hexdigest()
    relative_dir = Path("audio/evidence") / digest
    with write_lock(project):
        publish_directory(project, relative_dir, files, "ALIGNMENT_INVALID")
    return AnchorEvidence(
        audio_sha256=audio.sha256, phrase_content_sha256=fingerprint, items=items,
        provenance=AssetRef(path=(relative_dir / "evidence.json").as_posix(), sha256=digest),
    )


def import_evidence(
    project: Path, audio: AudioAsset, request: SpeechRequest, evidence_file: Path, *, expected_sha256: str | None = None,
) -> AnchorEvidence:
    document = read_evidence(evidence_file, expected_sha256=expected_sha256)
    try:
        dependencies = {ref.path: resource_path(evidence_file.parent, Path(ref.path)) for ref in document.dependencies}
    except VkfError as exc:
        raise _invalid(request, "Evidence dependency escapes the evidence directory") from exc
    return publish_evidence(project, audio, request, document.items, document, dependencies)


def align_audio(
    project: Path, config: AdapterConfig, audio_path: Path, audio: AudioAsset, request: SpeechRequest,
    *, output_dir: Path,
) -> AnchorEvidence:
    text = speech_text(request.phrases)
    message = AlignmentRequest(
        request_id=uuid4().hex, audio_path=str(audio_path.resolve(strict=True)), audio_sha256=audio.sha256,
        text=text.text, spans=text.spans, output_dir=str(output_dir), result_path=str(output_dir / "result.json"),
        endpoint=config.endpoint,
    )
    raw = invoke_command(config, message, output_dir=output_dir)
    try:
        timing = TimingResult.model_validate_json(raw, by_alias=True, by_name=False)
    except ValueError as exc:
        raise _invalid(request, "Invalid aligner response") from exc
    if timing.request_id != message.request_id:
        raise _invalid(request, "Aligner result identity differs")
    items = map_timing(audio, request, timing)
    return publish_timing(project, audio, request, timing, items, raw, output_dir, method="forced",
                          dependency_root=output_dir)


def publish_timing(
    project: Path, audio: AudioAsset, request: SpeechRequest, timing: TimingResult, items: list[PhraseAnchor],
    raw: bytes, output_dir: Path, *, method: str, dependency_root: Path | None = None,
) -> AnchorEvidence:
    original = output_dir / "vkf-original-timing.json"
    original.write_bytes(raw)
    ref = asset_ref("raw/timing.json", raw)
    refs = [ref]
    dependencies = {ref.path: original}
    if timing.raw_evidence is not None:
        if dependency_root is None:
            raise _invalid(request, "No root for raw timing evidence")
        source = adapter_output(dependency_root, timing.raw_evidence.path)
        evidence = AssetRef(path="raw/engine.json", sha256=timing.raw_evidence.sha256)
        refs.append(evidence)
        dependencies[evidence.path] = source
    document = EvidenceDocument(
        method="provider" if method == "provider" else "forced", tool=timing.tool, audio_sha256=audio.sha256,
        phrase_content_sha256=phrase_fingerprint(request.phrases), items=items, dependencies=refs,
    )
    return publish_evidence(project, audio, request, items, document, dependencies)
