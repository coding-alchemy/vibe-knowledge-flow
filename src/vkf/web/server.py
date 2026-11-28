import json
import re
import secrets
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import unquote, urlsplit

from ..build.completed import build_audio_ref, build_directory, completed_manifest, rendered_frame
from ..build.models import BuildManifest, BuildOptions, canonical_json, model_bytes
from ..build.resume import resume_build
from ..build.run import run_build
from ..build.runtime import RUNTIME_ROOT
from ..delivery.review import parse_review, save_review
from ..model.common import AssetRef, ContractModel, Sha256, VkfError
from ..model.film import Film
from ..project import project_error, resource_path
from ..project.edit import save_draft
from ..project.snapshot import load_snapshot, read_frozen_ref
from ..themes import THEMES
from .views import Success, build_view, current_input, draft_view, frozen_runtime_file, frozen_theme, preview_state

_BODY_LIMIT = 4 * 1024 * 1024
_BUILD_ROUTE = re.compile(r"/api/build/([a-z0-9_-]+)(?:/(audio|video|frame|resource|theme-font)(?:/(.+))?)?")
_THEME_FONT_ROUTE = re.compile(r"([a-z-]+)(?:/([0-9]{1,2}))?")
_CONTENT_RANGE = re.compile(r"bytes=([0-9]{0,20})-([0-9]{0,20})")
_STATIC = {
    "/": ("renderer/preview/index.html", "text/html; charset=utf-8"),
    "/preview/style.css": ("renderer/preview/style.css", "text/css; charset=utf-8"),
}
_MODULES = {
    "/preview/client.js": "renderer/preview/client.ts",
    "/preview/source-range.js": "renderer/preview/source-range.ts",
    "/scene/svg.js": "renderer/scene/svg.ts",
    "/scene/state.js": "renderer/scene/state.ts",
}
_RESOURCE_TYPES = {
    ".ttf": "font/ttf", ".otf": "font/otf", ".woff": "font/woff", ".woff2": "font/woff2",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".gif": "image/gif", ".avif": "image/avif", ".bmp": "image/bmp",
    ".ico": "image/x-icon", ".md": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8",
}


class DraftSave(ContractModel):
    expected_draft_hash: Sha256
    film: Film


class PreviewBuildRequest(BuildOptions):
    resume_build_id: str | None = None
    retry_unknown: bool = False


@dataclass(frozen=True)
class PreviewServer:
    url: str
    _server: ThreadingHTTPServer
    _thread: Thread

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    def wait(self) -> None:
        self._thread.join()


def _static_files() -> dict[str, tuple[str, bytes]]:
    # Transpile the fixed browser modules with the same compiler as the v1
    # preview. Neither the module list nor the source comes from a request.
    script = """
import ts from 'typescript';
import {readFileSync} from 'node:fs';
const paths = process.argv.slice(1);
const compilerOptions = {target: ts.ScriptTarget.ES2023, module: ts.ModuleKind.ESNext};
process.stdout.write(JSON.stringify(paths.map(path =>
    ts.transpileModule(readFileSync(path, 'utf8'), {compilerOptions}).outputText)));
"""
    try:
        output = subprocess.run(["node", "--input-type=module", "-e", script, *_MODULES.values()],
                                cwd=RUNTIME_ROOT, capture_output=True, check=True, timeout=20)
        sources: list[str] = json.loads(output.stdout)
        return ({url: (kind, (RUNTIME_ROOT / path).read_bytes()) for url, (path, kind) in _STATIC.items()}
                | {url: ("text/javascript; charset=utf-8", source.encode()) for url, source in zip(_MODULES, sources, strict=True)})
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise project_error("PREVIEW_START", "/preview", "Cannot prepare browser modules with the locked Node runtime") from exc


type FileVersion = tuple[int, int, int, int, int] | None


def _file_version(path: Path) -> FileVersion:
    try:
        stat = path.lstat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _frame_index_versions(directory: Path) -> tuple[FileVersion, FileVersion]:
    return _file_version(directory / "manifest.json"), _file_version(directory / "frames.json")


