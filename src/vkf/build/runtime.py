import platform
import shutil
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from importlib import metadata
from pathlib import Path

from ..common.media_tools import MediaTools as MediaTools, _probe
from ..model.common import AssetRef, VkfError
from ..project import project_error
from .models import RuntimeEnvironment, RuntimeManifest, asset_ref, canonical_json

RUNTIME_ROOT = Path(__file__).resolve().parents[3]

_REQUIRED = (
    ".node-version", ".python-version", "package.json", "package-lock.json", "pyproject.toml",
    "uv.lock", "tsconfig.json", "scripts/frozen_entry.py", "src/vkf/__init__.py",
    "src/vkf/cli.py", "renderer/worker/main.ts", "renderer/worker/drawing.ts",
    "contracts/types.ts", "contracts/film.schema.json", "contracts/audio.schema.json",
    "contracts/worker.schema.json", "contracts/worker-result.schema.json",
    "contracts/scene-packet.schema.json", "src/vkf/build/sampling.py",
    "src/vkf/build/run.py", "src/vkf/build/media.py", "src/vkf/build/cache.py", "src/vkf/build/resume.py",
    "renderer/scene/state.ts", "renderer/scene/svg.ts", "renderer/scene/layout.ts", "renderer/scene/drawings.ts",
    "renderer/worker/page.ts", "renderer/worker/frames.ts", "renderer/worker/layout.ts",
    "assets/themes/warm-paper.json", "assets/themes/clear-diagram.json",
    "assets/fonts/NotoSansSC.ttf", "assets/fonts/NotoSerifSC.ttf",
    "assets/fonts/OFL-notosanssc.txt", "assets/fonts/OFL-notoserifsc.txt", "assets/fonts/sources.json",
)
_TREES = {
    "src/vkf": {".py"},
    "renderer/preview": {".ts", ".html", ".css"},
    "renderer/scene": {".ts", ".js"},
    "renderer/worker": {".ts", ".js", ".json", ".html", ".css"},
    "contracts": {".ts", ".json"},
    "assets/themes": {".json"},
    "assets/fonts": {".ttf", ".txt", ".json"},
}


# Required Python distributions used by the frozen backend.
_PYTHON_PACKAGES = (
    "annotated-types", "markdown-it-py", "mdurl", "pydantic", "pydantic-core",
    "typing-extensions", "typing-inspection",
)

def _runtime_paths(root: Path, *, development: bool, portable: bool) -> list[str]:
    paths = set(_REQUIRED)

    def collect(directory: Path, extensions: set[str]) -> None:
        for path in directory.iterdir():
            if path.name == "__pycache__" or path.suffix == ".pyc":
                if development:
                    continue
                raise project_error("RUNTIME_CORRUPT", path, "Frozen runtime cannot contain unverified bytecode")
            if path.name.startswith(".") or path.name == "node_modules":
                continue
            if path.name.endswith((".test.ts", ".test.js")):
                continue
            if path.is_symlink():
                raise project_error("RUNTIME_CORRUPT", path, "Runtime code cannot contain symbolic links")
            if path.is_dir():
                collect(path, extensions)
            elif path.suffix in extensions:
                paths.add(path.relative_to(root).as_posix())

    for directory, extensions in _TREES.items():
        candidate = _runtime_path(root, directory)
        if candidate.is_dir():
            collect(candidate, extensions)
    if not development:
        tree = {Path(path) for path in paths}
        if portable:
            launcher = _runtime_path(root, "launch.py")
            entry = _runtime_path(root, "scripts/frozen_entry.py")
            if not launcher.is_file() or launcher.read_bytes() != entry.read_bytes():
                raise project_error("RUNTIME_CORRUPT", launcher, "Portable launcher differs from the frozen entry")
            tree.add(Path("launch.py"))
        _check_frozen_tree(root, tree)
    return sorted(paths)


def _check_frozen_tree(root: Path, files: set[Path]) -> None:
    directories = {parent for path in files for parent in path.parents}

    def check(directory: Path) -> None:
        for path in directory.iterdir():
            relative = path.relative_to(root)
            if directory == root and path.name in {"node_modules", ".venv"}:
                continue  # Prepared separately and checked against the locks.
            if not path.is_symlink():
                if relative in directories and path.is_dir():
                    check(path)
                    continue
                if relative in files and path.is_file():
                    continue
            raise project_error("RUNTIME_CORRUPT", path, "Unexpected file, directory, or link in frozen runtime")

    check(root)


