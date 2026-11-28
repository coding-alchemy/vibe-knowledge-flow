import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import ValidationError, field_validator

from ..build.completed import build_audio_ref, completed_build, is_completed, rendered_frame
from ..build.models import BUILD_ID, BuildManifest
from ..model.common import ContractModel, Diagnostic, FrameRange, Id, Omittable, Sha256, VkfError
from ..model.film import Film
from ..project import project_error, resource_path
from ..project.edit import atomic_write
from ..project.locking import project_lock
from ..project.snapshot import load_snapshot, read_frozen_ref
from ..timeline.compile import SAMPLES_PER_FRAME
from ..timeline.models import CompiledTimeline, SubtitleCue

type ReviewKind = Literal["content", "visual", "av"]
KINDS: tuple[ReviewKind, ...] = ("content", "visual", "av")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.(\d+))?)?(?:Z|[+-]\d{2}:\d{2})")


class ReviewRecord(ContractModel):
    build_id: Id
    revision_id: Sha256
    kind: ReviewKind
    range: FrameRange
    entity_ids: list[Id]
    phrase_ids: list[Id]
    audio_sha256: Omittable[Sha256] = None
    decision: Literal["pass", "needs-fix"]
    notes: str
    overlap_reasons: Omittable[dict[str, str]] = None
    reviewer: Id
    reviewed_at: str

    @field_validator("reviewed_at")
    @classmethod
    def check_timestamp(cls, value: str) -> str:
        if not _TIMESTAMP.fullmatch(value) or datetime.fromisoformat(value).utcoffset() is None:
            raise ValueError("Use an ISO timestamp with a time zone")
        return value

    @field_validator("overlap_reasons")
    @classmethod
    def trim_reasons(cls, value: dict[str, str]) -> dict[str, str]:
        return {key: reason.strip() for key, reason in value.items()}


class ReviewFile(ContractModel):
    review_version: Literal[1]
    records: list[ReviewRecord]


class ReviewStatus(ContractModel):
    blocking_issues: list[Diagnostic]
    covered_ranges: list[FrameRange]
    verified_phrase_ids: list[Id]


@dataclass(frozen=True)
class NarrationReviewContext:
    audio_sha256: str
    cues: list[SubtitleCue]


def narration_review_context(directory: Path, build: BuildManifest) -> NarrationReviewContext | None:
    if "audio" not in build.stages:
        return None
    audio = build_audio_ref(directory, build)
    try:
        if build.compiled is None:
            raise ValueError("Missing compiled timeline")
        timeline = CompiledTimeline.model_validate_json(
            read_frozen_ref(directory, "timeline.json", build.compiled["timeline"]), by_alias=True, by_name=False,
        )
    except (OSError, KeyError, ValueError, VkfError) as exc:
        raise project_error("BUILD_ARTIFACT_INVALID", "timeline.json", "Verified audio timeline unavailable") from exc
    return NarrationReviewContext(audio.sha256, timeline.cues)


def _cue_ids(cues: list[SubtitleCue], span: FrameRange) -> list[str]:
    start, end = span.start_frame * SAMPLES_PER_FRAME, span.end_frame * SAMPLES_PER_FRAME
    return [cue.phrase_id for cue in cues if cue.start_sample < end and cue.end_sample > start]


def _review_reference_valid(record: ReviewRecord, narration: NarrationReviewContext | None) -> bool:
    if narration is None:
        return record.audio_sha256 is None and not record.phrase_ids
    ids = _cue_ids(narration.cues, record.range)
    if record.kind == "av" and record.audio_sha256 != narration.audio_sha256:
        return False
    if record.audio_sha256 not in (None, narration.audio_sha256):
        return False
    if record.kind == "av" and record.decision == "pass":
        return record.phrase_ids == ids
    return len(record.phrase_ids) == len(set(record.phrase_ids)) and set(record.phrase_ids) <= set(ids)


def parse_review(raw: bytes) -> ReviewRecord:
    try:
        return ReviewRecord.model_validate_json(raw, by_alias=True, by_name=False)
    except ValidationError as exc:
        raise project_error("REVIEW_INVALID", "/review", str(exc)) from exc


def intentional_overlap_pairs(film: Film) -> list[tuple[str, str]]:
    pairs: dict[tuple[str, str], None] = {}
    for entity in film.entities:
        overlaps = entity.data.get("intentionalOverlap")
        if isinstance(overlaps, dict):
            for other in overlaps:
                # Match JS sort for the wire key used by existing review records.
                a, b = sorted((entity.id, other), key=lambda item: item.encode("utf-16-be", errors="surrogatepass"))
                pairs[a, b] = None
    return list(pairs)


def overlap_key(pair: tuple[str, str]) -> str:
    return json.dumps(pair, ensure_ascii=False, separators=(",", ":"))


def _reviews_path(project: Path, build_id: str) -> Path:
    if not BUILD_ID.fullmatch(build_id):
        raise project_error("BUILD_ID_INVALID", "/buildId", "Invalid v2 build ID")
    return resource_path(project.resolve(strict=True), Path("builds") / build_id / "reviews.json")


def read_reviews(project: Path, build_id: str) -> list[ReviewRecord]:
    path = _reviews_path(project, build_id)
    try:
        return ReviewFile.model_validate_json(path.read_bytes(), by_alias=True, by_name=False).records
    except FileNotFoundError:
        return []
    except ValidationError as exc:
        raise project_error("REVIEW_INVALID", path, str(exc)) from exc


