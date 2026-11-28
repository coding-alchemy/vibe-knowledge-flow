import pytest

from factories import make_audio_project
from vkf.build.completed import build_audio_ref
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.delivery.review import ReviewRecord, narration_review_context, review_status, save_review
from vkf.model.common import FrameRange, VkfError


def test_narration_review_identity(tmp_path):
    project = make_audio_project(tmp_path / "project")
    build = run_build(project, BuildOptions())
    directory = project / "builds" / build.build_id
    audio = build_audio_ref(directory, build)
    context = narration_review_context(directory, build)
    assert context.audio_sha256 == audio.sha256
    full = FrameRange(start_frame=0, end_frame=5)
    common = dict(build_id=build.build_id, revision_id=build.revision_id, range=full,
                  entity_ids=[], decision="pass", notes="Synthetic review",
                  reviewer="fixture", reviewed_at="2026-11-10T00:00:00Z")
    av = ReviewRecord(kind="av", phrase_ids=["spoken"], audio_sha256=audio.sha256, **common)
    with pytest.raises(VkfError, match="REVIEW_REFERENCE_INVALID"):
        save_review(project, av.model_copy(update={"audio_sha256": "f" * 64}))
    with pytest.raises(VkfError, match="REVIEW_REFERENCE_INVALID"):
        save_review(project, av.model_copy(update={"phrase_ids": []}))
    records = [save_review(project, ReviewRecord(kind=kind, phrase_ids=[], **common))
               for kind in ("content", "visual")]
    records.append(save_review(project, av))
    status = review_status(records, build, full, narration=context)
    assert not status.blocking_issues and status.verified_phrase_ids == ["spoken"]
    withdrawal = av.model_copy(update={"decision": "needs-fix", "phrase_ids": [],
                                       "range": FrameRange(start_frame=1, end_frame=2)})
    status = review_status(records + [withdrawal], build, full, narration=context)
    assert status.blocking_issues and status.verified_phrase_ids == []
