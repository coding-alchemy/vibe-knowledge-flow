from dataclasses import dataclass
from pathlib import Path

from ..build.models import RuntimeManifest, Snapshot, asset_ref, canonical_json, model_bytes
from ..build.resume import frozen_build_runtime
from ..build.runtime import verify_runtime_files
from ..model.capabilities import audio_kind
from ..model.common import AssetRef
from ..model.film import Film, parse_film
from ..project import project_error
from ..project.snapshot import read_frozen_ref
from ..themes import load_theme

_ENTRY = "scripts/frozen_entry.py"
_LAUNCH = "runtime/launch.py"

type PortableFile = bytes | tuple[Path, AssetRef]


@dataclass(frozen=True)
class PortableProject:
    runtime_dir: Path
    project_dir: Path
    launch_path: Path
    artifacts: list[AssetRef]


def _portable_film(film: Film) -> Film:
    data = film.model_dump(by_alias=True, mode="json")
    for source in data["sources"]:
        source["originalPath"] = "portable-assets/" + source["originalPath"]
        source["snapshotPath"] = "portable-assets/" + source["snapshotPath"]
        source["imagePaths"] = ["portable-assets/" + path for path in source["imagePaths"]]
    for entity in data["entities"]:
        for field in ("assetPath", "drawingPath"):
            if field in entity:
                entity[field] = "portable-assets/" + Path(entity[field]).as_posix()
    for segment in data["segments"]:
        if "recording" in segment:
            recording = segment["recording"]
            recording["audio"]["path"] = "portable-assets/" + recording["audio"]["path"]
            provenance = recording["anchors"]["provenance"]
            provenance["path"] = "portable-assets/" + provenance["path"]
    for track in data["tracks"]:
        if track["kind"] == "bgm":
            for field in ("asset", "licenseRef"):
                track[field]["path"] = "portable-assets/" + track[field]["path"]
    return parse_film(canonical_json(data))


def _readme(build: Snapshot) -> bytes:
    tools = build.toolchain
    text = f"""# 便携重渲工程

原构建 ID 为 `{build.build_id}`。先将整个交付包复制到一个可写的工作目录。
`project/film.json` 是可编辑的成片定义。`expanded-film.json` 记录原构建的绘图展开结果，
资源路径相对于 `project/`。两份 Film 均引用重映射后的素材。

准备 Python {tools.python_version}、Node {tools.node_version} 和 package.json 指定的 npm。
使用与原构建匹配的 {tools.os}/{tools.arch} 工具链、Chromium {tools.chromium_version}、
`{tools.ffmpeg_version}` 与 `{tools.ffprobe_version}`。
需要时以 FFMPEG_PATH 和 FFPROBE_PATH 指定可执行文件。

在工作副本中先按锁文件准备依赖和浏览器。

```sh
cd runtime
uv sync --locked --no-dev --no-install-project
npm ci
npm exec -- playwright install chromium
```

用已准备好的解释器重渲全局半开帧区间。例如，渲染 [0, 1)：

```sh
.venv/bin/python -I launch.py --project ../project --range 0:1
```

省略 --range 渲染整片。重渲使用工作副本内的代码和资源，生成独立的构建 ID 和审阅记录空间。
"""
    if audio_kind(build.film) == "mixed":
        text += "\n最终立体声音轨见 `mix.wav`。成片用曲、平台署名和工程附带素材见 `music-credits.md`。\n"
    return text.encode()


def portable_files(build: Snapshot, runtime: RuntimeManifest) -> dict[str, PortableFile]:
    if not any(ref.path == "src/vkf/delivery/portable.py" for ref in runtime.files):
        raise project_error("EXPORT_RUNTIME_UNSUPPORTED", build.build_dir,
                            "This frozen runtime predates portable delivery. Render and review a new build to export.")
    # Relocate the entire authored graph together, including original and snapshot
    # Markdown bundles. Relative imports and image links keep their original topology.
    files: dict[str, PortableFile] = {
        f"project/portable-assets/{ref.path}": (build.input_dir, ref) for ref in build.resources
    }
    # Theme resources use implicit paths. Keep those aliases as well as the
    # remapped copies in case the authored graph also references these files.
    theme = load_theme(build.film.settings.theme_id, assets=build.runtime_dir / "assets")
    for ref in build.resources:
        if ref.path in theme.resource_paths:
            files[f"project/{ref.path}"] = (build.input_dir, ref)

    files.update({f"runtime/{ref.path}": (build.runtime_dir, ref) for ref in runtime.files})
    files[_LAUNCH] = files[f"runtime/{_ENTRY}"]
    files["runtime.json"] = model_bytes(runtime)
    files["README.md"] = _readme(build)
    files["expanded-film.json"] = model_bytes(_portable_film(build.film))
    authored = build.film.model_copy(update={"entities": build.authored_entities})
    files["project/film.json"] = model_bytes(_portable_film(authored))
    return files


def portable_refs(files: dict[str, PortableFile]) -> list[AssetRef]:
    return [asset_ref(path, file) if isinstance(file, bytes) else AssetRef(path=path, sha256=file[1].sha256)
            for path, file in files.items()]


def make_portable(build: Snapshot, destination: Path) -> PortableProject:
    runtime_dir, runtime = frozen_build_runtime(build.build_dir)
    verify_runtime_files(runtime_dir, runtime)
    files = portable_files(build, runtime)
    destination.mkdir(exist_ok=False)
    for relative, file in files.items():
        output = destination / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("xb") as stream:
            stream.write(file if isinstance(file, bytes) else read_frozen_ref(file[0], file[1].path, file[1]))
    return PortableProject(destination / "runtime", destination / "project", destination / _LAUNCH,
                           portable_refs(files))
