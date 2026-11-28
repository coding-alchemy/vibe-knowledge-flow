import json
from pathlib import Path

from vkf.project import timeline as cli

from vkf.cli import main
from vkf.model.common import AssetRef
from vkf.project.edit import init_project, save_draft
from vkf.themes import load_theme
from vkf.timeline.compile import compile_timeline
from vkf.timeline.packet import ScenePacket, build_scene_packet

from factories import FIXTURES, film_data, make_drawing_project, silent_film


def test_numeric_packet():
    film = silent_film()
    theme = load_theme(film.settings.theme_id, "#d4e5f6")
    film.sources.insert(0, film.sources[0].model_copy(update={"id": "earlier-source"}))
    film.units.append(film.units[0].model_copy(update={"id": "unused", "used": False}))
    film.shots[1].unit_refs.append("unused")
    timeline = compile_timeline(film, theme)
    asset = AssetRef(path="source.md", sha256=film.sources[0].sha256)
    packet = build_scene_packet(film, timeline, theme, [asset], "build", "revision")
    raw = packet.model_dump_json(by_alias=True)
    assert ScenePacket.model_validate_json(raw, by_alias=True, by_name=False) == packet
    assert (packet.protocol_version, packet.build_id, packet.revision_id) == (1, "build", "revision")
    assert (packet.width, packet.height, packet.fps, packet.total_frames) == (960, 540, 30, 60)
    assert packet.theme.background == "#d4e5f6"
    assert [source.id for source in packet.sources] == ["earlier-source", "synthetic-source"]
    assert [unit.id for unit in packet.units] == ["circle"]
    assert packet.shots[1].unit_refs == ["circle", "unused"]
    assert packet.shots[1].transition_start_frame == 24
    assert [shot.entity_ids for shot in packet.shots] == [shot.entity_ids for shot in film.shots]
    assert [entity.id for entity in packet.entities] == [entity.id for entity in film.entities]
    assert packet.entities[1].parent_id == "group"
    assert packet.entities[2].data["attachTo"] == "token"
    assert packet.entities[4].data["fromId"] == "token"
    assert packet.entities[-1].visible.model_dump(by_alias=True) == {"startFrame": 24, "endFrame": 38}
    assert packet.resources[0].id == asset.path
    assert packet.resources[0].sha256 == asset.sha256
    assert packet.cues == []
    assert '"offsetFrames"' not in raw and '"observation"' not in raw


def test_timeline_cli_verifies_expands_and_does_not_create_build(tmp_path, capsys):
    project = make_drawing_project(tmp_path / "synthetic")
    assert main(["timeline", str(project)]) == 0
    assert json.loads(capsys.readouterr().out)["totalFrames"] == 60
    before = (project / "timeline.json").read_bytes()
    assert json.loads(before)["totalSamples"] == 96000
    assert (project / "subtitles.srt").read_bytes() == b""
    assert not (project / "builds").exists()

    # Corrupt the drawing output. The timeline must go through drawing expansion
    # before publishing a fresh diagnostic result.
    (project / "draw/main.ts").write_text("export default () => [null];")
    assert main(["timeline", str(project)]) == 1
    assert "DRAWING" in capsys.readouterr().err
    assert (project / "timeline.json").read_bytes() == before
    assert not (project / "builds").exists()


def test_timeline_cli_preserves_inputs_at_output_paths(tmp_path, capsys):
    project = tmp_path / "synthetic"
    draft = init_project(project)
    raw = (FIXTURES / "source.md").read_bytes()
    output = project / "timeline.json"
    output.write_bytes(raw)
    data = film_data("silent")
    data["sources"][0].update(originalPath=output.name, snapshotPath=output.name)
    save_draft(project, draft.sha256, json.dumps(data).encode())

    assert main(["timeline", str(project)]) == 1
    assert "RESOURCE_PATH" in capsys.readouterr().err
    assert output.read_bytes() == raw
    assert not (project / "subtitles.srt").exists()


def test_timeline_cli_rejects_film_symlink_to_output(tmp_path, capsys):
    project = tmp_path / "synthetic"
    draft = init_project(project)
    film = project / "film.json"
    output = project / "timeline.json"
    film.rename(output)
    film.symlink_to(output.name)

    assert main(["timeline", str(project)]) == 1
    assert "RESOURCE_PATH" in capsys.readouterr().err
    assert film.read_bytes() == output.read_bytes() == draft.bytes
    assert not (project / "subtitles.srt").exists()


def test_timeline_cli_rejects_theme_changed_during_expansion(tmp_path, capsys, monkeypatch):
    project = tmp_path / "synthetic"
    draft = init_project(project)
    data = film_data("silent")
    data["actions"][0].pop("durationFrames")
    data["shots"][0]["observation"] = []
    (project / "source.md").write_bytes((FIXTURES / "source.md").read_bytes())
    save_draft(project, draft.sha256, json.dumps(data).encode())

    runtime = tmp_path / "runtime"
    relative = "assets/themes/warm-paper.json"
    live_theme = runtime / relative
    live_theme.parent.mkdir(parents=True)
    raw = (cli.RUNTIME_ROOT / relative).read_bytes()
    live_theme.write_bytes(raw)
    monkeypatch.setattr(cli, "RUNTIME_ROOT", runtime)
    expand = cli.expand_film

    def expand_and_change_theme(*args):
        expanded = expand(*args)
        changed = json.loads(raw)
        changed["motionDefaults"]["x"] = 17
        live_theme.write_text(json.dumps(changed))
        return expanded

    monkeypatch.setattr(cli, "expand_film", expand_and_change_theme)
    assert main(["timeline", str(project)]) == 1
    assert "INPUT_CHANGED" in capsys.readouterr().err
    assert not (project / "timeline.json").exists()
    assert not (project / "subtitles.srt").exists()


def test_timeline_cli_preflights_both_output_types(tmp_path, capsys):
    project = tmp_path / "synthetic"
    init_project(project)
    (project / "timeline.json").mkdir()
    subtitle = project / "subtitles.srt"
    subtitle.write_bytes(b"previous subtitles")

    assert main(["timeline", str(project)]) == 1
    assert "RESOURCE_PATH" in capsys.readouterr().err
    assert subtitle.read_bytes() == b"previous subtitles"
