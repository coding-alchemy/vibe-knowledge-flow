import pytest

from music_fixtures import music_project
from vkf.build.completed import build_audio_ref
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.delivery.review import ReviewRecord, save_review
from vkf.model.common import FrameRange, VkfError
from vkf.web.views import build_view


def music_review(build, kind, *, audio=None, phrases=None):
    args = {} if audio is None else {"audio_sha256": audio}
    return ReviewRecord(build_id=build.build_id, revision_id=build.revision_id, kind=kind, range=build.range,
                        entity_ids=[], phrase_ids=phrases or [], decision="pass", notes="Synthetic soundtrack review",
                        reviewer="fixture", reviewed_at="2026-11-11T00:00:00Z", **args)


def test_music_av_identity(tmp_path):
    project, _ = music_project(tmp_path / "project")
    build = run_build(project, BuildOptions(range=FrameRange(start_frame=3, end_frame=5)))
    directory = project / "builds" / build.build_id
    audio = build_audio_ref(directory, build)
    assert build_view(project, build.build_id).audio_mode == "mixed"
    for digest in (None, "a" * 64):
        with pytest.raises(VkfError, match="REVIEW_REFERENCE_INVALID"):
            save_review(project, music_review(build, "av", audio=digest))
    with pytest.raises(VkfError, match="REVIEW_REFERENCE_INVALID"):
        save_review(project, music_review(build, "av", audio=audio.sha256, phrases=["missing"]))
    record = save_review(project, music_review(build, "av", audio=audio.sha256))
    assert record.audio_sha256 == audio.sha256 and record.phrase_ids == []