def _runtime_path(root: Path, relative: str) -> Path:
    path = root
    for part in Path(relative).parts:
        path /= part
        if path.is_symlink():
            raise project_error("RUNTIME_CORRUPT", path, "Runtime path cannot contain symbolic links")
    return path


def _runtime_files(root: Path, *, development: bool = False, portable: bool = False) -> dict[str, bytes]:
    if root.is_symlink() or not root.is_dir():
        raise project_error("RUNTIME_CORRUPT", root, "Expected a runtime directory")
    try:
        files = {}
        for relative in _runtime_paths(root, development=development, portable=portable):
            path = _runtime_path(root, relative)
            if not path.is_file():
                raise project_error("RUNTIME_CORRUPT", path, "Required runtime file is missing")
            files[relative] = path.read_bytes()
        return files
    except OSError as exc:
        raise project_error("RUNTIME_CORRUPT", root, str(exc)) from exc


@contextmanager
def prepared_node_modules(root: Path, local_runtime: Path) -> Iterator[None]:
    """Prefer an independently prepared runtime, or borrow existing local packages."""
    dependencies = root / "node_modules"
    local = local_runtime / "node_modules"
    if dependencies.is_symlink() or dependencies.exists() or not local.is_dir():
        yield
        return
    dependencies.symlink_to(local.resolve(strict=True), target_is_directory=True)
    try:
        yield
    finally:
        dependencies.unlink()


def _verify_python_dependencies(root: Path, files: dict[str, bytes]) -> None:
    try:
        python_lock = tomllib.loads(files["uv.lock"].decode())["package"]
        python_versions = {item["name"]: item["version"] for item in python_lock}
    except (ValueError, KeyError, TypeError) as exc:
        raise project_error("RUNTIME_ENVIRONMENT", root, "Cannot read dependency versions from uv.lock") from exc

    def compare(name: str, actual: str | None, expected: str) -> None:
        if actual != expected:
            raise project_error("RUNTIME_ENVIRONMENT", root, f"{name} requires {expected}; installed {actual or 'missing'}")

    for name in _PYTHON_PACKAGES:
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            installed = None
        if name not in python_versions:
            raise project_error("RUNTIME_ENVIRONMENT", root, f"{name} is missing from uv.lock")
        compare(name, installed, python_versions[name])


def _environment(
    root: Path, files: dict[str, bytes], media_versions: tuple[str, str] | None = None,
) -> RuntimeEnvironment:
    ffmpeg_version, ffprobe_version = media_versions or MediaTools.resolve().versions()
    if not (root / "node_modules").is_dir():
        raise project_error("RUNTIME_ENVIRONMENT", root, "Prepare the locked Node dependencies in the runtime")
    python = platform.python_version()
    node = _probe(root, ["node", "--version"]).removeprefix("v")
    if python != files[".python-version"].decode().strip() or node != files[".node-version"].decode().strip():
        raise project_error("RUNTIME_ENVIRONMENT", root, f"Python {python} or Node {node} differs from its pinned version")
    _verify_python_dependencies(root, files)
    chromium = _probe(root, ["node", "--input-type=module", "-e", """
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, relative, resolve, sep } from 'node:path';

const readJson = path => JSON.parse(readFileSync(path, 'utf8'));
const { packages } = readJson('package-lock.json');
const lookupRoot = resolve('node_modules');
const modules = realpathSync(lookupRoot);
const checked = new Set();

function verifyPackage(name, importer, optional = false) {
    const fromImporter = createRequire(importer);
    let entry;
    try {
        entry = realpathSync(fromImporter.resolve(optional ? name + '/package.json' : name));
    } catch (error) {
        if (optional && error.code === 'MODULE_NOT_FOUND') return;
        throw new Error(`Cannot resolve required package ${name} from ${importer}`, { cause: error });
    }
    let directory = dirname(entry);
    while (directory.startsWith(modules + sep)) {
        const metadata = join(directory, 'package.json');
        const installed = existsSync(metadata) ? readJson(metadata) : null;
        if (installed?.name === name) {
            const candidate = (fromImporter.resolve.paths(name) ?? [])
                .map(search => join(search, name)).find(existsSync);
            // Only the prepared node_modules root may be an alias. A package
            // must match the lock key at this importer's lookup location.
            const expectedDirectory = candidate?.startsWith(lookupRoot + sep)
                ? join(modules, relative(lookupRoot, candidate)) : candidate;
            if (directory !== expectedDirectory) {
                throw new Error(`Package lookup ${candidate ?? name} aliases ${directory}`);
            }
            const path = 'node_modules/' + relative(modules, directory).split(sep).join('/');
            const locked = Object.hasOwn(packages, path) ? packages[path] : undefined;
            if (!locked || installed.version !== locked.version) {
                throw new Error(`${path} requires ${locked?.version ?? 'a lock entry'}; installed ${installed.version}`);
            }
            if (checked.has(path)) return;
            checked.add(path);
            for (const dependency of Object.keys(locked.dependencies ?? {})) {
                verifyPackage(dependency, entry);
            }
            for (const dependency of Object.keys(locked.optionalDependencies ?? {})) {
                verifyPackage(dependency, entry, true);
            }
            return;
        }
        directory = dirname(directory);
    }
    throw new Error(`${name} resolved outside the prepared package layout: ${entry}`);
}

for (const name of ['@playwright/test', 'ajv', 'tsx', 'typescript']) {
    verifyPackage(name, resolve('package.json'));
}

const { chromium } = await import('@playwright/test');
const browser = await chromium.launch({headless: true, timeout: 10000});
try { console.log(browser.version()); } finally { await browser.close(); }
"""])
    return RuntimeEnvironment(python_version=python, node_version=node, chromium_version=chromium,
                              ffmpeg_version=ffmpeg_version, ffprobe_version=ffprobe_version,
                              os=platform.system(), arch=platform.machine())


