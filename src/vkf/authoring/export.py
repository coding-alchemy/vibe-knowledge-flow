import json
from hashlib import sha256
from pathlib import Path

from ..common.errors import error
from ..common.files import atomic_write
from ..model.film import SpeechSegment
from .models import ExplanationDraft, StoryboardDraft
from .validate import checked_authoring, context_records


def _audience(root: Path, draft: ExplanationDraft | StoryboardDraft, digest: str) -> str:
    lines = ["# 观众材料", "", f"stage: {draft.stage}", f"sha256: {digest}", ""]
    if isinstance(draft, ExplanationDraft):
        for paragraph in draft.paragraphs:
            lines.extend((paragraph.text, ""))
    else:
        segments = [*context_records(root, draft).segments, *draft.segments]
        phrases = {phrase.id: phrase for segment in segments if isinstance(segment, SpeechSegment)
                   for phrase in segment.phrases}
        for index, shot in enumerate(draft.shots, 1):
            lines.extend((f"## 镜头 {index}", ""))
            for screen in shot.screen_content:
                if screen.text is not None:
                    lines.append(f"- 屏幕文字 · {screen.text}")
                lines.append(f"- 可见内容 · {screen.description}")
            for change in shot.changes:
                lines.append(f"- 可见变化 · {change.before} → {change.after}")
            for id in shot.phrase_refs:
                phrase = phrases[id]
                lines.extend((f"- 口播 · {phrase.speech_text}", f"- 字幕 · {phrase.display_text}"))
            lines.append("")
    return "\n".join(lines)


def export_authoring(result_path: Path, output_dir: Path, audience_only: bool = False) -> list[Path]:
    raw, draft = checked_authoring(result_path)
    digest = sha256(raw).hexdigest()
    if audience_only:
        if not isinstance(draft, (ExplanationDraft, StoryboardDraft)):
            raise error("AUTHORING_AUDIENCE_UNAVAILABLE", result_path, "This stage does not have an audience view")
        filename = "audience.md"
        text = _audience(result_path.parent, draft, digest)
    else:
        filename = "working.md"
        structured = json.dumps(draft.model_dump(by_alias=True, mode="json"), ensure_ascii=False, indent=2)
        text = f"# 创作工作稿\n\nstage: {draft.stage}\nsha256: {digest}\n\n```json\n{structured}\n```\n"

    target = output_dir / filename
    protected = {result_path.resolve(), *((result_path.parent / ref.path).resolve() for ref in [*draft.files, *draft.inputs])}
    if target.is_symlink() or target.resolve() in protected:
        raise error("AUTHORING_OUTPUT_CONFLICT", target, "Output would overwrite a draft or dependency")
    output_dir.mkdir(parents=True, exist_ok=True)
    atomic_write(target, text.encode("utf-8", errors="backslashreplace"))
    return [target]
