import json
import shutil
import struct
import zlib
from pathlib import Path

import pytest

from factories import film_data
from vkf.build.cache import group_record, plan_rebuild, shot_groups, verify_group
from vkf.build.models import (
    STAGES, BuildManifest, BuildOptions, Snapshot, SnapshotRecord, StageRecord, Toolchain, asset_ref, model_bytes,
    read_build_manifest,
)
from vkf.model.common import VkfError
from vkf.model.film import parse_film
from vkf.themes import load_theme
from vkf.timeline.compile import compile_timeline
from vkf.timeline.packet import build_scene_packet


@pytest.fixture
def cache_case(tmp_path, request):
    data = film_data("silent")
    data["shots"][0]["observation"] = []
    data["shots"][1]["transitionFrames"] = 0
    data["segments"].append({**data["segments"][1], "id": "third"})
    anchor = {"kind": "segment", "segmentId": "third", "edge": "start", "offsetFrames": 0}
    data["shots"].append({
        **data["shots"][1], "id": "third-shot", "start": anchor, "end": {**anchor, "edge": "end"},
        "entityIds": ["boundary"], "transitionFrames": 4, "unitRefs": ["later"],
    })
    data["units"].append({**data["units"][0], "id": "later"})
    data["shots"][1].update(entityIds=["link"], unitRefs=["later"])
    data["entities"][0]["drawingPath"] = getattr(request, "param", "draw/main.ts")

    def snapshot():
        film = parse_film(json.dumps(data).encode())
        refs = [asset_ref(name, name.encode()) for name in ("draw/main.ts", "draw/data.json", "font.ttf")]
        return Snapshot(
            build_id="current", revision_id="a" * 64, draft_hash="b" * 64, build_dir=tmp_path / "current",
            input_dir=tmp_path / "current/input", runtime_dir=tmp_path / "current/runtime",
            film=film, authored_entities=film.entities, resources=refs,
            drawing_resources=[{"entry": "draw/main.ts", "paths": ["draw/main.ts", "draw/data.json"]}],
            toolchain=Toolchain(
                python_version="3.12", node_version="24", chromium_version="141", ffmpeg_version="9",
                ffprobe_version="9", os="synthetic", arch="test", protocol_version=1,
                python_lock_sha256="c" * 64, node_lock_sha256="d" * 64, runtime_sha256="e" * 64,
                theme_ref=asset_ref("theme.json", b""), font_refs=refs[-1:],
            ),
            options=BuildOptions(),
        )

    original = snapshot()
    theme = load_theme(original.film.settings.theme_id)
    timeline = compile_timeline(original.film, theme)
    packet = build_scene_packet(original.film, timeline, theme, original.resources, "previous", original.revision_id)
    previous_dir = tmp_path / "previous"
    groups = shot_groups(original, timeline)
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    png = (bytes.fromhex("89504e470d0a1a0a")
           + chunk(b"IHDR", struct.pack(">II", packet.width, packet.height) + b"\x08\x00\x00\x00\x00")
           + chunk(b"IDAT", zlib.compress(bytes((packet.width + 1) * packet.height)))
           + chunk(b"IEND", b""))
    for index, group in enumerate(groups):
        record = group_record(original, packet, group)
        for frame in range(30):
            path = Path("stages/frame-cache") / str(index) / f"{frame:08d}.png"
            target = previous_dir / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(png)
            record.output_refs.append(asset_ref(path.as_posix(), png))
        group.cache = record

    frozen = SnapshotRecord(
        **original.model_dump(exclude={"build_dir", "input_dir", "runtime_dir", "build_id"}), build_id="previous",
    )
    for ref in frozen.resources:
        resource = previous_dir / "input" / ref.path
        resource.parent.mkdir(parents=True, exist_ok=True)
        resource.write_bytes(ref.path.encode())
    (previous_dir / "input/film.json").write_bytes(model_bytes(frozen.film))
    (previous_dir / "snapshot.json").write_bytes(model_bytes(frozen))
    (previous_dir / "scene.json").write_bytes(model_bytes(packet))
    previous = BuildManifest(
        build_id="previous", revision_id=original.revision_id, range=None, draft=False, toolchain=original.toolchain,
        snapshot_ref=asset_ref("snapshot.json", model_bytes(frozen)), runtime_ref=asset_ref("runtime.json", b""),
        stages={stage: StageRecord(input_hash="0" * 64, output_refs=[], diagnostics=[]) for stage in STAGES},
        groups=groups, compiled={"scene": asset_ref("scene.json", model_bytes(packet))},
        outputs=[], media=None, started_at="synthetic",
    )

    def plan(current=None):
        current = current or snapshot()
        next_timeline = compile_timeline(current.film, theme)
        next_packet = build_scene_packet(current.film, next_timeline, theme, current.resources,
                                         current.build_id, current.revision_id)
        return plan_rebuild(previous, current, next_timeline, packet=next_packet)

    return data, snapshot, previous, previous_dir, plan


