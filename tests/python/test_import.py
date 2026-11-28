from hashlib import sha256
from pathlib import Path

import pytest

from conftest import SOURCE_BYTES
from vkf.model.common import VkfError
from vkf.project.edit import init_project, read_draft, save_draft
from vkf.project.importer import import_markdown


def test_keeps_older_snapshot_and_flags_stale_units(project: Path, tmp_path: Path) -> None:
    markdown = tmp_path / "notes.md"
    markdown.write_bytes(SOURCE_BYTES)
    older = import_markdown(project, markdown)
    draft = read_draft(project)
    ref = draft.film.units[0].source_refs[0]
    ref.source_id = older.source_id
    save_draft(project, draft.sha256, draft.film)
    markdown.write_bytes("新资料".encode())
    newer = import_markdown(project, markdown)
    assert newer.stale_unit_ids == [draft.film.units[0].id]
    assert newer.source_id != older.source_id
    assert (project / older.snapshot_path).read_bytes() == SOURCE_BYTES
    assert (project / newer.snapshot_path).read_bytes() == "新资料".encode()
    assert read_draft(project).film.sources[-2].sha256 == sha256(SOURCE_BYTES).hexdigest()
    assert import_markdown(project, markdown) == newer
    assert len(read_draft(project).film.sources) == 3


