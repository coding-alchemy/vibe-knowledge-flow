import json
from hashlib import sha256
from pathlib import Path

import pytest

from conftest import SOURCE_BYTES
from factories import FIXTURES
from vkf.cli import main
from vkf.project.edit import init_project, read_draft
from vkf.project.migrate import inspect_v1, migrate_v1


def _put(root, path, raw):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(raw)


def _write_film(root, film):
    _put(root, "film.json", json.dumps(film, ensure_ascii=False, indent=2).encode() + b"\n")


def _hashes(root):
    return {path.relative_to(root): sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


@pytest.fixture
def legacy(tmp_path):
    source = tmp_path / "old"
    init_project(source)
    film = json.loads((FIXTURES / "silent-v1.json").read_bytes())
    _put(source, "source.md", (FIXTURES / "source.md").read_bytes())
    _write_film(source, film)
    return source, film


@pytest.mark.parametrize(("case", "path", "identifier"), [
    ("silence", None, None),
    ("speech", "/segments/0/kind", "first"),
    ("recording", "/segments/0/recording", "first"),
    ("manifest", "/audio/recordings.json/1/recording", "first"),
    ("bgm", "/tracks/0", "music"),
    ("sfx", "/tracks/0", "music"),
    ("action-sfx", "/actions/0/sfxAssetPath", "move-group"),
])
def test_migrate_audio_matrix(legacy, tmp_path, case, path, identifier):
    source, film = legacy
    _put(source, "audio/unused.wav", b"unused")
    recording = {
        "requestHash": "a" * 64,
        "audio": {"path": "audio/unused.wav", "sha256": "b" * 64},
        "anchors": {"path": "audio/anchors.json", "sha256": "c" * 64},
    }
    entries = [{"segmentId": "unrelated", "recording": recording}]
    if case in {"speech", "recording", "manifest"}:
        segment = film["segments"][0]
        del segment["durationFrames"]
        segment.update(kind="speech", phrases=[
            {"id": "phrase", "displayText": "圆片", "speechText": "圆片", "critical": True}
        ], trailingHoldFrames=30)
        if case == "recording":
            segment["recording"] = recording
        elif case == "manifest":
            entries.append({"segmentId": "first", "recording": recording})
    if case in {"bgm", "sfx"}:
        film["tracks"].append({
            "id": "music", "kind": case, "assetPath": "audio/unused.wav", "gainDb": 0,
            "start": film["shots"][0]["start"], "end": film["shots"][-1]["end"],
        })
    if case == "action-sfx":
        film["actions"][0]["sfxAssetPath"] = "audio/unused.wav"
    _put(source, "audio/recordings.json", json.dumps(entries).encode())
    for historic in ("builds/legacy/reviews.json", ".cache/old", "exports/legacy/manifest.json",
                     "current-export.json"):
        _put(source, historic, b"legacy")
    _write_film(source, film)
    before = _hashes(source)
    destination = tmp_path / "new"
    preview = inspect_v1(source)
    assert not destination.exists()
    report = migrate_v1(source, destination)
    assert report.supported == preview.supported == (path is None)
    assert report.source_project == str(source.resolve())
    assert report.source_draft_hash == before[Path("film.json")]
    assert set(report.history) == {".cache", "builds", "current-export.json", "exports"}
    assert {"audio/unused.wav", "audio/recordings.json"}.issubset(report.unmigrated_files)
    if path is None:
        migrated = read_draft(destination)
        assert migrated.film.schema_version == 2
        assert report.target_draft_hash == migrated.sha256
        assert "voice" not in json.loads(migrated.bytes)["settings"]
        assert json.loads((destination / "migration-report.json").read_bytes())["supported"]
        assert not (destination / "builds").exists()
        assert not (destination / "current-export.json").exists()
        assert not (destination / "audio").exists()
        for font in (source / "assets/fonts").iterdir():
            assert (destination / "assets/fonts" / font.name).read_bytes() == font.read_bytes()
        assert migrated.film.units[0].source_refs[0].model_dump(by_alias=True) == film["units"][0]["sourceRefs"][0]
    else:
        assert any(issue.code == "AUDIO_FEATURE_NOT_IMPLEMENTED" and issue.path == path
                   and identifier in issue.ids for issue in report.diagnostics)
        assert not destination.exists()
    assert _hashes(source) == before


@pytest.mark.parametrize(("case", "code"), [
    ("schema", "SCHEMA_VERSION"),
    ("unknown", "INVALID_RECORD"),
    ("voice-extra", "INVALID_RECORD"),
    ("voice-missing", "INVALID_RECORD"),
    ("bad-hash", "SOURCE_SNAPSHOT_HASH_MISMATCH"),
    ("resource", "RESOURCE_MISSING"),
    ("stale", "SOURCE_STALE"),
])
def test_invalid_input_leaves_no_destination(legacy, tmp_path, case, code):
    source, film = legacy
    if case == "schema":
        film["schemaVersion"] = 2
    elif case == "unknown":
        film["units"][0]["unknownField"] = "must not disappear"
    elif case == "voice-extra":
        film["settings"]["voice"]["unknownField"] = "must not disappear"
    elif case == "voice-missing":
        del film["settings"]["voice"]
    elif case == "bad-hash":
        _put(source, "source.md", b"bad hash")
    elif case == "resource":
        film["entities"][0]["assetPath"] = "missing.png"
    else:
        _put(source, "stale.md", b"new text")
        film["sources"][0]["originalPath"] = "stale.md"
    _write_film(source, film)
    before = _hashes(source)
    destination = tmp_path / "new"
    report = migrate_v1(source, destination)
    assert not report.supported and code in {issue.code for issue in report.diagnostics}
    assert not destination.exists()
    assert _hashes(source) == before


def test_paths_and_atomic_publication(legacy, tmp_path, monkeypatch):
    source, _ = legacy
    existing = tmp_path / "existing"
    existing.mkdir()
    before = _hashes(source)
    for destination in (source, source / "child", tmp_path, existing):
        assert not migrate_v1(source, destination).supported
    from vkf.project import migrate

    publish = migrate._publish_new_directory

    def competing_publish(stage, destination):
        destination.mkdir()
        publish(stage, destination)

    monkeypatch.setattr(migrate, "_publish_new_directory", competing_publish)
    destination = tmp_path / "contended"
    report = migrate_v1(source, destination)
    assert not report.supported
    assert report.diagnostics[0].code == "PROJECT_EXISTS"
    assert not list(destination.iterdir())
    assert not list(tmp_path.glob(".vkf-migrate-*"))
    assert _hashes(source) == before


def test_migrate_bundle_and_authored_dependencies(legacy, tmp_path):
    source, film = legacy
    raw = SOURCE_BYTES + b"![dot](../images/dot.svg)\r\n"
    _put(source, "sources/bundle/docs/ref.md", raw)
    _put(source, "sources/bundle/images/dot.svg", b"<svg/>")
    film["sources"][0].update(
        originalPath=str(tmp_path / "gone/ref.md"), snapshotPath="sources/bundle/docs/ref.md",
        sha256=sha256(raw).hexdigest(), imagePaths=["sources/bundle/images/dot.svg"],
    )
    for collection in ("units", "entities"):
        for record in film[collection]:
            for ref in record["sourceRefs"]:
                ref.update(sha256=sha256(raw).hexdigest(), startOffset=1, endOffset=3)
    film["entities"][0]["drawingPath"] = "draw/mark.ts"
    film["entities"][1]["assetPath"] = "sources/bundle/images/dot.svg"
    _put(source, "draw/mark.ts", b"import data from './data.json'; export default () => data.children;")
    _put(source, "draw/data.json", b'{"children":[]}')
    _write_film(source, film)
    before = _hashes(source)
    destination = tmp_path / "new"
    report = migrate_v1(source, destination)
    assert report.supported, report.diagnostics
    draft = read_draft(destination).film
    migrated = draft.sources[0]
    assert migrated.id == film["sources"][0]["id"]
    assert (destination / migrated.snapshot_path).read_bytes() == raw
    assert (destination / migrated.original_path).read_bytes() == raw
    assert migrated.snapshot_path != migrated.original_path
    assert (destination / migrated.original_path).parent.joinpath("../images/dot.svg").read_bytes() == b"<svg/>"
    assert (destination / "draw/data.json").read_bytes() == b'{"children":[]}'
    for name in ("units", "segments", "entities", "shots", "actions"):
        actual = getattr(draft, name)
        assert [record.id for record in actual] == [record["id"] for record in film[name]]
    assert draft.units[0].source_refs[0].model_dump(by_alias=True) == film["units"][0]["sourceRefs"][0]
    assert _hashes(source) == before


def test_migrated_v1_build(legacy, tmp_path, capsys):
    source, _ = legacy
    _put(source, "builds/legacy/reviews.json", b'[{"decision":"pass"}]')
    before = _hashes(source)
    destination = tmp_path / "new"
    assert main(["migrate", str(source), "--to", str(destination)]) == 0
    assert json.loads(capsys.readouterr().out)["supported"]
    # Rename the original out of reach for the entire real build.
    archived = source.rename(tmp_path / "archive")
    assert main(["render", str(destination), "--range", "0:8", "--draft"]) == 0
    result = json.loads(capsys.readouterr().out)
    directory = Path(result["buildDir"])
    manifest = json.loads((directory / "manifest.json").read_bytes())
    assert manifest["range"] == {"startFrame": 0, "endFrame": 8}
    assert manifest["media"]["frameCount"] == 8
    assert manifest["media"]["decodeErrors"] == []
    assert manifest["media"]["truePeakDbtp"] == -120
    assert Path(result["subtitlePath"]).read_bytes() == b""
    assert not list(destination.rglob("reviews.json"))
    assert _hashes(archived) == before


def test_reimport_migrated_source_keeps_draft_and_references(legacy, tmp_path, capsys):
    source, film = legacy
    raw = SOURCE_BYTES + b"![dot](../images/dot.svg)\r\n"
    digest = sha256(raw).hexdigest()
    _put(source, "sources/old/docs/ref.md", raw)
    _put(source, "sources/old/images/dot.svg", b"<svg/>")
    film["sources"][0].update(
        originalPath=str(tmp_path / "missing/ref.md"), snapshotPath="sources/old/docs/ref.md",
        sha256=digest, imagePaths=["sources/old/images/dot.svg"],
    )
    for collection in ("units", "entities"):
        for record in film[collection]:
            for ref in record["sourceRefs"]:
                ref.update(sha256=digest, startOffset=1, endOffset=3)
    _write_film(source, film)
    destination = tmp_path / "new"
    report = migrate_v1(source, destination)
    assert report.supported, report.diagnostics
    before = read_draft(destination)
    registered = before.film.sources[0]

    assert main(["import", str(destination), str(destination / registered.original_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "sourceId": registered.id, "snapshotPath": registered.snapshot_path,
        "staleUnitIds": [], "draftHash": before.sha256,
    }
    after = read_draft(destination)
    assert after.film.sources == [registered]
    assert after.film.units[0].source_refs == before.film.units[0].source_refs
    assert after.bytes == before.bytes


@pytest.mark.parametrize(("locale", "source_name", "image_names", "legacy_order"), [
    ("zh_CN.UTF-8", "Z.md", ["a.svg"], ["a.svg", "Z.md"]),
    ("zh_CN.UTF-8", "二.md", ["一.svg"], ["一.svg", "二.md"]),
    ("en_US.UTF-8", "二.md", ["一.svg"], ["二.md", "一.svg"]),
    ("en_US.UTF-8", "Z.md", ["a\u200d.svg", "a.svg"], ["a\u200d.svg", "a.svg", "Z.md"]),
], ids=["latin", "english-to-chinese", "chinese-to-english", "stable-ties"])
def test_migrate_verifies_v1_content_addressed_bundle(legacy, tmp_path, monkeypatch, locale,
                                                      source_name, image_names, legacy_order):
    project, film = legacy
    raw = ("# Test\n\n" + "\n".join(f"![dot]({name})" for name in image_names) + "\n").encode()
    files = {source_name: raw, **{name: b"<svg/>" for name in image_names}}
    # v1 localeCompare swaps the Han filenames by locale and keeps encounter order for ties.
    manifest = [{"path": name, "sha256": sha256(files[name]).hexdigest()} for name in legacy_order]
    bundle_hash = sha256(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    prefix = f"sources/{bundle_hash}"
    snapshot = f"{prefix}/{source_name}"
    pictures = [f"{prefix}/{name}" for name in image_names]
    for name, data in files.items():
        _put(project, f"{prefix}/{name}", data)
    digest = sha256(raw).hexdigest()
    film["sources"][0].update(originalPath=f"missing/{source_name}", snapshotPath=snapshot,
                              sha256=digest, imagePaths=pictures)
    for collection in ("units", "entities"):
        for item in film[collection]:
            for ref in item["sourceRefs"]:
                ref.update(sha256=digest, startOffset=1, endOffset=3)
    _write_film(project, film)
    before = _hashes(project)
    monkeypatch.setenv("LANG", locale)
    monkeypatch.setenv("LC_ALL", locale)

    destination = tmp_path / "migrated"
    migrated = migrate_v1(project, destination)
    assert migrated.supported, migrated.diagnostics
    assert read_draft(destination).film.sources[0].snapshot_path == snapshot
    assert _hashes(project) == before

    _put(project, pictures[0], b"<svg><circle/></svg>")
    rejected = inspect_v1(project)
    assert not rejected.supported and rejected.diagnostics[0].code == "RESOURCE_CORRUPT"


def test_destination_symlink_race_preserves_requested_leaf(legacy, tmp_path, monkeypatch):
    from vkf.project import migrate

    source, _ = legacy
    before = _hashes(source)
    destination = tmp_path / "new"
    unrelated = tmp_path / "unrelated"
    present = migrate._present
    requested = destination.parent.resolve() / destination.name

    def create_link_after_check(path):
        exists = present(path)
        if path == requested and not exists:
            destination.symlink_to(unrelated)
        return exists

    monkeypatch.setattr(migrate, "_present", create_link_after_check)
    report = migrate_v1(source, destination)
    assert not report.supported
    assert report.diagnostics[0].code == "PROJECT_EXISTS"
    assert destination.readlink() == unrelated
    assert not unrelated.exists()
    assert _hashes(source) == before


@pytest.mark.parametrize("dangling", [False, True])
def test_migrate_legacy_original_symlink(legacy, tmp_path, dangling):
    source, film = legacy
    original = tmp_path / "real" / "input.md"
    raw = (source / "source.md").read_bytes()
    if not dangling:
        _put(tmp_path, "real/input.md", raw)
    alias = source / "original.md"
    alias.symlink_to(original)
    film["sources"][0]["originalPath"] = "original.md"
    _write_film(source, film)

    before = _hashes(source)
    destination = tmp_path / "new"
    assert inspect_v1(source).supported
    report = migrate_v1(source, destination)
    assert report.supported, report.diagnostics
    migrated = read_draft(destination).film.sources[0]
    editable = destination / migrated.original_path
    assert editable.is_file() and not editable.is_symlink()
    assert editable.read_bytes() == (destination / migrated.snapshot_path).read_bytes() == raw
    assert editable != destination / migrated.snapshot_path
    assert alias.readlink() == original
    assert _hashes(source) == before
    if dangling:
        assert not original.exists()
    else:
        assert original.read_bytes() == raw
