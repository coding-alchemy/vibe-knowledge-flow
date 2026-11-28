import json
import platform
import sys
from hashlib import sha256
from shutil import copyfile
from pathlib import Path

import pytest

from vkf.model.common import FrameRange, VkfError
from vkf.model.worker import FramesResult, InspectLayoutPayload, LayoutReport, RenderFramesPayload, WorkerRequest
from vkf.timeline.models import FrameVisibility, SubtitleCue
from vkf.timeline.packet import SceneResource
from vkf.worker import call_worker

from factories import FIXTURES, scene_packet, silent_film

ROOT = FIXTURES.parents[2]


def render(packet, output: Path, start: int, end: int, resources_root: Path = ROOT):
    output.mkdir()
    packet_path = output / "scene.json"
    packet_path.write_text(packet.model_dump_json(by_alias=True))
    result = call_worker(WorkerRequest(
        protocol_version=1, request_id="frames", operation="render-frames",
        payload=RenderFramesPayload(packet_path=str(packet_path), resources_root=str(resources_root),
                                    range=FrameRange(start_frame=start, end_frame=end)),
    ), runtime=ROOT, output_dir=output, timeout_s=60)
    assert isinstance(result.payload, FramesResult)
    assert [frame.frame for frame in result.payload.frames] == list(range(start, end))
    assert result.output_refs == [frame.asset for frame in result.payload.frames]
    return {frame.frame: (output / frame.asset.path).read_bytes() for frame in result.payload.frames}


def test_seek_matches_sequence(tmp_path):
    packet = scene_packet()
    # Extend the silent fixture to a third shot with a different camera.
    packet.total_frames = 90
    packet.shots[1].end_frame = 60
    packet.shots.append(packet.shots[1].model_copy(update={
        "id": "third", "start_frame": 60, "end_frame": 90, "transition_start_frame": 48,
    }))
    packet.shots[-1].camera = packet.shots[-1].camera.model_copy(update={"x": 40})
    for entity in packet.entities[:-1]:
        entity.visible.end_frame = 90

    def direct_frame(frame):
        return render(packet, tmp_path / "direct", frame, frame + 1)[frame]

    def sequential_frame(frame):
        return render(packet, tmp_path / "sequence", 0, frame + 1)[frame]

    assert direct_frame(50) == sequential_frame(50)


def test_frozen_png_baseline(tmp_path):
    packet = scene_packet()
    frames = render(packet, tmp_path / "on", 0, 60)
    baseline = FIXTURES / "baseline"
    metadata = json.loads((baseline / "toolchain.json").read_bytes())
    packet.show_sources = False
    sources_off = render(packet, tmp_path / "off", 27, 28)[27]
    assert frames[27] != sources_off
    if (sys.platform, platform.machine()) != (metadata["platform"], metadata["arch"]):
        return  # PNG raster bytes are platform-specific.
    for name in metadata["files"]:
        if name.startswith("sources-on-"):
            frame = int(name.removesuffix(".png").split("-")[-1])
            assert frames[frame] == (baseline / name).read_bytes(), name
    assert sources_off == (baseline / "sources-off-027.png").read_bytes()


@pytest.mark.parametrize("observed", ["group", "token"])
def test_observation_geometry_stays_stable_for_ten_frames(tmp_path, observed):
    film = silent_film()
    film.shots[0].entity_ids = ["group"]
    film.actions[0].entity_id = observed
    film.actions[0].duration_frames = 8
    film.shots[0].observation[0].frames = 10
    packet = scene_packet(film=film)
    assert packet.actions[0].end_frame == 12
    frames = render(packet, tmp_path / "hold", 11, 22)
    assert len({frames[index] for index in range(12, 22)}) == 1
    assert frames[11] != frames[12]


def test_shared_interval_in_three_appearances(tmp_path):
    outputs = []
    for name, theme, background in [
        ("paper", "warm-paper", None),
        ("diagram", "clear-diagram", None),
        ("recolored", "clear-diagram", "#ddeeff"),
    ]:
        frames = render(scene_packet(theme, background), tmp_path / name, 24, 26)
        outputs.append(frames)
    assert all(len({frames[index] for frames in outputs}) == 3 for index in [24, 25])



