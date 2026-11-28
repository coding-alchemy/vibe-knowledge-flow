import pytest

from vkf.model.common import VkfError


def test_capture_keeps_raw_coordinates(tmp_path):
    from vkf.sources.capture import capture_markdown
    from vkf.sources.ranges import validate_source_range

    original = tmp_path / "original.md"
    original.write_bytes(b"\xef\xbb\xbf" + "甲😀乙".encode())
    task = tmp_path / "task"
    source = capture_markdown(original, task).sources[0]
    assert source.original_path == source.snapshot_path
    raw = (task / source.snapshot_path).read_bytes()
    assert raw == original.read_bytes()
    validate_source_range(raw, 1, 3)
    for start, end in ((1, 2), (3, 3), (3, 1), (0, 5)):
        with pytest.raises(VkfError, match="INVALID_RANGE"):
            validate_source_range(raw, start, end)
    assert not (task / "film.json").exists()


def test_capture_tracks_relative_image_bytes(tmp_path):
    from vkf.sources.capture import capture_markdown

    source = tmp_path / "input/doc.md"
    image = tmp_path / "images/图 一.png"
    source.parent.mkdir()
    image.parent.mkdir()
    source.write_text("![图](<../images/图 一.png>)")
    image.write_bytes(b"first-image")
    task = tmp_path / "task"
    first = capture_markdown(source, task)
    assert capture_markdown(source, task) == first
    image.write_bytes(b"second-image")
    second = capture_markdown(source, task)
    assert first.sources[0].id != second.sources[0].id
    source.unlink()
    image.unlink()
    assert (task / first.sources[0].image_paths[0]).read_bytes() == b"first-image"
    assert (task / second.sources[0].image_paths[0]).read_bytes() == b"second-image"


def test_capture_rejects_links_and_missing_images(tmp_path):
    from vkf.sources.capture import capture_markdown

    source = tmp_path / "original.md"
    source.write_text("![图](image.png)")
    target = tmp_path / "target.png"
    target.write_bytes(b"not a source image")
    image = tmp_path / "image.png"
    task = tmp_path / "task"
    with pytest.raises(VkfError, match="RESOURCE_MISSING"):
        capture_markdown(source, task)
    image.symlink_to(target)
    with pytest.raises(VkfError, match="RESOURCE_PATH"):
        capture_markdown(source, task)
    assert not (task / "sources").exists()