def _contains(outer: FrameRange, inner: FrameRange) -> bool:
    return outer.start_frame <= inner.start_frame and inner.end_frame <= outer.end_frame


def save_review(project: Path, record: ReviewRecord) -> ReviewRecord:
    with project_lock(project, "write"):
        directory, build = completed_build(project, record.build_id)
        if record.revision_id != build.revision_id:
            raise project_error("REVIEW_INPUT_CHANGED", "/revisionId", "Review must match the frozen build")
        if build.range is None or not _contains(build.range, record.range):
            raise project_error("REVIEW_RANGE_INVALID", "/range", "Review range must stay within the rendered frames")
        snapshot = load_snapshot(directory, build)
        if not _review_reference_valid(record, narration_review_context(directory, build)):
            raise project_error("REVIEW_REFERENCE_INVALID", "/phraseIds", "Review audio or phrases differ from the rendered range")
        if set(record.entity_ids) - {entity.id for entity in snapshot.film.entities}:
            raise project_error("REVIEW_REFERENCE_INVALID", "/entityIds", "Review entities must exist in the frozen Film")
        if record.kind == "visual" and record.decision == "pass":
            for a, b in intentional_overlap_pairs(snapshot.film):
                if not (record.overlap_reasons or {}).get(overlap_key((a, b)), "").strip():
                    raise project_error("REVIEW_OVERLAP_REASON_REQUIRED", "/overlapReasons",
                                        f"Explain the intentional overlap between {a} and {b}")
        try:
            video = next((ref for ref in build.outputs if ref.path == "video.mp4"), None)
            if video is None or not read_frozen_ref(directory, "video.mp4", video):
                raise ValueError("Verified video is unavailable")
            if record.kind == "visual" and record.decision == "pass":
                for frame in range(record.range.start_frame, record.range.end_frame):
                    rendered_frame(directory, build, frame)
        except (OSError, ValueError, VkfError) as exc:
            raise project_error("REVIEW_RENDER_UNAVAILABLE", "/buildId", str(exc)) from exc
        records = [*read_reviews(project, record.build_id), record]
        envelope = ReviewFile(review_version=1, records=records)
        atomic_write(_reviews_path(project, record.build_id), (envelope.model_dump_json(by_alias=True, indent=2) + "\n").encode())
        return record


def _timestamp_key(value: str) -> tuple[int, str]:
    local = datetime.fromisoformat(value)
    offset = local.utcoffset()
    match = _TIMESTAMP.fullmatch(value)
    assert offset is not None and match is not None  # ReviewRecord validates both.
    whole_seconds = ((local.toordinal() * 24 + local.hour) * 60 + local.minute) * 60 + local.second
    # Comparing fractional digits as strings is exact after removing trailing zeroes.
    return whole_seconds - int(offset.total_seconds()), (match[1] or "").rstrip("0")


def review_status(
    records: list[ReviewRecord], build: BuildManifest, frame_range: FrameRange,
    *, narration: NarrationReviewContext | None = None,
) -> ReviewStatus:
    relevant = []
    if build.range is not None and is_completed(build) and _contains(build.range, frame_range):
        relevant = [record for record in records if record.build_id == build.build_id
                    and record.revision_id == build.revision_id and _contains(build.range, record.range)
                    and record.range.start_frame < frame_range.end_frame
                    and frame_range.start_frame < record.range.end_frame
                    and _review_reference_valid(record, narration)]
    # For equal timestamps, the later append wins.
    latest_first = sorted(reversed(relevant), key=lambda record: _timestamp_key(record.reviewed_at), reverse=True)
    points = {frame_range.start_frame, frame_range.end_frame}
    for record in relevant:
        points.update((max(frame_range.start_frame, record.range.start_frame),
                       min(frame_range.end_frame, record.range.end_frame)))
    ordered = sorted(points)
    covered: list[FrameRange] = []
    av_covered: list[FrameRange] = []
    missing: set[ReviewKind] = set()
    for start, end in zip(ordered, ordered[1:]):
        current = FrameRange(start_frame=start, end_frame=end)
        gaps: list[ReviewKind] = []
        for kind in KINDS:
            decision = next((record.decision for record in latest_first
                             if record.kind == kind and _contains(record.range, current)), None)
            if decision != "pass":
                gaps.append(kind)
        if "av" not in gaps:
            if av_covered and av_covered[-1].end_frame == start:
                av_covered[-1].end_frame = end
            else:
                av_covered.append(current.model_copy())
        if gaps:
            missing.update(gaps)
        elif covered and covered[-1].end_frame == start:
            covered[-1].end_frame = end
        else:
            covered.append(current)
    issues = [Diagnostic(code="REVIEW_REQUIRED", path="/review", ids=[kind for kind in KINDS if kind in missing],
                         message="Pass evidence must cover the requested range for each review kind")] if missing else []
    verified = [] if narration is None else [
        cue.phrase_id for cue in narration.cues if any(
            span.start_frame * SAMPLES_PER_FRAME <= cue.start_sample
            and cue.end_sample <= span.end_frame * SAMPLES_PER_FRAME for span in av_covered
        )
    ]
    return ReviewStatus(blocking_issues=issues, covered_ranges=covered, verified_phrase_ids=verified)
