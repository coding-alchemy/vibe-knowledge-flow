from hashlib import sha256
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory

from ..build.runtime import RUNTIME_ROOT
from ..model.capabilities import require_supported_audio
from ..model.common import FrameRange, VkfError
from . import project_error, resource_path
from .edit import atomic_write, read_draft
from .locking import project_lock
from .resources import collect_resources, expand_film, verify_live_resources


def compile_project(project: Path) -> dict[str, str | int]:
    from ..timeline.compile import compile_timeline
    from ..timeline.subtitles import write_srt

    runtime = RUNTIME_ROOT
    project = project.resolve(strict=True)
    resource_path(project, Path("film.json"))
    draft = read_draft(project)
    require_supported_audio(draft.film)
    graph = collect_resources(project, draft.film, runtime)
    with TemporaryDirectory(prefix="vkf-timeline-") as output:
        film = expand_film(draft.film, graph, runtime, Path(output))
    timeline = compile_timeline(film, graph.theme)
    raw = (timeline.model_dump_json(by_alias=True, indent=2) + "\n").encode()

    with project_lock(project, "write"):
        resource_path(project, Path("film.json"))
        if read_draft(project).sha256 != draft.sha256:
            raise project_error("DRAFT_CONFLICT", "film.json", "Draft changed while compiling the timeline")
        try:
            verify_live_resources(project, draft.film, graph)
        except ValueError as exc:
            raise project_error("INPUT_CHANGED", project, str(exc)) from exc
        paths = [resource_path(project, Path(name)) for name in ("timeline.json", "subtitles.srt")]
        inputs = {str(resource.source).casefold() for resource in graph.files.values()}
        for path in paths:
            if str(path).casefold() in inputs:
                raise project_error("RESOURCE_PATH", path, "Timeline output would overwrite an input resource")
            try:
                mode = path.lstat().st_mode
            except FileNotFoundError:
                continue
            if not S_ISREG(mode):
                raise project_error("RESOURCE_PATH", path, "Timeline output must be a regular file")
        try:
            theme_path = resource_path(runtime, Path(graph.theme_ref.path))
            current_theme = sha256(theme_path.read_bytes()).hexdigest()
        except (OSError, VkfError) as exc:
            raise project_error("INPUT_CHANGED", graph.theme_ref.path, "Theme unavailable after timeline compilation") from exc
        if current_theme != graph.theme_ref.sha256:
            raise project_error("INPUT_CHANGED", graph.theme_ref.path, "Theme changed while compiling the timeline")
        timeline_path, subtitle_path = paths
        subtitles = write_srt(timeline.cues, FrameRange(start_frame=0, end_frame=timeline.total_frames)) \
            if timeline.total_frames else b""
        atomic_write(subtitle_path, subtitles)
        atomic_write(timeline_path, raw)
    return {"timelinePath": str(timeline_path), "subtitlePath": str(subtitle_path),
            "totalFrames": timeline.total_frames}
