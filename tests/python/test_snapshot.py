import json
from pathlib import Path

import pytest

from factories import make_drawing_project
from vkf.build.models import BuildManifest, BuildOptions
from vkf.model.common import VkfError
from vkf.project import snapshot
from vkf.project.edit import read_draft

RUNTIME = Path(__file__).resolve().parents[2]
OPTIONS = BuildOptions(draft=True)


def test_freeze_older_project_supplies_alternate_font_and_license(tmp_path):
    project = make_drawing_project(tmp_path / "project")
    alternate = ("assets/fonts/NotoSansSC.ttf", "assets/fonts/OFL-notosanssc.txt")
    for relative in alternate:
        (project / relative).unlink()
    frozen = snapshot.freeze_input(project, OPTIONS, RUNTIME)
    for relative in alternate:
        assert (frozen.input_dir / relative).read_bytes() == (RUNTIME / relative).read_bytes()
        assert not (project / relative).exists()


def test_freeze_atomic_and_resource_identity(tmp_path, monkeypatch):
    project = make_drawing_project(tmp_path / "project")
    original = read_draft(project)
    data = project / "draw/data.json"
    first = snapshot.freeze_input(project, OPTIONS, RUNTIME)
    assert first.authored_entities != first.film.entities
    assert first.film.entities[-1].geometry.width == 55
    assert first.input_dir.joinpath("draw/data.json").read_bytes() == data.read_bytes()
    assert read_draft(project).sha256 == original.sha256
    manifest = BuildManifest.model_validate_json((first.build_dir / "manifest.json").read_bytes())
    assert manifest.build_id == first.build_id
    assert (first.build_dir / "stages").is_dir()
    assert all(stage.status == "pending" for stage in manifest.stages.values())
    stored = json.loads((first.build_dir / manifest.snapshot_ref.path).read_bytes())
    assert (stored["buildDir"], stored["inputDir"], stored["runtimeDir"]) == (".", "input", "runtime")

    (project / "brief.md").write_text("a new brief")
    second = snapshot.freeze_input(project, OPTIONS, RUNTIME)
    assert second.revision_id == first.revision_id
    assert second.build_id != first.build_id

    data.write_text('{"width":85}')
    third = snapshot.freeze_input(project, OPTIONS, RUNTIME)
    assert third.revision_id != first.revision_id
    assert third.film.entities[-1].geometry.width == 85
    assert first.film.entities[-1].geometry.width == 55

    capture = snapshot.capture_runtime

    def edit_during_freeze(root, destination, **kwargs):
        assert set((project / "builds").iterdir()) == {first.build_dir, second.build_dir, third.build_dir}
        result = capture(root, destination, **kwargs)
        data.write_text('{"width":105}')
        return result

    monkeypatch.setattr(snapshot, "capture_runtime", edit_during_freeze)
    with pytest.raises(VkfError, match="INPUT_CHANGED"):
        snapshot.freeze_input(project, OPTIONS, RUNTIME)
    assert set((project / "builds").iterdir()) == {first.build_dir, second.build_dir, third.build_dir}