def test_images_keep_relative_paths_from_original_bytes(project: Path, tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    notes = bundle / "notes"
    notes.mkdir(parents=True)
    markdown = notes / "notes.md"
    raw = SOURCE_BYTES + (
        "\r\n![一][figure] ![二](<local image.png>) ![三](percent%2520name.png)\r\n"
        "\r\n[figure]: ../figures/%E7%94%B2%20%E5%9B%BE.png?size=2#detail\r\n"
        "`![代码](missing.png)`\r\n"
    ).encode()
    markdown.write_bytes(raw)
    figures = bundle / "figures"
    figures.mkdir()
    (figures / "甲 图.png").write_bytes(b"reference")
    (notes / "local image.png").write_bytes(b"inline")
    (notes / "percent%20name.png").write_bytes(b"percent")
    imported = import_markdown(project, markdown)
    snapshot = project / imported.snapshot_path
    assert snapshot.read_bytes() == raw
    assert (snapshot.parent / "../figures/甲 图.png").read_bytes() == b"reference"
    assert (snapshot.parent / "local image.png").read_bytes() == b"inline"
    assert (snapshot.parent / "percent%20name.png").read_bytes() == b"percent"
    source = read_draft(project).film.sources[-1]
    assert len(source.image_paths) == 3


def test_reimport_after_moving_original_bundle(tmp_path: Path) -> None:
    project = tmp_path / "project"
    init_project(project)
    original = tmp_path / "bundle"
    notes = original / "notes"
    notes.mkdir(parents=True)
    markdown = notes / "notes.md"
    markdown.write_bytes(SOURCE_BYTES + b"![image](../image.png)\r\n")
    (original / "image.png").write_bytes(b"original image")
    imported = import_markdown(project, markdown)
    before = read_draft(project)

    moved = original.rename(tmp_path / "moved")
    moved_markdown = moved / markdown.relative_to(original)
    assert import_markdown(project, moved_markdown) == imported
    assert read_draft(project).bytes == before.bytes

    (moved / "image.png").write_bytes(b"changed image")
    changed = import_markdown(project, moved_markdown)
    assert changed.source_id != imported.source_id
    assert changed.snapshot_path != imported.snapshot_path
    assert len(read_draft(project).film.sources) == 2
    assert (project / imported.snapshot_path).parent.joinpath("../image.png").read_bytes() == b"original image"


@pytest.mark.parametrize(("specifier", "code"), [
    ("https://example.test/image.png", "RESOURCE_PENDING"),
    ("//example.test/image.png", "RESOURCE_PENDING"),
    ("data:image/png;base64,eA==", "RESOURCE_PENDING"),
    ("/absolute.png", "RESOURCE_PATH"),
    ("%2Fabsolute.png", "RESOURCE_PATH"),
    ("missing.png", "RESOURCE_MISSING"),
])
def test_invalid_images_leave_draft_intact(project: Path, tmp_path: Path, specifier: str, code: str) -> None:
    markdown = tmp_path / "notes.md"
    markdown.write_text(f"![图]({specifier})", encoding="utf-8")
    before = read_draft(project)
    with pytest.raises(VkfError, match=code):
        import_markdown(project, markdown)
    assert read_draft(project).sha256 == before.sha256
    assert not (project / "sources").exists()


def test_import_rejects_real_path_escape(project: Path, tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside")
    markdown = bundle / "notes.md"
    markdown.write_text("![图](linked.png)", encoding="utf-8")
    (bundle / "linked.png").symlink_to(outside)
    with pytest.raises(VkfError, match="RESOURCE_PATH"):
        import_markdown(project, markdown)
    assert not (project / "sources").exists()


def test_corrupt_bundle_is_not_replaced(project: Path, tmp_path: Path) -> None:
    markdown = tmp_path / "notes.md"
    markdown.write_bytes(SOURCE_BYTES)
    result = import_markdown(project, markdown)
    snapshot = project / result.snapshot_path
    snapshot.write_bytes(b"edited")
    before = read_draft(project)
    with pytest.raises(VkfError, match="RESOURCE_CORRUPT"):
        import_markdown(project, markdown)
    assert snapshot.read_bytes() == b"edited"
    assert read_draft(project).bytes == before.bytes


@pytest.mark.parametrize("corrupt", [False, True])
def test_reimport_uses_registered_relocated_bundle(project: Path, tmp_path: Path, corrupt: bool) -> None:
    original = tmp_path / "bundle"
    notes = original / "notes"
    notes.mkdir(parents=True)
    markdown = notes / "notes.md"
    markdown.write_text("![图](../image.png)", encoding="utf-8")
    (original / "image.png").write_bytes(b"image")
    imported = import_markdown(project, markdown)
    old_snapshot = project / imported.snapshot_path
    old_bundle = old_snapshot.parent.parent
    relocated = project / "relocated"
    old_bundle.rename(relocated)

    draft = read_draft(project)
    registered = draft.film.sources[-1]
    registered.snapshot_path = "relocated/notes/notes.md"
    registered.image_paths = ["relocated/image.png"]
    saved = save_draft(project, draft.sha256, draft.film)
    if corrupt:
        (relocated / "image.png").write_bytes(b"edited")
        with pytest.raises(VkfError, match="RESOURCE_CORRUPT"):
            import_markdown(project, markdown)
        assert (relocated / "image.png").read_bytes() == b"edited"
    else:
        repeated = import_markdown(project, markdown)
        assert repeated.source_id == registered.id
        assert repeated.snapshot_path == registered.snapshot_path
        assert repeated.draft_hash == saved.sha256
    assert not old_bundle.exists()
    assert read_draft(project).bytes == saved.bytes


def test_reimport_rejects_symlink_directory_in_bundle(project: Path, tmp_path: Path) -> None:
    notes = tmp_path / "notes"
    notes.mkdir()
    markdown = notes / "notes.md"
    markdown.write_text("![图](../image.png)", encoding="utf-8")
    (tmp_path / "image.png").write_bytes(b"image")
    imported = import_markdown(project, markdown)
    snapshot = project / imported.snapshot_path
    renamed = snapshot.parent.rename(snapshot.parent.with_name("other"))
    snapshot.parent.symlink_to(renamed.name, target_is_directory=True)
    draft = read_draft(project)
    with pytest.raises(VkfError, match="RESOURCE_CORRUPT"):
        import_markdown(project, markdown)
    assert snapshot.parent.is_symlink()
    assert (renamed / snapshot.name).read_bytes() == markdown.read_bytes()
    assert read_draft(project).bytes == draft.bytes


def test_import_rejects_symlinked_publication_parent(project: Path, tmp_path: Path) -> None:
    markdown = tmp_path / "notes.md"
    markdown.write_bytes(SOURCE_BYTES)
    retargeted = project / "retargeted"
    retargeted.mkdir()
    sources = project / "sources"
    sources.symlink_to(retargeted.name, target_is_directory=True)
    before = read_draft(project)

    with pytest.raises(VkfError, match="RESOURCE_CORRUPT"):
        import_markdown(project, markdown)

    assert sources.is_symlink()
    assert list(retargeted.iterdir()) == []
    assert read_draft(project).bytes == before.bytes


@pytest.mark.skipif(not Path("/tmp").is_symlink(), reason="requires the macOS /tmp alias")
def test_original_provenance_uses_canonical_path(project: Path) -> None:
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(dir="/tmp", prefix="vkf-test-source-") as directory:
        original = Path(directory) / "source.md"
        original.write_bytes(SOURCE_BYTES)
        result = import_markdown(project, original)
        source = read_draft(project).film.sources[-1]
        assert source.original_path == str(original.resolve(strict=True))
        assert import_markdown(project, original.resolve(strict=True)) == result


@pytest.mark.skipif(not Path("/tmp").is_symlink(), reason="requires the macOS /tmp alias")
def test_reimport_preserves_legacy_tmp_source_id(project: Path) -> None:
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(dir="/tmp", prefix="vkf-test-source-") as directory:
        original = Path(directory) / "source.md"
        original.write_bytes(SOURCE_BYTES)
        result = import_markdown(project, original)
        draft = read_draft(project)
        registered = draft.film.sources[-1]
        bundle_hash = Path(result.snapshot_path).parts[1]
        registered.original_path = str(original)
        registered.id = "source-" + sha256((str(original) + bundle_hash).encode()).hexdigest()
        saved = save_draft(project, draft.sha256, draft.film)

        repeated = import_markdown(project, original.resolve(strict=True))
        assert repeated.source_id == registered.id
        assert repeated.snapshot_path == result.snapshot_path
        assert repeated.draft_hash == saved.sha256
        assert read_draft(project).bytes == saved.bytes
