import json
from concurrent.futures import ThreadPoolExecutor
from shutil import copyfile

import pytest

from factories import FIXTURES
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.cli import main
from vkf.delivery.review import ReviewRecord, intentional_overlap_pairs, parse_review, read_reviews, review_status, save_review
from vkf.model.common import FrameRange, VkfError
from vkf.project.edit import read_draft, save_draft


@pytest.fixture(scope="module")
def render_options():
    return BuildOptions(range=FrameRange(start_frame=8, end_frame=12))


def test_review_latest_and_variant(project, render_options, tmp_path, capsys):
    root = FIXTURES.parents[2]
    for path in (project / "assets/fonts").iterdir():
        copyfile(root / "assets/fonts" / path.name, path)
    draft = read_draft(project)
    a, b, *_ = draft.film.entities
    a.data["intentionalOverlap"] = {b.id: True}
    b.data["intentionalOverlap"] = {a.id: True}
    pairs = intentional_overlap_pairs(draft.film)
    assert pairs == [tuple(sorted((a.id, b.id)))]
    key = json.dumps(pairs[0], separators=(",", ":"), ensure_ascii=False)
    save_draft(project, draft.sha256, draft.film)
    build = run_build(project, render_options)
    assert build.range is not None
    target = build.range
    start = "2026-11-08T00:00:00Z"

    def record(**changes):
        data = dict(build_id=build.build_id, revision_id=build.revision_id, range=target,
                    kind="visual", decision="pass", reviewed_at=start,
                    notes="Synthetic test only", reviewer="test", entity_ids=[a.id], phrase_ids=[],
                    overlap_reasons={key: "Synthetic overlap reason"})
        return ReviewRecord(**(data | changes))

    for changes, code in [
        ({"build_id": "a" * 24 + "-" + "12345678-1234-1234-1234-123456789abc"}, "REVIEW_RENDER_UNAVAILABLE"),
        ({"revision_id": "f" * 64}, "REVIEW_INPUT_CHANGED"),
        ({"range": FrameRange(start_frame=0, end_frame=12)}, "REVIEW_RANGE_INVALID"),
        ({"overlap_reasons": {key: " "}}, "REVIEW_OVERLAP_REASON_REQUIRED"),
        ({"entity_ids": ["unknown"]}, "REVIEW_REFERENCE_INVALID"),
        ({"phrase_ids": ["fake"]}, "REVIEW_REFERENCE_INVALID"),
        ({"audio_sha256": "a" * 64}, "REVIEW_REFERENCE_INVALID"),
    ]:
        with pytest.raises(VkfError, match=code):
            save_review(project, record(**changes))
    raw = record().model_dump(by_alias=True) | {"temporary": True}
    with pytest.raises(VkfError, match="REVIEW_INVALID"):
        parse_review(json.dumps(raw).encode())
    assert read_reviews(project, build.build_id) == []

    initial = [record(kind=kind) for kind in ("content", "visual", "av")]
    with ThreadPoolExecutor(max_workers=3) as executor:
        assert list(executor.map(lambda item: save_review(project, item), initial)) == initial
    records = read_reviews(project, build.build_id)
    assert len(records) == 3
    status = review_status(records, build, target)
    assert status.covered_ranges == [target] and not status.blocking_issues and not status.verified_phrase_ids
    revoked = FrameRange(start_frame=9, end_frame=11)
    save_review(project, record(range=revoked, decision="needs-fix",
                                reviewed_at="2026-11-08T01:00:00.0000002Z"))
    # Appended later, but the instant is earlier by 100 ns across the offset.
    save_review(project, record(reviewed_at="2026-11-08T02:00:00.0000001+01:00"))
    records = read_reviews(project, build.build_id)
    status = review_status(records, build, target)
    assert status.covered_ranges == [FrameRange(start_frame=8, end_frame=9), FrameRange(start_frame=11, end_frame=12)]
    assert [issue.ids for issue in status.blocking_issues] == [["visual"]]
    assert not review_status(records, build, FrameRange(start_frame=8, end_frame=9)).blocking_issues

    # A later append at the exact same instant wins, even with another
    # timezone representation and additional trailing zeroes.
    save_review(project, record(range=revoked, reviewed_at="2026-11-08T02:00:00.000000200+01:00"))
    assert not review_status(read_reviews(project, build.build_id), build, target).blocking_issues

    path = tmp_path / "record.json"
    cli_record = record(kind="content")
    path.write_text(cli_record.model_dump_json(by_alias=True))
    assert main(["review", str(project), "--from", str(path)]) == 0
    assert parse_review(capsys.readouterr().out.encode()) == cli_record
    envelope = json.loads((project / "builds" / build.build_id / "reviews.json").read_bytes())
    assert envelope["reviewVersion"] == 1 and len(envelope["records"]) == 7
