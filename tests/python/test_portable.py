import json
import os
import subprocess
from hashlib import sha256
from shutil import copytree, rmtree, which

from factories import make_drawing_project
from vkf.build.models import BuildOptions, read_build_manifest
from vkf.build.run import run_build
from vkf.build.runtime import RUNTIME_ROOT, capture_runtime
from vkf.delivery import publish
from vkf.delivery.review import ReviewRecord, read_reviews, save_review
from vkf.model.common import FrameRange
from vkf.project.edit import read_draft, save_draft
from vkf.project.snapshot import load_snapshot


def _hashes(directory):
    return {path.relative_to(directory): sha256(path.read_bytes()).hexdigest()
            for path in directory.rglob("*") if path.is_file()}


def _drawn_width(snapshot):
    return next(entity.geometry.width for entity in snapshot.film.entities if entity.id == "owner-child")


def test_portable_resource_collision(tmp_path, monkeypatch):
    origin = tmp_path / "author"
    origin.mkdir()
    author_runtime = origin / "checkout"
    capture_runtime(RUNTIME_ROOT, author_runtime)
    (author_runtime / "node_modules").symlink_to(RUNTIME_ROOT / "node_modules", target_is_directory=True)
    (origin / "skill").mkdir()
    monkeypatch.setattr("vkf.build.run.RUNTIME_ROOT", author_runtime)
    monkeypatch.setattr(publish, "RUNTIME_ROOT", author_runtime)

    project = make_drawing_project(origin / "project")
    (project / "draw").rename(project / "src")
    (project / "src/main.ts").rename(project / "src/custom.ts")
    helper = project / "node_modules/local-assets/helper.ts"
    helper.parent.mkdir(parents=True)
    helper.write_text('export const role = "accent";')
    tile = helper.with_name("tile.svg")
    tile_bytes = (b'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">'
                  b'<rect width="24" height="24" fill="green"/></svg>')
    tile.write_bytes(tile_bytes)
    (project / "src/custom.ts").write_text("""
import { role } from '../node_modules/local-assets/helper.js';
import config from './data.json';
export default owner => {
  if ('drawingPath' in owner || 'assetPath' in owner) throw new Error('unexpected paths');
  return [{
    ...owner, id: 'owner-child', parentId: owner.id, type: 'rect',
    geometry: {...owner.geometry,x:120,y:10,width:config.width,height:50}, data: {colorRole: role},
  }];
};
""")
    source = origin / "outside.md"
    snapshot_path = project / "source.md"
    source_bytes = snapshot_path.read_bytes() + b"\n![Tile](node_modules/local-assets/tile.svg)\n"
    snapshot_path.write_bytes(source_bytes)
    source.write_bytes(source_bytes)
    original_tile = source.parent / tile.relative_to(project)
    original_tile.parent.mkdir(parents=True)
    original_tile.write_bytes(tile_bytes)
    source_hash = sha256(source_bytes).hexdigest()
    draft = read_draft(project)
    draft.film.sources[0].original_path = str(source)
    draft.film.sources[0].sha256 = source_hash
    draft.film.sources[0].image_paths = [tile.relative_to(project).as_posix()]
    for ref in draft.film.units[0].source_refs:
        ref.sha256 = source_hash
    draft.film.entities[0].drawing_path = "src/custom.ts"
    draft.film.settings.width = 320
    draft.film.settings.height = 180
    draft.film.segments[0].duration_frames = 4
    draft.film.segments[1].duration_frames = 4
    draft.film.shots[1].transition_frames = 2
    save_draft(project, draft.sha256, draft.film)

    target = FrameRange(start_frame=0, end_frame=8)
    original = run_build(project, BuildOptions(range=target))
    directory = project / "builds" / original.build_id
    snapshot = load_snapshot(directory, original)
    assert _drawn_width(snapshot) == 55
    second_shot = json.loads((directory / "timeline.json").read_bytes())["shots"][1]
    assert (second_shot["transitionStartFrame"], second_shot["startFrame"]) == (2, 4)
    assert snapshot.film.shots[1].transition_frames == 2
    original_pngs = _hashes(directory / "stages/frames/sequence")
    original_video = sha256((directory / "video.mp4").read_bytes()).hexdigest()
    for kind in ("content", "visual", "av"):
        save_review(project, ReviewRecord(
            build_id=original.build_id, revision_id=original.revision_id, range=target,
            kind=kind, decision="pass", entity_ids=[], phrase_ids=[], reviewer="fixture",
            notes="Synthetic review", reviewed_at="2026-11-08T00:00:00Z",
        ))
    (project / "src/data.json").write_text('{"width":85}')
    resized = run_build(project, BuildOptions(range=target))
    resized_directory = project / "builds" / resized.build_id
    resized_snapshot = load_snapshot(resized_directory, resized)
    assert resized.revision_id != original.revision_id and resized_snapshot.draft_hash == snapshot.draft_hash
    assert _drawn_width(resized_snapshot) == 85
    assert _hashes(resized_directory / "stages/frames/sequence") != original_pngs

    result = publish.publish_build(project, original.build_id)
    assert not result.current
    archived = tmp_path / "archived"
    result.export_dir.rename(archived)
    original_package_hashes = _hashes(archived)
    workspace = tmp_path / "clean-machine"
    copytree(archived, workspace)
    rmtree(origin)
    runtime, imported = workspace / "runtime", workspace / "project"
    portable_film = read_draft(imported).film
    portable_source = portable_film.sources[0]
    assert (imported / portable_source.original_path).read_bytes() == (imported / portable_source.snapshot_path).read_bytes()
    assert portable_source.sha256 == snapshot.film.sources[0].sha256
    assert portable_film.units[0].source_refs == snapshot.film.units[0].source_refs
    portable_image = imported / portable_source.image_paths[0]
    assert portable_image == (imported / portable_source.snapshot_path).parent / "node_modules/local-assets/tile.svg"
    assert portable_image.read_bytes() == tile_bytes
    assert (imported / portable_source.original_path).parent.joinpath(tile.relative_to(project)).read_bytes() == tile_bytes
    drawing = imported / portable_film.entities[0].drawing_path
    assert (drawing.parent / "../node_modules/local-assets/helper.ts").read_text() == 'export const role = "accent";'
    assert json.loads((drawing.parent / "data.json").read_text()) == {"width": 55}

    env = {key: os.environ[key] for key in (
        "PATH", "HOME", "TMPDIR", "FFMPEG_PATH", "FFPROBE_PATH", "PLAYWRIGHT_BROWSERS_PATH",
        "UV_CACHE_DIR", "npm_config_cache",
    ) if key in os.environ}
    uv, npm = which("uv"), which("npm")
    assert uv and npm
    # Install both lock sets in the copy; rendering itself only invokes the prepared interpreter.
    subprocess.run([uv, "sync", "--locked", "--offline", "--no-dev", "--no-install-project"], cwd=runtime, env=env, check=True)
    subprocess.run([npm, "ci", "--offline", "--no-audit", "--no-fund"], cwd=runtime, env=env, check=True)
    assert not (runtime / "node_modules").is_symlink()
    command = [
        str(runtime / ".venv/bin/python"), "-I", str(runtime / "launch.py"),
        "--project", str(imported), "--range", "0:8",
    ]
    launch_options = dict(cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    init = runtime / "src/vkf/__init__.py"
    initial_bytes = init.read_bytes()
    init.write_bytes(initial_bytes + b"\nprint('tampered package executed')\n")
    try:
        corrupted = subprocess.run(command, **launch_options)
        assert corrupted.returncode != 0 and "RUNTIME_CORRUPT" in corrupted.stderr
        assert "tampered package executed" not in corrupted.stdout
        assert not (imported / "builds").exists()
    finally:
        init.write_bytes(initial_bytes)

    launched = subprocess.run(command, check=True, **launch_options)
    build_id = json.loads(launched.stdout)["buildId"]
    rerender_dir = imported / "builds" / build_id
    rerendered = read_build_manifest(rerender_dir)
    assert rerendered is not None and rerendered.media is not None
    regenerated = load_snapshot(rerender_dir, rerendered)
    assert _drawn_width(regenerated) == 55
    regenerated_refs = {ref.path: ref.sha256 for ref in regenerated.resources}
    for ref in snapshot.resources:
        assert regenerated_refs.get(f"portable-assets/{ref.path}", regenerated_refs.get(ref.path)) == ref.sha256
    assert rerendered.build_id != original.build_id and rerendered.media == original.media
    assert rerendered.range == target and rerendered.media.frame_count == 8
    assert _hashes(rerender_dir / "stages/frames/sequence") == original_pngs
    assert sha256((rerender_dir / "video.mp4").read_bytes()).hexdigest() == original_video
    assert not read_reviews(imported, build_id)
    assert _hashes(archived) == original_package_hashes