@pytest.mark.parametrize("damage", ["hash", "extra", "empty", "range", "dimensions", "foreign-directory"])
def test_only_verified_prefix_reused(cache_case, damage):
    _, _, previous, root, plan = cache_case
    record = previous.groups[1].cache
    first = root / record.output_refs[0].path
    assert [group.range.end_frame - group.range.start_frame for group in previous.groups] == [30, 30, 30]
    assert plan().reused_group_ids == ["opening", "result", "third-shot"]
    assert verify_group(record, root)
    if damage == "hash":
        first.write_bytes(b"broken")
    elif damage == "extra":
        (first.parent / "00000030.png").write_bytes(first.read_bytes())
    elif damage == "empty":
        record.output_refs.clear()
    elif damage == "range":
        record.range = record.range.model_copy(update={"end_frame": 61})
    elif damage == "foreign-directory":
        shutil.copytree(first.parent, root / "other")
        for ref in record.output_refs:
            ref.path = "other/" + Path(ref.path).name
    else:
        raw = bytearray(first.read_bytes())
        raw[19] ^= 1
        first.write_bytes(raw)
        record.output_refs[0] = asset_ref(record.output_refs[0].path, raw)
    assert not verify_group(record, root)
    result = plan()
    assert result.reused_group_ids == ["opening"]
    assert result.rebuilt_group_ids == ["result", "third-shot"]


def test_previous_scene_bytes_are_required(cache_case):
    _, _, _, root, plan = cache_case
    (root / "scene.json").write_bytes(b"damaged scene packet")
    result = plan()
    assert result.reused_group_ids == []
    assert result.reasons[0].code == "CACHE_INPUT_INVALID"


@pytest.mark.parametrize("cache_case", ["./draw/main.ts", "draw//main.ts"], indirect=True)
def test_drawing_alias_keeps_json_dependency_in_group_key(cache_case):
    _, snapshot, _, _, plan = cache_case
    current = snapshot()
    current.resources = [asset_ref(ref.path, b'{"unused":1}') if ref.path == "draw/data.json" else ref
                         for ref in current.resources]
    assert plan().reused_group_ids == ["opening", "result", "third-shot"]
    changed = plan(current)
    assert changed.reused_group_ids == []
    assert changed.reasons[0].code == "GROUP_RESOURCES_CHANGED"


@pytest.mark.parametrize("marker", [None, 2.0, "2", 1])
def test_persisted_build_manifest_requires_explicit_v2_marker(cache_case, marker):
    _, _, previous, root, _ = cache_case
    previous.stages = {stage: StageRecord(input_hash="0" * 64, output_refs=[], diagnostics=[]) for stage in STAGES}
    manifest = root / "manifest.json"
    manifest.write_bytes(model_bytes(previous))
    assert read_build_manifest(root) == previous
    raw = json.loads(manifest.read_bytes())
    if marker is None:
        del raw["manifestVersion"]
    else:
        raw["manifestVersion"] = marker
    manifest.write_text(json.dumps(raw))
    with pytest.raises(VkfError, match="BUILD_MANIFEST_INVALID"):
        read_build_manifest(root)


@pytest.mark.parametrize(("change", "prefix"), [
    ("entering-camera", ["opening"]),
    ("parent", []),
    ("attachment", []),
    ("connector-endpoint", []),
    ("drawing-json", []),
    ("font", []),
    ("source-badge", ["opening"]),
    ("toolchain", []),
    ("draft-option", []),
    ("revision-only", ["opening", "result", "third-shot"]),
])
def test_group_keys_use_compiled_picture_and_dependencies(cache_case, change, prefix):
    data, snapshot, _, _, plan = cache_case
    entities = {entity["id"]: entity for entity in data["entities"]}
    if change == "entering-camera":
        data["shots"][2]["camera"] = {"x": 14, "y": 10, "zoom": 1.05}
    elif change == "parent":
        entities["group"]["geometry"]["rotation"] = 10
    elif change == "attachment":
        label = next(entity for entity in entities.values() if "attachTo" in entity["data"])
        label["data"]["labelOffset"] = {"x": 13, "y": 4}
    elif change == "connector-endpoint":
        entities[entities["link"]["data"]["toId"]]["geometry"]["rotation"] = 10
    elif change == "source-badge":
        data["units"][1]["sourceRefs"] = [{**data["units"][1]["sourceRefs"][0], "heading": ["更新来源"]}]
    current = snapshot()
    if change in {"drawing-json", "font"}:
        name = "draw/data.json" if change == "drawing-json" else "font.ttf"
        current.resources = [asset_ref(name, b"updated") if ref.path == name else ref for ref in current.resources]
        if change == "font":
            current.toolchain.font_refs = current.resources[-1:]
    elif change == "toolchain":
        current.toolchain.chromium_version = "142"
    elif change == "draft-option":
        current.options.draft = True
    elif change == "revision-only":
        current.revision_id = "f" * 64
        current.draft_hash = "1" * 64
    assert plan(current).reused_group_ids == prefix
