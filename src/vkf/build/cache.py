from hashlib import sha256
from pathlib import Path

from ..model.common import Diagnostic, FrameRange, VkfError
from ..model.film import entity_parents, shot_members
from ..project import resource_path
from ..project.snapshot import load_snapshot, read_frozen_ref
from ..themes import load_theme
from ..timeline.compile import SAMPLES_PER_FRAME
from ..timeline.models import CompiledTimeline
from ..timeline.packet import ScenePacket, build_scene_packet
from .models import BuildManifest, CacheRecord, RebuildPlan, ShotGroup, Snapshot, asset_ref, canonical_json

_PNG_HEADER = bytes.fromhex("89504e470d0a1a0a0000000d49484452")


def frame_name(index: int) -> str:
    return f"{index:08d}.png"


def group_directory(index: int) -> Path:
    return Path("stages/frame-cache") / str(index)


def shot_groups(snapshot: Snapshot, timeline: CompiledTimeline) -> list[ShotGroup]:
    start = snapshot.options.range.start_frame if snapshot.options.range else 0
    end = snapshot.options.range.end_frame if snapshot.options.range else timeline.total_frames
    groups = []
    for shot in timeline.shots:
        first, last = max(shot.start_frame, start), min(shot.end_frame, end)
        if first < last:
            groups.append(ShotGroup(id=shot.id, range=FrameRange(start_frame=first, end_frame=last)))
    return groups


def group_record(snapshot: Snapshot, packet: ScenePacket, group: ShotGroup) -> CacheRecord:
    first, end = group.range.start_frame, group.range.end_frame
    shots = [shot for shot in packet.shots if shot.transition_start_frame < end and shot.end_frame > first]
    relationships = entity_parents(packet.entities)
    included = shot_members((entity_id for shot in shots for entity_id in shot.entity_ids), relationships)
    shown = [
        entity for entity in packet.entities
        if entity.id in included and entity.visible.start_frame < end and entity.visible.end_frame > first
        and entity.visible.start_frame < entity.visible.end_frame
    ]

    # Geometry can depend on entities outside the visible shot, including connector endpoints.
    required = {entity.id for entity in shown}
    required.update(
        endpoint for entity in shown if entity.type == "connector"
        for endpoint in (entity.data.get("fromId"), entity.data.get("toId")) if isinstance(endpoint, str)
    )
    while True:
        parents = {parent for entity_id in required for parent in relationships.get(entity_id, ())}
        if parents <= required:
            break
        required.update(parents)

    units = {unit_id for shot in shots for unit_id in shot.unit_refs}
    used_units = [unit.model_dump(by_alias=True) for unit in packet.units if unit.id in units and packet.show_sources]
    source_ids = {ref.source_id for unit in packet.units if unit.id in units for ref in unit.source_refs}
    source_ids.update(ref.source_id for entity in shown for ref in entity.source_refs)
    # The displayed number is the source's original position, even when other sources are absent.
    sources = [(index, source.model_dump(by_alias=True)) for index, source in enumerate(packet.sources)
               if packet.show_sources and source.id in source_ids]

    shown_ids = {entity.id for entity in shown}
    picture = []
    for entity in packet.entities:
        if entity.id not in required:
            continue
        excluded = {"semantic_role"}
        if entity.id not in shown_ids:
            excluded.add("visible")
        if not packet.show_sources or entity.id not in shown_ids:
            excluded.add("source_refs")
        picture.append(entity.model_dump(by_alias=True, exclude=excluded))
    resource_paths = {*packet.theme.resource_paths, *(ref.path for ref in snapshot.toolchain.font_refs)}
    resource_paths.update(Path(entity.asset_path).as_posix() for entity in shown if entity.asset_path is not None)
    drawing_entries = {Path(entity.drawing_path).as_posix() for entity in snapshot.authored_entities
                       if entity.id in required and entity.drawing_path is not None}
    resource_paths.update(path for drawing in snapshot.drawing_resources if drawing.entry in drawing_entries
                          for path in drawing.paths)
    resources = [ref.model_dump(by_alias=True) for ref in sorted(snapshot.resources, key=lambda item: item.path)
                 if ref.path in resource_paths]
    return CacheRecord(
        input_hash=sha256(canonical_json({
            "group": [group.id, first, end],
            "options": snapshot.options.model_dump(by_alias=True),
            "width": packet.width, "height": packet.height, "fps": packet.fps,
            "theme": packet.theme.model_dump(by_alias=True), "subtitles": packet.subtitles.model_dump(by_alias=True),
            "showSources": packet.show_sources, "sources": sources, "units": used_units,
            "shots": [shot.model_dump(by_alias=True, exclude=set() if packet.show_sources else {"unit_refs"})
                      for shot in shots],
            "visibleIds": [entity.id for entity in shown], "picture": picture,
            "actions": [action.model_dump(by_alias=True) for action in packet.actions
                        if action.entity_id in required and action.start_frame < end],
            "cues": [cue.model_dump(by_alias=True) for cue in packet.cues if packet.subtitles.burn_in
                     and cue.start_sample < end * SAMPLES_PER_FRAME and cue.end_sample > first * SAMPLES_PER_FRAME],
        })).hexdigest(),
        code_hash=sha256(canonical_json(snapshot.toolchain.model_dump(by_alias=True))).hexdigest(),
        resource_hash=sha256(canonical_json(resources)).hexdigest(),
        range=group.range, width=packet.width, height=packet.height, output_refs=[],
    )


