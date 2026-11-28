import json
from shutil import copyfile

import pytest

from factories import FIXTURES, make_drawing_project
from vkf.build.models import BuildOptions, asset_ref, model_bytes
from vkf.build.run import run_build
from vkf.cli import main
from vkf.delivery import publish
from vkf.delivery.review import ReviewFile, ReviewRecord, save_review
from vkf.model.common import FrameRange, VkfError
from vkf.project.edit import read_draft, save_draft
from vkf.web.views import build_view, preview_state


def test_export_latest_review(project, monkeypatch, capsys):
    for path in (project / "assets/fonts").iterdir():
        copyfile(FIXTURES.parents[2] / "assets/fonts" / path.name, path)
    build = run_build(project, BuildOptions())
    pointer = project / "current-export.json"
    assert publish.delivery_state(project).state == "none"

    def record(**updates):
        return ReviewRecord(**(dict(
            build_id=build.build_id, revision_id=build.revision_id, range=build.range,
            kind="visual", decision="pass", entity_ids=[], phrase_ids=[], reviewer="fixture",
            notes="Synthetic review for delivery gating", reviewed_at="2026-11-08T00:00:00Z",
        ) | updates))

    review_path = project / "builds" / build.build_id / "reviews.json"
    content, av = record(kind="content"), record(kind="av")
    for record_with_wrong_target in [
        record(revision_id="a" * 64),
        record(range=FrameRange(start_frame=0, end_frame=61)),
        record(range=FrameRange(start_frame=0, end_frame=1)),
    ]:
        review_path.write_bytes(model_bytes(ReviewFile(review_version=1, records=[content, av, record_with_wrong_target])))
        with pytest.raises(VkfError, match="REVIEW_REQUIRED"):
            publish.publish_build(project, build.build_id)
        assert not pointer.exists()
        assert not (project / "exports" / build.build_id).exists()

    review_path.unlink()
    for item in [content, av, record()]:
        save_review(project, item)
    revoked = record(decision="needs-fix", range=FrameRange(start_frame=8, end_frame=9),
                     reviewed_at="2026-11-08T00:00:01Z")
    make_portable = publish.make_portable

    def revoke_during_packaging(*args):
        staged = make_portable(*args)
        save_review(project, revoked)
        return staged

    with monkeypatch.context() as patch:
        patch.setattr(publish, "make_portable", revoke_during_packaging)
        with pytest.raises(VkfError, match="REVIEW_REQUIRED"):
            publish.publish_build(project, build.build_id)
    assert not pointer.exists()
    assert not list((project / "exports").iterdir())

    save_review(project, revoked.model_copy(update={"decision": "pass"}))
    with monkeypatch.context() as patch:
        def stage_case_collision(*args):
            portable = make_portable(*args)
            # Same bytes keep the regression independent of filesystem case sensitivity.
            for path in ("project/portable-assets/art/A.svg", "project/portable-assets/art/a.svg"):
                asset = portable.project_dir.parent / path
                asset.parent.mkdir(parents=True, exist_ok=True)
                asset.write_bytes(b"<svg/>")
                portable.artifacts.append(asset_ref(path, b"<svg/>"))
            return portable

        patch.setattr(publish, "make_portable", stage_case_collision)
        with pytest.raises(VkfError, match="EXPORT_INVALID"):
            publish.publish_build(project, build.build_id)
    assert not pointer.exists()
    assert not list((project / "exports").iterdir())

    assert main(["export", str(project), build.build_id]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["current"] and result["buildId"] == build.build_id
    export_dir = project / "exports" / build.build_id
    manifest = publish.verify_export(export_dir)
    quality_path = export_dir / "quality.json"
    old_quality = quality_path.read_bytes()
    pointer_bytes = pointer.read_bytes()
    assert manifest.revision_id == build.revision_id and manifest.range == build.range
    assert preview_state(project, "fixture").current_export.state == "current"
    assert build_view(project, build.build_id).current_export.state == "current"

    save_review(project, revoked.model_copy(update={"reviewed_at": "2026-11-08T00:00:02Z"}))
    assert pointer.read_bytes() == pointer_bytes and quality_path.read_bytes() == old_quality
    for action in (publish.publish_build, publish.select_export):
        with pytest.raises(VkfError, match="REVIEW_REQUIRED"):
            action(project, build.build_id)
    save_review(project, revoked.model_copy(update={"decision": "pass", "reviewed_at": "2026-11-08T00:00:03Z"}))
    original_subtitle = (export_dir / "subtitles.srt").read_bytes()
    (export_dir / "subtitles.srt").write_bytes(b"tampered")
    for action in (publish.publish_build, publish.select_export):
        with pytest.raises(VkfError, match="EXPORT_INVALID"):
            action(project, build.build_id)
    assert pointer.read_bytes() == pointer_bytes and quality_path.read_bytes() == old_quality
    assert (export_dir / "subtitles.srt").read_bytes() == b"tampered"
    (export_dir / "subtitles.srt").write_bytes(original_subtitle)

    draft = read_draft(project)
    draft.film.project_id = "updated"
    save_draft(project, draft.sha256, draft.film)
    assert publish.delivery_state(project).state == "historical"
    (project / "source.md").unlink()
    assert publish.delivery_state(project).state == "unverifiable"
    pointer.unlink()
    assert main(["select-export", str(project), build.build_id]) == 0
    assert not json.loads(capsys.readouterr().out)["current"]
    assert pointer.read_bytes() == pointer_bytes
    assert quality_path.read_bytes() == old_quality


@pytest.mark.parametrize("changed", ["film", "source"])
def test_live_change_during_packaging_is_not_current(project, monkeypatch, changed):
    for path in (project / "assets/fonts").iterdir():
        copyfile(FIXTURES.parents[2] / "assets/fonts" / path.name, path)
    build = run_build(project, BuildOptions())
    assert build.range is not None
    for kind in ("content", "visual", "av"):
        save_review(project, ReviewRecord(
            build_id=build.build_id, revision_id=build.revision_id, range=build.range,
            kind=kind, decision="pass", entity_ids=[], phrase_ids=[], reviewer="fixture",
            notes="Synthetic review", reviewed_at="2026-11-08T00:00:00Z",
        ))
    make_portable = publish.make_portable

    def change_during_packaging(*args):
        staged = make_portable(*args)
        if changed == "film":
            draft = read_draft(project)
            draft.film.project_id = "updated"
            save_draft(project, draft.sha256, draft.film)
        else:
            (project / "source.md").write_bytes(b"new source bytes")
        return staged

    monkeypatch.setattr(publish, "make_portable", change_during_packaging)
    result = publish.publish_build(project, build.build_id)
    assert not result.current and not (project / "current-export.json").exists()
    assert read_draft(result.export_dir / "project").film.project_id == "silent-refactor"


@pytest.mark.parametrize("options", [
    BuildOptions(draft=True),
    BuildOptions(range=FrameRange(start_frame=1, end_frame=5)),
])
def test_only_full_non_draft_delivery_is_promoted(tmp_path, options):
    project = make_drawing_project(tmp_path / "project")
    draft = read_draft(project)
    for segment in draft.film.segments:
        segment.duration_frames = 4
    draft.film.shots[1].transition_frames = 2
    save_draft(project, draft.sha256, draft.film)
    build = run_build(project, options)
    for kind in ("content", "visual", "av"):
        save_review(project, ReviewRecord(
            build_id=build.build_id, revision_id=build.revision_id, range=build.range,
            kind=kind, decision="pass", entity_ids=[], phrase_ids=[], reviewer="fixture",
            notes="Synthetic review", reviewed_at="2026-11-08T00:00:00Z",
        ))
    result = publish.publish_build(project, build.build_id)
    assert not result.current
    assert not (project / "current-export.json").exists()
    assert not publish.verify_export(result.export_dir).full_delivery
