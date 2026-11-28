import re
from pathlib import Path

from ..model.common import ContractModel
from ..model.film import Film, PhraseTimeRef, SilenceSegment, SourceRef, TimeRef, Unit
from . import publish_directory
from .edit import read_draft
from .locking import project_lock

_CLAIM_LABELS = {
    "source-fact": "来源事实",
    "author-interpretation": "作者解读",
    "advice": "建议",
    "new-example": "情境示例",
}
_EDGES = {"start": "开始", "end": "结束", "audioEnd": "音频结束"}


class StoryboardPaths(ContractModel):
    outline_path: str
    storyboard_path: str
    draft_hash: str


def _inline(text: str) -> str:
    text = re.sub(r"\s*[\r\n]+\s*", " ", text)
    text = re.sub(r"([\\`*_{}\[\]()#+!|~<>&:@])", r"\\\1", text)
    return re.sub(r"\bwww\.", lambda match: match[0][:-1] + r"\.", text, flags=re.IGNORECASE)


def _time(ref: TimeRef) -> str:
    identifier = ref.phrase_id if isinstance(ref, PhraseTimeRef) else ref.segment_id
    offset = f" {ref.offset_frames:+} 帧" if ref.offset_frames else ""
    return f"{_inline(identifier)} {_EDGES[ref.edge]}{offset}"


def _documents(film: Film) -> tuple[str, str]:
    sources = {source.id: source for source in film.sources}
    units = {unit.id: unit for unit in film.units}
    entities = {entity.id: entity for entity in film.entities}

    def citation(ref: SourceRef) -> str:
        parts = [_inline(ref.source_id), _inline(sources[ref.source_id].snapshot_path)]
        if ref.heading:
            parts.append(" › ".join(map(_inline, ref.heading)))
        parts.extend([f"UTF-16 [{ref.start_offset}, {ref.end_offset})", f"SHA-256 {ref.sha256}"])
        return " · ".join(parts)

    def describe(unit: Unit) -> list[str]:
        lines = [f"- {_CLAIM_LABELS[unit.claim_type]} · {_inline(unit.claim)}"]
        if unit.example:
            lines.append(f"- 例子 · {_inline(unit.example)}")
        lines.extend(f"- 条件 · {_inline(condition)}" for condition in unit.conditions)
        lines.extend(f"- 来源 · {citation(ref)}" for ref in unit.source_refs)
        return lines

    outline = [f"# {_inline(film.project_id)} 提纲"]
    for used in (True, False):
        outline.extend(["", "## 本期使用" if used else "## 未使用"])
        for unit in film.units:
            if unit.used != used:
                continue
            outline.extend(["", f"### {_inline(unit.question)}（{_inline(unit.id)}）", "", *describe(unit)])
            if unit.prerequisites:
                outline.append("- 前置知识 · " + "、".join(map(_inline, unit.prerequisites)))
            if unit.visual_evidence:
                outline.append("- 视觉证据 · " + "、".join(map(_inline, unit.visual_evidence)))

    storyboard = [f"# {_inline(film.project_id)} 分镜", "", "## 镜头"]
    for index, shot in enumerate(film.shots, 1):
        storyboard.extend([
            "", f"### {index}. {_inline(shot.purpose)}（{_inline(shot.id)}）", "",
            f"- 区间 · {_time(shot.start)} → {_time(shot.end)}",
            f"- 进入 · {_inline(shot.enter_intent)}", f"- 退出 · {_inline(shot.exit_intent)}",
            f"- 进入转场 · {shot.transition_frames} 帧",
        ])
        for hold in shot.observation:
            storyboard.append(f"- 观察 · {_inline(hold.after_action_id)} 完成后，在 {_time(hold.before)} 前留 {hold.frames} 帧")
        for unit_id in shot.unit_refs:
            unit = units[unit_id]
            storyboard.extend(["", f"#### {_inline(unit.question)}（{_inline(unit_id)}）", "", *describe(unit)])
        storyboard.extend(["", "#### 画面对象", ""])
        for entity_id in shot.entity_ids:
            entity = entities[entity_id]
            text = entity.data.get("text")
            label = f" · {_inline(text)}" if isinstance(text, str) else ""
            storyboard.append(f"- {_inline(entity_id)} · {_inline(entity.semantic_role)}{label}")
            storyboard.extend(f"  - 来源 · {citation(ref)}" for ref in entity.source_refs)

    storyboard.extend(["", "## 段落顺序"])
    for segment in film.segments:
        unit_ids = "、".join(map(_inline, segment.unit_refs))
        storyboard.extend(["", f"### {_inline(segment.id)}", "", f"- 知识单元 · {unit_ids or '无'}"])
        if isinstance(segment, SilenceSegment):
            storyboard.append(f"- 静音 · {segment.duration_frames} 帧")
        else:
            storyboard.append(f"- 段尾停顿 · {segment.trailing_hold_frames} 帧")
            for phrase in segment.phrases:
                critical = "（关键）" if phrase.critical else ""
                storyboard.append(f"- {_inline(phrase.id)}{critical} · {_inline(phrase.display_text)}")
                if phrase.speech_text != phrase.display_text:
                    storyboard.append(f"  - 口播 · {_inline(phrase.speech_text)}")
    return "\n".join(outline) + "\n", "\n".join(storyboard) + "\n"


def publish_storyboard(project: Path) -> StoryboardPaths:
    with project_lock(project, "write"):
        draft = read_draft(project)
        destination = Path("builds") / "storyboard" / draft.sha256
        outline, storyboard = _documents(draft.film)
        documents = {Path("outline.md"): outline.encode(), Path("storyboard.md"): storyboard.encode()}
        publish_directory(project, destination, documents, "STORYBOARD_IO")

        directory = project / destination
        return StoryboardPaths(outline_path=str(directory / "outline.md"),
                               storyboard_path=str(directory / "storyboard.md"), draft_hash=draft.sha256)