def verify_group(record: CacheRecord, root: Path, *, directory: Path | None = None) -> bool:
    count = record.range.end_frame - record.range.start_frame
    if not record.output_refs or len(record.output_refs) != count:
        return False
    directory = directory if directory is not None else Path(record.output_refs[0].path).parent
    if (directory.parent != Path("stages/frame-cache") or not directory.name.isascii()
            or not directory.name.isdecimal()):
        return False
    try:
        group_dir = resource_path(root, directory)
        if sorted(path.name for path in group_dir.iterdir()) != [frame_name(index) for index in range(count)]:
            return False
        for index, ref in enumerate(record.output_refs):
            expected = directory / frame_name(index)
            if ref.path != expected.as_posix():
                return False
            path = resource_path(root, expected)
            if not path.is_file():
                return False
            raw = path.read_bytes()
            if (len(raw) < 33 or not raw.startswith(_PNG_HEADER)
                    or int.from_bytes(raw[16:20], "big") != record.width
                    or int.from_bytes(raw[20:24], "big") != record.height
                    or asset_ref(ref.path, raw) != ref):
                return False
    except (OSError, VkfError):
        return False
    return True


def plan_rebuild(
    previous: BuildManifest | None, current: Snapshot, timeline: CompiledTimeline, *, packet: ScenePacket | None = None,
) -> RebuildPlan:
    groups = shot_groups(current, timeline)
    if previous is None:
        return RebuildPlan(reused_group_ids=[], rebuilt_group_ids=[group.id for group in groups], reasons=[
            Diagnostic(code="NO_PREVIOUS_BUILD", path="/groups", message="No previous v2 frame cache", ids=[]),
        ])
    if packet is None:
        settings = current.film.settings
        theme = load_theme(settings.theme_id, settings.background, assets=current.runtime_dir / "assets")
        packet = build_scene_packet(current.film, timeline, theme, current.resources, current.build_id, current.revision_id)
    old_root = current.build_dir
    old_snapshot, old_packet = current, packet
    if previous.build_id != current.build_id:
        try:
            old_root = resource_path(current.build_dir.parent, Path(previous.build_id))
            old_snapshot = load_snapshot(old_root, previous)
            if previous.compiled is None or "scene" not in previous.compiled:
                raise ValueError("Previous scene packet is missing")
            raw = read_frozen_ref(old_root, "scene.json", previous.compiled["scene"])
            old_packet = ScenePacket.model_validate_json(raw, by_alias=True, by_name=False)
            if (old_packet.build_id, old_packet.revision_id) != (previous.build_id, previous.revision_id):
                raise ValueError("Previous scene packet belongs to a different build")
        except (OSError, ValueError, VkfError):
            return RebuildPlan(reused_group_ids=[], rebuilt_group_ids=[group.id for group in groups], reasons=[
                Diagnostic(code="CACHE_INPUT_INVALID", path="/groups", ids=[],
                           message="The previous frozen snapshot or compiled scene could not be verified"),
            ])
    prefix = 0
    reasons: list[Diagnostic] = []
    for index, group in enumerate(groups):
        old = previous.groups[index] if index < len(previous.groups) else None
        record = old.cache if old is not None else None
        expected = group_record(current, packet, group)
        historical = group_record(old_snapshot, old_packet, old) if old is not None else None
        if old is None or old.id != group.id or old.range != group.range:
            code = "GROUP_RANGE_CHANGED"
        elif record is None:
            code = "CACHE_INCOMPLETE"
        elif historical != record.model_copy(update={"output_refs": []}):
            code = "CACHE_INVALID"
        elif record.code_hash != expected.code_hash:
            code = "TOOLCHAIN_CHANGED"
        elif record.resource_hash != expected.resource_hash:
            code = "GROUP_RESOURCES_CHANGED"
        elif record.input_hash != expected.input_hash:
            code = "GROUP_INPUT_CHANGED"
        elif (record.range != expected.range or record.width != expected.width or record.height != expected.height
              or not verify_group(record, old_root, directory=group_directory(index))):
            code = "CACHE_INVALID"
        else:
            prefix += 1
            continue
        reasons.append(Diagnostic(code=code, path="/groups", ids=[group.id],
                                  message="Rebuild starts at the earliest affected or unverified shot group"))
        break
    return RebuildPlan(reused_group_ids=[group.id for group in groups[:prefix]],
                       rebuilt_group_ids=[group.id for group in groups[prefix:]], reasons=reasons)