@pytest.mark.parametrize(("change", "code"), [
    ("speech", "ALIGNMENT_REQUIRED"),
    ("font", "FONT_MISSING"),
    ("draft-link", "RESOURCE_PATH"),
    ("font-ancestor-link", "RESOURCE_PATH"),
    ("drawing-link", "RESOURCE_PATH"),
    ("dependency-ancestor-link", "RESOURCE_PATH"),
    ("dependency-escape", "RESOURCE_PATH"),
    ("markdown-ancestor-link", "RESOURCE_PATH"),
    ("markdown-escape", "RESOURCE_PATH"),
    ("source-hash", "SOURCE_SNAPSHOT_HASH_MISMATCH"),
    ("source-range", "INVALID_RANGE"),
    ("builds-link", "RESOURCE_PATH"),
])
def test_invalid_inputs_are_not_published(tmp_path, change, code):
    from hashlib import sha256

    from vkf.project.edit import save_draft

    project = make_drawing_project(tmp_path / "project")
    outside = tmp_path / "outside"
    outside.mkdir()
    draft = read_draft(project)
    film = json.loads(draft.bytes)
    drawing = project / "draw/main.ts"
    if change == "speech":
        film["segments"][0].update(kind="speech", phrases=[], trailingHoldFrames=0)
        del film["segments"][0]["durationFrames"]
        # A missing font would otherwise fail resource gathering.
        (project / "assets/fonts/NotoSerifSC.ttf").unlink()
    elif change == "font":
        (project / "assets/fonts/NotoSerifSC.ttf").unlink()
    elif change == "draft-link":
        (project / "film.json").rename(project / "other.json")
        (project / "film.json").symlink_to("other.json")
    elif change == "font-ancestor-link":
        (project / "assets").rename(project / "other")
        (project / "assets").symlink_to("other", target_is_directory=True)
    elif change == "drawing-link":
        drawing.rename(project / "draw/other.ts")
        drawing.symlink_to("other.ts")
    elif change == "dependency-ancestor-link":
        (project / "draw/alias").symlink_to(project / "draw", target_is_directory=True)
        drawing.write_text(drawing.read_text().replace("./data.json", "./alias/../data.json"))
    elif change == "dependency-escape":
        drawing.write_text(drawing.read_text().replace("./data.json", "../../outside/data.json"))
    elif change in {"markdown-ancestor-link", "markdown-escape"}:
        (project / "alias").symlink_to(project / "draw", target_is_directory=True)
        source = film["sources"][0]
        image = "alias/../image.png" if change == "markdown-ancestor-link" else "../outside/image.png"
        raw = (project / "source.md").read_bytes() + f"\n\n![test]({image})".encode()
        (project / "source.md").write_bytes(raw)
        source["sha256"] = sha256(raw).hexdigest()
        film["units"][0]["sourceRefs"][0]["sha256"] = source["sha256"]
    elif change == "source-hash":
        (project / "source.md").write_text("changed")
    elif change == "source-range":
        film["units"][0]["sourceRefs"][0]["endOffset"] = 1000
    elif change == "builds-link":
        (project / "builds").symlink_to(outside, target_is_directory=True)
    if change in {"speech", "markdown-ancestor-link", "markdown-escape", "source-range"}:
        save_draft(project, draft.sha256, json.dumps(film).encode())

    with pytest.raises(VkfError, match=code):
        snapshot.freeze_input(project, OPTIONS, RUNTIME)
    assert not list((project / "builds").glob("*"))
    assert not list(outside.iterdir())


def test_markdown_and_drawing_relative_paths(tmp_path):
    from vkf.project.edit import save_draft
    from vkf.project.importer import import_markdown

    project = make_drawing_project(tmp_path / "project")
    original = tmp_path / "article"
    original.mkdir()
    (tmp_path / "image.png").write_bytes(b"image")
    (original / "source.md").write_text("# Source\n\n![Image](../image.png)")
    imported = import_markdown(project, original / "source.md")
    draft = read_draft(project)
    film = json.loads(draft.bytes)
    film["entities"][0]["drawingPath"] = "./draw/main.ts"
    save_draft(project, draft.sha256, json.dumps(film).encode())
    drawing = project / "draw/main.ts"
    (project / "draw/data.json").rename(project / "draw-data.json")
    (project / "draw/library.ts").write_text("export {default} from '../draw-data.json';")
    drawing.write_text(drawing.read_text().replace("./data.json", "./library.js"))

    frozen = snapshot.freeze_input(project, OPTIONS, RUNTIME)
    source = next(source for source in frozen.film.sources if source.id == imported.source_id)
    assert not Path(source.original_path).is_absolute()
    assert (frozen.input_dir / source.original_path).read_bytes() == (original / "source.md").read_bytes()
    assert (frozen.input_dir / source.original_path).parent.joinpath("../image.png").read_bytes() == b"image"
    assert (frozen.input_dir / source.image_paths[0]).read_bytes() == b"image"
    assert (frozen.input_dir / source.snapshot_path).parent.parent / "image.png" == (
        frozen.input_dir / source.image_paths[0]
    )
    assert frozen.film.entities[-1].geometry.width == 55
    assert frozen.drawing_resources[0].paths == ["draw/main.ts", "draw/library.ts", "draw-data.json"]


