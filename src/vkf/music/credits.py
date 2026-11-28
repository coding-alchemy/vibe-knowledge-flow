from __future__ import annotations


from pathlib import Path

from .assets import inspect_music
from .models import MusicAsset, MusicPlacement, MusicProvenance, MusicRequest


def _tracks(request: MusicRequest) -> list[MusicPlacement]:
    return sorted(request.placements, key=lambda item: item.start_sample)


def _used(placement: MusicPlacement, request: MusicRequest) -> bool:
    span = request.output_range
    return placement.start_sample < span.end_sample and span.start_sample < placement.end_sample


def _sources(request: MusicRequest, asset_root: Path) -> dict[MusicAssetKey, MusicProvenance]:
    sources: dict[MusicAssetKey, MusicProvenance] = {}
    for placement in _tracks(request):
        asset = placement.music
        key = _asset_key(asset)
        if key not in sources:
            sources[key] = inspect_music(asset, asset_root).provenance
    return sources


type MusicAssetKey = tuple[str, str, str, str, int]


def _asset_key(asset: MusicAsset) -> MusicAssetKey:
    return (asset.provenance.path, asset.provenance.sha256, asset.audio.path, asset.audio.sha256,
            asset.audio.total_samples)


def _credit_text(request: MusicRequest, sources: dict[MusicAssetKey, MusicProvenance]) -> tuple[str, list[MusicAsset]]:
    film = ["# 音乐署名", "", "## 成片用曲", ""]
    project = ["## 工程素材", ""]
    used: dict[str, MusicAsset] = {}
    library: set[str] = set()
    edits: dict[str, list[str]] = {}
    for placement in _tracks(request):
        asset = placement.music
        digest = asset.provenance.sha256
        source = sources[_asset_key(asset)]
        if digest not in library:
            library.add(digest)
            project += [
                f"- 《{source.title}》 · {source.creator} · {source.license_id}",
                f"  - 来源 {source.source_url}",
                f"  - 许可 {source.license_url}",
                f"  - 使用核查 {source.usage_notes}",
            ]
        if _used(placement, request):
            used.setdefault(digest, asset)
            changes = ["选段", "混音"]
            if placement.loop:
                changes.append("循环")
            if placement.fade_in_samples or placement.fade_out_samples:
                changes.append("淡入淡出")
            if placement.ducking_db:
                changes.append("旁白降音量")
            descriptions = edits.setdefault(digest, [])
            for change in changes:
                if change not in descriptions:
                    descriptions.append(change)
    for digest, asset in used.items():
        source = sources[_asset_key(asset)]
        film += [
            f"- 《{source.title}》 · {source.creator} · {source.license_id}",
            f"  - 来源 {source.source_url}",
            f"  - 许可 {source.license_url}",
            f"  - 处理 {'、'.join(edits[digest])}",
            f"  - 平台简介署名 {source.attribution}",
        ]
    if not used:
        film.append("本范围无用曲。")
    if not library:
        project.append("本工程无音乐素材。")
    return "\n".join([*film, "", *project, ""]), list(used.values())


def music_credits(request: MusicRequest, asset_root: Path) -> str:
    return _credit_text(request, _sources(request, asset_root))[0]