def test_layout_uses_burned_caption(tmp_path):
    packet = scene_packet()
    packet.show_sources = False
    text = packet.entities[2]
    text.data = {"text": "画面文字", "fontSize": 24}
    text.geometry.x, text.geometry.y = packet.width / 2 - 30, 490
    text.space = "screen"
    text.visible = FrameVisibility(start_frame=8, end_frame=10)
    packet.entities = [text]
    packet.actions = []
    packet.shots[0].entity_ids = [text.id]
    packet.cues = [SubtitleCue(phrase_id="caption", display_text="字幕", start_sample=12800, end_sample=16000)]
    path = tmp_path / "scene.json"

    def inspect():
        path.write_text(packet.model_dump_json(by_alias=True))
        result = call_worker(WorkerRequest(
            protocol_version=1, request_id="layout", operation="inspect-layout",
            payload=InspectLayoutPayload(packet_path=str(path), resources_root=str(ROOT), frames=[7, 8, 9, 10]),
        ), runtime=ROOT, output_dir=tmp_path, timeout_s=30)
        assert isinstance(result.payload, LayoutReport)
        assert result.payload.sampled_frames == [7, 8, 9, 10]
        return result.payload.diagnostics

    assert any(d.code == "TEXT_OCCLUSION" and d.frame == 8 for d in inspect())
    packet.subtitles.burn_in = False
    assert inspect() == []


def test_frame_worker_reports_missing_font_and_blocked_source_badge(tmp_path):
    packet = scene_packet()
    font = packet.theme.font_paths[0]
    packet.theme.font_paths = ["assets/fonts/missing.ttf"]
    with pytest.raises(VkfError) as missing:
        render(packet, tmp_path / "missing", 0, 1)
    assert missing.value.diagnostics[0].code == "FONT_MISSING"
    assert not list((tmp_path / "missing").glob("frames-*"))

    packet.theme.font_paths = [font]
    # A full-canvas foreground rectangle follows the actual backmost rectangle.
    shape = packet.entities[3].model_copy(deep=True, update={
        "id": "foreground", "space": "screen", "layer": 100,
    })
    shape.geometry.x, shape.geometry.y = 0, 0
    shape.geometry.width, shape.geometry.height = packet.width, packet.height
    backdrop = shape.model_copy(update={"id": "backdrop", "layer": -100})
    packet.entities.extend([backdrop, shape])
    packet.shots[0].entity_ids.extend([backdrop.id, shape.id])
    with pytest.raises(VkfError) as blocked:
        render(packet, tmp_path / "blocked", 0, 1)
    assert blocked.value.diagnostics[0].code == "SOURCE_BADGE_NO_SPACE"
    assert "frame 0" in blocked.value.diagnostics[0].message
    assert not list((tmp_path / "blocked").glob("frames-*"))


def test_image_path_is_literal_and_verified_before_browser_use(tmp_path):
    packet = scene_packet()
    packet.show_sources = False
    root = tmp_path / "resources"
    for font in packet.theme.font_paths:
        (root / font).parent.mkdir(parents=True, exist_ok=True)
        copyfile(ROOT / font, root / font)
    path = "synthetic 字#?.svg"
    image = root / path
    image.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
                     '<rect width="10" height="10" fill="red"/></svg>')
    packet.resources.append(SceneResource(id=path, path=path, sha256=sha256(image.read_bytes()).hexdigest()))
    card = packet.entities[3]
    card.type, card.asset_path = "image", path
    assert render(packet, tmp_path / "image", 0, 1, root)[0].startswith(b"\x89PNG")

    image.write_text("changed")
    with pytest.raises(VkfError) as corrupt:
        render(packet, tmp_path / "corrupt", 0, 1, root)
    assert corrupt.value.diagnostics[0].code == "RESOURCE_HASH"

    outside = tmp_path / "outside.svg"
    image.rename(outside)
    image.symlink_to(outside)
    with pytest.raises(VkfError) as linked:
        render(packet, tmp_path / "linked", 0, 1, root)
    assert linked.value.diagnostics[0].code == "RESOURCE_PATH"