def test_freeze_rejects_changed_source_snapshot_image(tmp_path, project):
    from vkf.project.importer import import_markdown

    original = tmp_path / "notes.md"
    original.write_text("# Source\n\n![Image](image.svg)")
    image = original.with_name("image.svg")
    image.write_bytes(b"<svg/>")
    imported = import_markdown(project, original)
    image.write_bytes(b"<svg><circle/></svg>")
    updated = import_markdown(project, original)
    assert updated.source_id != imported.source_id
    draft = read_draft(project)
    first = snapshot.freeze_input(project, OPTIONS, RUNTIME)
    source = next(item for item in draft.film.sources if item.id == imported.source_id)
    frozen_image = first.input_dir / source.image_paths[0]
    assert frozen_image.read_bytes() == b"<svg/>"

    (project / source.image_paths[0]).write_bytes(image.read_bytes())
    with pytest.raises(VkfError, match="RESOURCE_CORRUPT"):
        snapshot.freeze_input(project, OPTIONS, RUNTIME)
    assert set((project / "builds").iterdir()) == {first.build_dir}
    assert frozen_image.read_bytes() == b"<svg/>"
    assert read_draft(project).bytes == draft.bytes


def test_canonical_json_vectors():
    from vkf.build.models import canonical_json

    assert canonical_json({"z": [1, True], "a": {"中文": "🌱", "b": None}}) == (
        '{"a":{"b":null,"中文":"🌱"},"z":[1,true]}'.encode()
    )
    with pytest.raises(ValueError):
        canonical_json({"a": float("nan")})


def test_resource_edit_during_final_runtime_verification_is_rejected(tmp_path, monkeypatch):
    project = make_drawing_project(tmp_path / "project")
    verify = snapshot.verify_runtime_files

    def edit_after_verify(root, expected, **kwargs):
        verify(root, expected, **kwargs)
        if not kwargs.get("development", False):
            (project / "draw/data.json").write_text('{"width":85}')

    monkeypatch.setattr(snapshot, "verify_runtime_files", edit_after_verify)
    with pytest.raises(VkfError, match="INPUT_CHANGED"):
        snapshot.freeze_input(project, OPTIONS, RUNTIME)
    assert not list((project / "builds").iterdir())


@pytest.mark.skipif(not Path("/tmp").is_symlink(), reason="requires the macOS /tmp alias")
@pytest.mark.parametrize("legacy", [False, True])
def test_freeze_imported_original_under_tmp_alias(tmp_path, legacy):
    from tempfile import TemporaryDirectory

    from vkf.project.edit import save_draft
    from vkf.project.importer import import_markdown

    project = make_drawing_project(tmp_path / "project")
    with TemporaryDirectory(dir="/tmp", prefix="vkf-test-source-") as directory:
        original = Path(directory) / "source.md"
        raw = "# 来源\n\n![图片](pic.png)".encode()
        original.write_bytes(raw)
        original.with_name("pic.png").write_bytes(b"test image")
        imported = import_markdown(project, original)
        draft = read_draft(project)
        source = draft.film.sources[-1]
        if legacy:
            source.original_path = str(original)
            draft = save_draft(project, draft.sha256, draft.film)
        frozen = snapshot.freeze_input(project, OPTIONS, RUNTIME)
        source = next(source for source in frozen.film.sources if source.id == imported.source_id)
        assert not Path(source.original_path).is_absolute()
        assert (frozen.input_dir / source.original_path).read_bytes() == raw
        assert (frozen.input_dir / source.snapshot_path).read_bytes() == raw
        assert (frozen.input_dir / source.image_paths[0]).read_bytes() == b"test image"
        assert read_draft(project).bytes == draft.bytes