def start_preview(project: Path, port: int = 0) -> PreviewServer:
    root = project.resolve(strict=True)
    if not root.is_dir() or not 0 <= port <= 65535:
        raise project_error("PREVIEW_START", "/preview", "Expected a project directory and a valid TCP port")
    static = _static_files()
    token = secrets.token_hex(32)

    @lru_cache(maxsize=2)
    def frame_manifest(directory: Path, versions: tuple[FileVersion, FileVersion]) -> BuildManifest:
        manifest = completed_manifest(directory)
        if _frame_index_versions(directory) != versions:
            raise project_error("BUILD_ARTIFACT_INVALID", "/frames", "Build files changed during verification")
        return manifest

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            self.request.settimeout(15)
            super().setup()

        def log_message(self, format: str, *args: object) -> None:
            pass

        def _send(self, status: int, kind: str, body: bytes, headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, value: object, headers: dict[str, str] | None = None) -> None:
            body = model_bytes(value) if isinstance(value, ContractModel) else canonical_json(value)
            self._send(status, "application/json; charset=utf-8", body, headers)

        def _authorized(self, *, post: bool = False) -> bool:
            if self.headers.get_all("Host") != [host]:
                return False
            origins = self.headers.get_all("Origin")
            if not post:
                return origins in (None, [origin])
            tokens = self.headers.get_all("X-VKF-Token")
            return (origins == [origin] and bool(tokens and len(tokens) == 1 and tokens[0].isascii()
                                                and secrets.compare_digest(tokens[0], token))
                    and self.headers.get_content_type() == "application/json")

        def _dispatch(self, *, post: bool = False) -> None:
            build_headers: dict[str, str] = {}
            try:
                if not self._authorized(post=post):
                    self._json(403, {"result": {"ok": False}})
                    return
                url = urlsplit(self.path)
                if url.scheme or url.netloc:
                    raise ValueError("Expected a local request path")
                path = url.path
                if post:
                    self._post(path)
                elif path in static:
                    kind, content = static[path]
                    self._send(200, kind, content, {"Content-Security-Policy":
                               "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                               "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"})
                elif path == "/api/state":
                    self._json(200, preview_state(root, token))
                elif match := _BUILD_ROUTE.fullmatch(path):
                    build_id, kind, arg = match.groups()
                    directory = build_directory(root, build_id)
                    build = (frame_manifest(directory, _frame_index_versions(directory))
                             if kind == "frame" else completed_manifest(directory))
                    build_headers = {"X-VKF-Build": build_id, "X-VKF-Revision": build.revision_id}
                    if kind is None:
                        self._json(200, build_view(root, build_id), build_headers)
                    elif kind == "frame" and arg is not None and re.fullmatch(r"[0-9]{1,16}", arg):
                        self._send(200, "image/png", rendered_frame(directory, build, int(arg)), build_headers)
                    elif kind in {"audio", "video"} and arg is None:
                        if kind == "audio":
                            audio = build_audio_ref(directory, build)
                            name = audio.path
                            ref: AssetRef | None = AssetRef(path=name, sha256=audio.sha256)
                        else:
                            name = "video.mp4"
                            ref = next((item for item in build.outputs if item.path == name), None)
                        if ref is None:
                            raise ValueError("Media fingerprint is unavailable")
                        self._media("audio/wav" if kind == "audio" else "video/mp4",
                                    read_frozen_ref(directory, name, ref), build_headers)
                    elif kind == "theme-font" and arg is not None:
                        font_match = _THEME_FONT_ROUTE.fullmatch(arg)
                        if font_match and font_match[1] in THEMES:
                            theme = frozen_theme(directory, build, font_match[1])
                            index = int(font_match[2] or 0)
                            if index < len(theme.font_paths):
                                content = frozen_runtime_file(directory, build, theme.font_paths[index])
                                self._send(200, "font/ttf", content, build_headers)
                                return
                        self._json(404, {"result": {"ok": False}}, build_headers)
                    elif kind == "resource" and arg is not None:
                        relative = unquote(arg, errors="strict")
                        if any(part in {"", ".", ".."} for part in relative.split("/")):
                            raise ValueError("Expected a canonical frozen resource path")
                        snapshot = load_snapshot(directory, build)
                        ref = next((item for item in snapshot.resources if item.path == relative), None)
                        if ref is None:
                            raise ValueError("Resource is absent from the selected build")
                        content = read_frozen_ref(snapshot.input_dir, relative, ref)
                        self._send(200, _RESOURCE_TYPES.get(Path(relative).suffix.lower(), "application/octet-stream"),
                                   content, build_headers | {"Content-Security-Policy": "sandbox; default-src 'none'"})
                    else:
                        self._json(404, {"result": {"ok": False}}, build_headers)
                else:
                    self._json(404, {"result": {"ok": False}})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except (VkfError, OSError, ValueError) as exc:
                error = exc if isinstance(exc, VkfError) else project_error("PREVIEW_INVALID", "/preview", str(exc))
                issues = [item.model_dump(mode="json", by_alias=True) for item in error.diagnostics]
                status = 409 if any(item.code in {"DRAFT_CONFLICT", "BUILD_BUSY"} for item in error.diagnostics) else 400
                try:
                    self._json(status, {"result": {"ok": False, "errors": issues}}, build_headers)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def _post(self, path: str) -> None:
            lengths = self.headers.get_all("Content-Length")
            if (self.headers.get("Transfer-Encoding") or not lengths or len(lengths) != 1
                    or not re.fullmatch(r"[0-9]{1,20}", lengths[0])):
                raise ValueError("Expected one Content-Length and an unencoded request body")
            length = int(lengths[0])
            if length > _BODY_LIMIT:
                self._json(413, {"result": {"ok": False, "errors": [{"code": "PREVIEW_INVALID", "path": "/preview",
                            "message": "Request body exceeds 4 MiB", "ids": []}]}})
                return
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("Incomplete request body")
            if path == "/api/draft":
                data = DraftSave.model_validate_json(raw, by_alias=True, by_name=False)
                resource_path(root, Path("film.json"))
                saved = save_draft(root, data.expected_draft_hash, data.film)
                current = current_input(root, draft_view(root))
                revision = current.value.revision_id if isinstance(current, Success) and current.value.draft_hash == saved.sha256 else None
                self._json(200, {"buildId": None, "revisionId": revision, "result": {"ok": True, "value": saved.sha256}})
            elif path == "/api/reviews":
                review = save_review(root, parse_review(raw))
                self._json(200, build_view(root, review.build_id))
            elif path == "/api/build":
                request = PreviewBuildRequest.model_validate_json(raw, by_alias=True, by_name=False)
                if request.retry_unknown:
                    raise project_error("AUDIO_FEATURE_NOT_IMPLEMENTED", "/retryUnknown", "Audio retry is unavailable")
                if request.resume_build_id is not None:
                    if request.range is not None or request.draft:
                        raise ValueError("Resume uses the original frozen build options")
                    build = resume_build(root, request.resume_build_id)
                else:
                    build = run_build(root, BuildOptions(draft=request.draft, range=request.range))
                self._json(200, {"buildId": build.build_id, "revisionId": build.revision_id})
            else:
                self._json(404, {"result": {"ok": False}})

        def _media(self, kind: str, content: bytes, headers: dict[str, str]) -> None:
            headers = headers | {"Accept-Ranges": "bytes"}
            ranges = self.headers.get_all("Range")
            if ranges is None:
                self._send(200, kind, content, headers)
                return
            length = len(content)
            match = _CONTENT_RANGE.fullmatch(ranges[0]) if len(ranges) == 1 else None
            if match and (match[1] or match[2]):
                if match[1]:
                    start = int(match[1])
                    end = min(int(match[2]), length - 1) if match[2] else length - 1
                else:
                    start, end = max(0, length - int(match[2])), length - 1
                if start <= end:
                    self._send(206, kind, content[start:end + 1], headers | {"Content-Range": f"bytes {start}-{end}/{length}"})
                    return
            self._send(416, kind, b"", headers | {"Content-Range": f"bytes */{length}"})

        def do_GET(self) -> None:
            self._dispatch()

        def do_POST(self) -> None:
            self._dispatch(post=True)

    class LocalServer(ThreadingHTTPServer):
        # Let in-flight synchronous writes and builds finish on shutdown.
        daemon_threads = False

    server = LocalServer(("127.0.0.1", port), Handler)
    host = f"127.0.0.1:{server.server_port}"
    origin = "http://" + host
    thread = Thread(target=server.serve_forever, name="vkf-preview", daemon=True)
    thread.start()
    return PreviewServer(origin + "/", server, thread)
