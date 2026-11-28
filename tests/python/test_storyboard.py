from pathlib import Path

import pytest

from vkf.model.common import VkfError
from vkf.project.edit import read_draft, save_draft
from vkf.project.storyboard import publish_storyboard


def test_storyboard_preserves_sources_and_unused_units(project: Path) -> None:
    before = read_draft(project)
    unit = before.film.units[0]
    unit.conditions = ["有可见证据"]
    unit.claim = "![图](https://example.test/image.png)"
    before.film.units.append(unit.model_copy(update={"id": "unused", "question": "尚未采用的问题", "used": False}))
    saved = save_draft(project, before.sha256, before.film)
    paths = publish_storyboard(project)
    assert paths.draft_hash == saved.sha256
    assert paths.outline_path == str(project / "builds" / "storyboard" / saved.sha256 / "outline.md")
    outline = Path(paths.outline_path).read_text(encoding="utf-8")
    storyboard = Path(paths.storyboard_path).read_text(encoding="utf-8")
    assert "## 未使用" in outline and "尚未采用的问题" in outline
    assert "尚未采用的问题" not in storyboard
    for content in (outline, storyboard):
        assert saved.film.sources[0].sha256 in content
        assert "source.md" in content
        assert "UTF-16 [1, 3)" in content
        assert "有可见证据" in content
        assert r"\!\[图\]\(https\:" in content
    assert "move-group" in storyboard and "9 帧" in storyboard
    assert publish_storyboard(project) == paths
    assert read_draft(project).bytes == saved.bytes


def test_existing_storyboard_is_immutable(project: Path) -> None:
    paths = publish_storyboard(project)
    outline = Path(paths.outline_path)
    outline.write_text("edited", encoding="utf-8")
    with pytest.raises(VkfError, match="STORYBOARD_IO"):
        publish_storyboard(project)
    assert outline.read_text(encoding="utf-8") == "edited"


def test_republish_rejects_symlink_to_identical_outline(project: Path) -> None:
    paths = publish_storyboard(project)
    outline = Path(paths.outline_path)
    original = outline.read_bytes()
    renamed = outline.rename(outline.with_name("untracked.md"))
    outline.symlink_to(renamed.name)
    storyboard = Path(paths.storyboard_path)
    storyboard_before = storyboard.read_bytes()
    with pytest.raises(VkfError, match="STORYBOARD_IO"):
        publish_storyboard(project)
    assert outline.is_symlink()
    assert renamed.read_bytes() == original
    assert storyboard.read_bytes() == storyboard_before


@pytest.mark.parametrize("already_published", [False, True])
def test_storyboard_rejects_symlinked_publication_parent(project: Path, already_published: bool) -> None:
    parent = project / "builds" / "storyboard"
    if already_published:
        publish_storyboard(project)
    else:
        parent.mkdir(parents=True)
    retargeted = parent.rename(parent.with_name("retargeted"))
    before = {path.relative_to(retargeted): path.read_bytes()
              for path in retargeted.rglob("*.md")}
    parent.symlink_to(retargeted.name, target_is_directory=True)

    with pytest.raises(VkfError, match="STORYBOARD_IO"):
        publish_storyboard(project)

    assert parent.is_symlink()
    assert {path.relative_to(retargeted): path.read_bytes()
            for path in retargeted.rglob("*.md")} == before
    assert not list(retargeted.glob(".staging-*"))
