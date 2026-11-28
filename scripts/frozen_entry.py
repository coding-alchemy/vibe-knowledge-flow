"""Entry for a verified frozen runtime. Invoke with the prepared Python and -I."""
import json
import sys
from hashlib import file_digest
from pathlib import Path


def _check_python_sources(root: Path) -> None:
    # A native extension can shadow runtime.py before its own verifier loads.
    # The caller verifies all hashes before startup. This bootstrap also checks
    # the import tree before putting it on sys.path.
    source = root / "src"
    package = source / "vkf"
    if source.is_symlink() or package.is_symlink() or not (package / "__init__.py").is_file():
        raise SystemExit(f"RUNTIME_CORRUPT: invalid frozen package: {package}")
    for path in package.rglob("*"):
        if (path.is_symlink() or path.name.startswith(".") or path.name in {"__pycache__", "node_modules"}
                or not (path.is_dir() or (path.is_file() and path.suffix == ".py"))):
            raise SystemExit(f"RUNTIME_CORRUPT: unexpected Python artifact: {path}")


def _verified_portable_manifest(root: Path) -> bytes:
    # launch.py is the caller's trusted entry. Check the bundled runtime
    # against its manifest before any bundled module can run during import.
    try:
        manifest = root.parent / "runtime.json"
        if manifest.is_symlink() or not manifest.is_file():
            raise ValueError("Expected a regular runtime.json")
        raw = manifest.read_bytes()
        refs = json.loads(raw)["files"]
        if not isinstance(refs, list):
            raise ValueError("Expected a list of runtime file references")
        expected = {ref["path"]: ref["sha256"] for ref in refs}
        entry = "scripts/frozen_entry.py"
        if len(expected) != len(refs) or not {entry, "src/vkf/__init__.py"} <= expected.keys():
            raise ValueError("Runtime inventory is missing required files or contains duplicates")

        files: dict[str, Path] = {}
        for directory, subdirs, names in root.walk():
            if directory == root:
                subdirs[:] = [name for name in subdirs if name not in {".venv", "node_modules"}]
            for name in names:
                path = directory / name
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"Unexpected runtime entry: {path}")
                files[path.relative_to(root).as_posix()] = path
        launch = files.pop("launch.py", None)
        # Comparing exact canonical paths also rejects absolute and traversal
        # references. Never open a path provided by the manifest.
        if launch is None or files.keys() != expected.keys():
            raise ValueError("Runtime files differ from the manifest")
        for relative, path in files.items():
            with path.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != expected[relative]:
                    raise ValueError(f"Runtime file hash differs: {relative}")
        with launch.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected[entry]:
                raise ValueError("Portable launcher differs from the frozen entry")
        return raw
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"RUNTIME_CORRUPT: {exc}") from None


def _portable_main(root: Path, raw_manifest: bytes) -> int:
    import argparse
    import os

    from vkf.build.models import RuntimeManifest
    from vkf.build.runtime import verify_runtime
    from vkf.model.common import VkfError

    parser = argparse.ArgumentParser(prog="launch.py")
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--range", metavar="START:END")
    args = parser.parse_args()
    # Use only the dependencies prepared in the portable runtime.
    for key in ("NODE_PATH", "NODE_OPTIONS"):
        os.environ.pop(key, None)
    try:
        manifest = RuntimeManifest.model_validate_json(raw_manifest, by_alias=True, by_name=False)
        verify_runtime(root, manifest, portable=True)
    except VkfError as exc:
        for issue in exc.diagnostics:
            print(f"{issue.code} {issue.path}: {issue.message}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"RUNTIME_CORRUPT: {exc}", file=sys.stderr)
        return 1

    from vkf.cli import main as cli

    command = ["render", str(args.project)]
    if args.range is not None:
        command.extend(["--range", args.range])
    return cli(command)


def main() -> None:
    entry = Path(__file__).resolve()
    portable = entry.name == "launch.py"
    if not sys.flags.isolated:
        raise SystemExit("Invoke the frozen entry with python -I")
    fresh = len(sys.argv) == 5 and sys.argv[3] == "--fresh-from"
    if not portable and not fresh and len(sys.argv) not in {2, 3}:
        raise SystemExit("Usage: python -I scripts/frozen_entry.py BUILD_DIRECTORY [LOCAL_DEPENDENCY_ROOT]")
    sys.dont_write_bytecode = True
    root = entry.parent if portable else entry.parents[1]
    _check_python_sources(root)
    if portable:
        raw_manifest = _verified_portable_manifest(root)
        sys.path.insert(0, str(root / "src"))
        raise SystemExit(_portable_main(root, raw_manifest))

    build = Path(sys.argv[1]).resolve(strict=True)
    if build.parent.name != "builds" or build / "runtime" != root:
        raise SystemExit("BUILD_INPUT_INVALID: expected the runtime of a project build")

    sys.path.insert(0, str(root / "src"))
    from vkf.build.models import BUILD_ID, canonical_json, model_bytes
    from vkf.build.resume import frozen_build_runtime
    from vkf.build.runtime import prepared_node_modules, verify_runtime
    from vkf.model.common import VkfError
    from vkf.project import project_error, resource_path
    from vkf.project.locking import project_lock

    local_dependencies = Path(sys.argv[2]) if len(sys.argv) >= 3 else root
    parent_build_claim = sys.argv[4] if fresh else None
    project = build.parent.parent

    try:
        if not BUILD_ID.fullmatch(build.name):
            raise project_error("BUILD_ID_INVALID", build, "Expected a build attempt ID")
        with project_lock(project, "build", parent_build_claim=parent_build_claim):
            directory = resource_path(project, Path("builds") / build.name)
            runtime, expected = frozen_build_runtime(directory)
            with prepared_node_modules(runtime, local_dependencies):
                verify_runtime(runtime, expected)
                from vkf.build.run import execute_frozen_build

                manifest = execute_frozen_build(directory, fresh=fresh)
        raw, status = model_bytes(manifest), 0
    except VkfError as exc:
        raw = canonical_json([issue.model_dump(by_alias=True) for issue in exc.diagnostics])
        status = 1
    except KeyboardInterrupt:
        error = project_error("BUILD_INTERRUPTED", build, "Build interrupted by SIGINT")
        raw = canonical_json([issue.model_dump(by_alias=True) for issue in error.diagnostics])
        status = 130
    try:
        with open(sys.stdout.fileno(), "wb", closefd=False) as result:
            result.write(raw + b"\n")
    except BrokenPipeError:
        # The launcher may have died while this writer finished its build.
        pass
    raise SystemExit(status)


if __name__ == "__main__":
    main()