def _refs(files: dict[str, bytes]) -> list[AssetRef]:
    return [asset_ref(path, raw) for path, raw in files.items()]


def _identity(refs: list[AssetRef]) -> str:
    return sha256(canonical_json([ref.model_dump(by_alias=True) for ref in refs])).hexdigest()


def capture_runtime(
    root: Path, destination: Path, *, media_versions: tuple[str, str] | None = None,
) -> RuntimeManifest:
    files = _runtime_files(root, development=True)
    environment = _environment(root, files, media_versions)
    destination.mkdir(parents=True, exist_ok=False)
    try:
        for relative, raw in files.items():
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        if _runtime_files(destination) != files or _runtime_files(root, development=True) != files:
            raise project_error("INPUT_CHANGED", root, "Runtime bytes changed during capture")
    except BaseException:
        shutil.rmtree(destination)
        raise
    refs = _refs(files)
    return RuntimeManifest(**environment.model_dump(), protocol_version=1, files=refs,
                           python_lock_sha256=sha256(files["uv.lock"]).hexdigest(),
                           node_lock_sha256=sha256(files["package-lock.json"]).hexdigest(),
                           runtime_sha256=_identity(refs))


def verify_runtime_files(
    root: Path, expected: RuntimeManifest, *, development: bool = False, portable: bool = False,
) -> None:
    files = _runtime_files(root, development=development, portable=portable)
    refs = _refs(files)
    if (refs != expected.files or _identity(refs) != expected.runtime_sha256
            or sha256(files["uv.lock"]).hexdigest() != expected.python_lock_sha256
            or sha256(files["package-lock.json"]).hexdigest() != expected.node_lock_sha256):
        raise project_error("RUNTIME_CORRUPT", root, "Runtime files or lock hashes differ from the manifest")


def verify_runtime(root: Path, expected: RuntimeManifest, *, portable: bool = False) -> None:
    verify_runtime_files(root, expected, portable=portable)
    if portable and (root / "node_modules").is_symlink():
        raise project_error("RUNTIME_ENVIRONMENT", root, "Prepare the locked dependencies in the portable runtime")
    try:
        actual = _environment(root, {
            name: (root / name).read_bytes()
            for name in (".node-version", ".python-version", "uv.lock")
        })
    except (OSError, VkfError) as exc:
        detail = exc.diagnostics[0].message if isinstance(exc, VkfError) else str(exc)
        raise project_error("RUNTIME_ENVIRONMENT", root, f"Prepare the matching runtime environment: {detail}") from exc
    if actual.model_dump() != expected.model_dump(include=set(RuntimeEnvironment.model_fields)):
        raise project_error("RUNTIME_ENVIRONMENT", root, "Prepare the matching runtime environment or create a new build")
