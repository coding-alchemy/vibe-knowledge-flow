import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from factories import make_drawing_project
from music_fixtures import music_source
from test_music_assets import adopt
from vkf.model.common import VkfError
from vkf.project.edit import read_draft, save_draft


def materials(tmp_path):
    from vkf.authoring.models import VISUAL
    from vkf.sources.capture import capture_markdown

    donor = make_drawing_project(tmp_path / "task")
    film = json.loads((donor / "film.json").read_bytes())
    entity = film["entities"][0]
    del entity["visible"]
    entity["sourceRefs"] = []
    (donor / "draw/main.ts").write_text("""import width from './helper.js';
export default owner => [{...owner, id: owner.id + '-child', parentId: owner.id,
type: 'rect', semanticRole: 'accent', geometry: {...owner.geometry, x: 0, y: 0, width, height: 40}}];""")
    (donor / "draw/helper.js").write_text("import data from './data.json'; export default data.width;")
    files = [dict(path=path.relative_to(donor).as_posix(), sha256=sha256(path.read_bytes()).hexdigest())
             for path in (donor / "draw").iterdir()]
    visual = VISUAL.validate_json(json.dumps({
        "schemaVersion": 1, "stage": "visual", "scope": "assets", "inputs": [], "sources": [],
        "context": {"canvas": {"width": 960, "height": 540, "fps": 30, "themeId": "warm-paper"}, "viewingWidths": [390]},
        "files": files, "diagnostics": [], "entities": [entity],
    }))
    originals = tmp_path / "original"
    originals.mkdir()
    (originals / "source.md").write_text("# 展签\n\n![演示](图.png)\n")
    (originals / "图.png").write_bytes(b"synthetic-image")
    bundle = capture_markdown(originals / "source.md", donor)
    original, metadata = music_source(originals / "music", [(200, -100)] * 4800)
    music = adopt(original, metadata, donor)
    return donor, originals, bundle, visual, music


def test_materialized_assets_survive_task_removal(tmp_path, monkeypatch):
    from vkf.build.models import BuildOptions
    from vkf.build.run import run_build
    from vkf.model.common import FrameRange
    from vkf.project.materialize import materialize_music, materialize_sources, materialize_visual

    donor, originals, bundle, visual, music = materials(tmp_path)
    project = make_drawing_project(tmp_path / "project")
    original = read_draft(project)
    wav = (donor / music.audio.path).read_bytes()

    def forbidden(*args, **kwargs):
        raise AssertionError("Materialization must not normalize music again")

    monkeypatch.setattr("vkf.music.assets._normalize", forbidden)
    sources = materialize_sources(project, donor, bundle)
    graphics = materialize_visual(project, donor, visual)
    track = materialize_music(project, donor, music)
    assert (project / track.asset.audio.path).read_bytes() == wav
    assert read_draft(project).bytes == original.bytes
    assert sources.sources[0].id == bundle.sources[0].id
    assert materialize_music(project, donor, music).report.copied == []
    film = json.loads(original.bytes)
    film["sources"] = [item.model_dump(by_alias=True) for item in sources.sources]
    film["units"][0]["sourceRefs"] = []
    authored = graphics.entities[0].model_dump(by_alias=True)
    film["entities"] = [authored | {"visible": film["entities"][0]["visible"]}]
    start = film["shots"][0]["start"]
    film["tracks"] = [{"kind": "bgm", "id": "bed", "asset": track.asset.audio.model_dump(by_alias=True),
                       "licenseRef": track.asset.provenance.model_dump(by_alias=True), "gainDb": -3,
                       "start": start, "end": start | {"offsetFrames": 2}}]
    save_draft(project, original.sha256, json.dumps(film).encode())
    shutil.rmtree(donor)
    shutil.rmtree(originals)
    build = run_build(project, BuildOptions(range=FrameRange(start_frame=0, end_frame=8), draft=True))
    assert build.media.frame_count == 8 and not build.media.decode_errors
    scene = json.loads((project / "builds" / build.build_id / "scene.json").read_bytes())
    assert next(item for item in scene["entities"] if item["id"] == "owner-child")["geometry"]["width"] == 55


@pytest.mark.parametrize("kind", ["sources", "visual", "music"])
def test_materialize_rejects_changed_files(tmp_path, kind):
    from vkf.project.materialize import materialize_music, materialize_sources, materialize_visual

    donor, _, bundle, visual, music = materials(tmp_path)
    project = make_drawing_project(tmp_path / "project")
    original = read_draft(project)
    operation, value, path = {
        "sources": (materialize_sources, bundle, bundle.sources[0].image_paths[0]),
        "visual": (materialize_visual, visual, "draw/data.json"),
        "music": (materialize_music, music, music.provenance.path),
    }[kind]
    (donor / path).write_bytes(b"changed")
    with pytest.raises(VkfError):
        operation(project, donor, value)
    assert read_draft(project).bytes == original.bytes
