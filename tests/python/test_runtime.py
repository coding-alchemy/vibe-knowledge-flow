from pathlib import Path

import pytest

from vkf.build.runtime import capture_runtime, verify_runtime
from vkf.model.common import VkfError

RUNTIME = Path(__file__).resolve().parents[2]


def test_runtime_manifest_complete(tmp_path):
    frozen = tmp_path / "runtime"
    manifest = capture_runtime(RUNTIME, frozen)
    paths = {ref.path for ref in manifest.files}
    assert {
        "src/vkf/cli.py", "scripts/frozen_entry.py", "renderer/worker/main.ts",
        "contracts/film.schema.json", "assets/themes/warm-paper.json",
        "assets/fonts/OFL-notoserifsc.txt", "uv.lock", "package-lock.json",
    } <= paths
    assert all(getattr(manifest, field) for field in (
        "python_version", "node_version", "chromium_version", "ffmpeg_version", "ffprobe_version", "os", "arch",
    ))
    assert not (frozen / "node_modules").exists()
    # Dependency preparation is separate from capture.
    (frozen / "node_modules").symlink_to(RUNTIME / "node_modules", target_is_directory=True)
    verify_runtime(frozen, manifest)
    extra = frozen / "src/vkf/extra.py"
    extra.write_text("# added")
    with pytest.raises(VkfError, match="RUNTIME_CORRUPT"):
        verify_runtime(frozen, manifest)
    extra.unlink()
    (frozen / "contracts/film.schema.json").write_text("{}")
    with pytest.raises(VkfError, match="RUNTIME_CORRUPT"):
        verify_runtime(frozen, manifest)
    (frozen / "contracts/film.schema.json").unlink()
    with pytest.raises(VkfError, match="RUNTIME_CORRUPT"):
        verify_runtime(frozen, manifest)


def test_runtime_refuses_unprepared_or_unmatched_environment(tmp_path):
    frozen = tmp_path / "runtime"
    manifest = capture_runtime(RUNTIME, frozen)
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT"):
        verify_runtime(frozen, manifest)

    (frozen / "node_modules").symlink_to(RUNTIME / "node_modules", target_is_directory=True)
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT"):
        verify_runtime(frozen, manifest.model_copy(update={"chromium_version": "0.0.0"}))

    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT"):
        verify_runtime(frozen, manifest.model_copy(update={"ffprobe_version": "different ffprobe"}))

    (frozen / "src/vkf/__pycache__").mkdir()
    with pytest.raises(VkfError, match="RUNTIME_CORRUPT"):
        verify_runtime(frozen, manifest)


def test_isolated_entry_uses_the_captured_python_package(tmp_path, project):
    import os
    import shutil
    import subprocess
    import sys

    from vkf.build.models import BuildOptions, RuntimeManifest
    from vkf.build.runtime import verify_runtime_files
    from vkf.project.snapshot import freeze_input

    source = tmp_path / "source"
    for directory in ("assets", "contracts", "renderer", "scripts", "src"):
        shutil.copytree(RUNTIME / directory, source / directory, ignore=shutil.ignore_patterns("__pycache__"))
    for name in (".node-version", ".python-version", "package.json", "package-lock.json", "pyproject.toml",
                 "tsconfig.json", "uv.lock"):
        shutil.copyfile(RUNTIME / name, source / name)
    (source / "node_modules").symlink_to(RUNTIME / "node_modules", target_is_directory=True)
    executor = source / "src/vkf/build/run.py"
    executor.write_text("""
from .models import read_build_manifest

def execute_frozen_build(build, *, fresh=False):
    (build / "marker").write_text("frozen executor")
    return read_build_manifest(build)
""")

    snapshot = freeze_input(project, BuildOptions(), source)
    build, frozen = snapshot.build_dir, snapshot.runtime_dir
    manifest = RuntimeManifest.model_validate_json((build / "runtime.json").read_bytes())
    verify_runtime_files(frozen, manifest)
    (frozen / "node_modules").symlink_to(RUNTIME / "node_modules", target_is_directory=True)
    executor.write_text('raise RuntimeError("development code executed")\n')

    subprocess.run(
        [sys.executable, "-I", str(frozen / "scripts/frozen_entry.py"), str(build)],
        cwd=source, env={**os.environ, "PYTHONPATH": str(source / "src")}, check=True,
    )
    assert (build / "marker").read_text() == "frozen executor"
    assert not (frozen / "src/vkf/__pycache__").exists()


@pytest.mark.parametrize("relative", [
    "src/vkf/build/runtime.so",
    "src/vkf/build/.shadow.py",
    "renderer/node_modules/ajv/package.json",
])
def test_runtime_refuses_unlisted_executable_artifacts(tmp_path, relative):
    from vkf.build.runtime import verify_runtime_files

    frozen = tmp_path / "runtime"
    manifest = capture_runtime(RUNTIME, frozen)
    artifact = frozen / relative
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"unlisted runtime artifact")
    with pytest.raises(VkfError, match="RUNTIME_CORRUPT"):
        verify_runtime_files(frozen, manifest)
    if relative.endswith("/runtime.so"):
        import subprocess
        import sys

        from vkf.build.models import model_bytes

        (tmp_path / "runtime.json").write_bytes(model_bytes(manifest))
        result = subprocess.run(
            [sys.executable, "-I", str(frozen / "scripts/frozen_entry.py"), str(tmp_path)],
            capture_output=True, text=True,
        )
        assert result.returncode != 0
        assert "RUNTIME_CORRUPT" in result.stderr
        assert "runtime.so" in result.stderr


def test_runtime_refuses_mismatched_installed_dependencies(tmp_path, monkeypatch):
    import json
    import shutil
    from importlib import metadata

    frozen = tmp_path / "runtime"
    manifest = capture_runtime(RUNTIME, frozen)
    modules = frozen / "node_modules"
    shutil.copytree(RUNTIME / "node_modules", modules, symlinks=True)
    ajv = modules / "ajv/package.json"
    locked_package = ajv.read_bytes()
    ajv.write_text(json.dumps({**json.loads(locked_package), "version": "0.0.0"}))
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT") as caught:
        verify_runtime(frozen, manifest)
    assert "node_modules/ajv requires" in caught.value.diagnostics[0].message

    ajv.write_bytes(locked_package)
    installed_version = metadata.version
    monkeypatch.setattr(metadata, "version", lambda name: "0.0.0" if name == "mdurl" else installed_version(name))
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT") as caught:
        verify_runtime(frozen, manifest)
    assert "mdurl" in caught.value.diagnostics[0].message


def test_node_runtime_resolves_lock_listed_nested_dependencies(tmp_path):
    import json
    import shutil
    import subprocess

    frozen = tmp_path / "runtime"
    manifest = capture_runtime(RUNTIME, frozen)
    modules = frozen / "node_modules"
    shutil.copytree(RUNTIME / "node_modules", modules, symlinks=True)
    nested = modules / "ajv/node_modules/fast-deep-equal"
    shutil.copytree(modules / "fast-deep-equal", nested)
    package = nested / "package.json"
    locked_package = package.read_bytes()
    wrong_package = {**json.loads(locked_package), "version": "0.0.0"}
    package.write_text(json.dumps(wrong_package))

    resolved = subprocess.check_output(["node", "-e", """
const fromAjv = require('node:module').createRequire(require.resolve('ajv'));
const path = fromAjv.resolve('fast-deep-equal/package.json');
console.log(JSON.stringify({ path, version: require(path).version }));
"""], cwd=frozen, text=True)
    assert json.loads(resolved) == {"path": str(package.resolve()), "version": "0.0.0"}
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT") as caught:
        verify_runtime(frozen, manifest)
    assert "node_modules/ajv/node_modules/fast-deep-equal" in caught.value.diagnostics[0].message

    package.write_bytes(locked_package)
    lock_path = frozen / "package-lock.json"
    lock = json.loads(lock_path.read_bytes())
    lock["packages"]["node_modules/ajv/node_modules/fast-deep-equal"] = lock["packages"]["node_modules/fast-deep-equal"]
    lock_path.write_text(json.dumps(lock))
    matching_root = tmp_path / "matching"
    matching = capture_runtime(frozen, matching_root)
    (matching_root / "node_modules").symlink_to(modules, target_is_directory=True)
    verify_runtime(matching_root, matching)

    package.write_text(json.dumps(wrong_package))
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT") as caught:
        verify_runtime(matching_root, matching)
    assert "node_modules/ajv/node_modules/fast-deep-equal requires" in caught.value.diagnostics[0].message

    # Both lock keys exist, so the resolved version alone cannot detect the alias.
    shutil.rmtree(nested)
    nested.symlink_to(modules / "fast-deep-equal", target_is_directory=True)
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT") as caught:
        verify_runtime(matching_root, matching)
    assert "node_modules/ajv/node_modules/fast-deep-equal" in caught.value.diagnostics[0].message


def test_esbuild_platform_package_cannot_alias_another_locked_version(tmp_path):
    import shutil
    import subprocess

    platform_package = subprocess.check_output(
        ["node", "-p", "process.platform + '-' + process.arch"], text=True,
    ).strip()
    relative = Path("@esbuild") / platform_package
    other_relative = Path("vitest/node_modules") / relative
    if not all((RUNTIME / "node_modules" / path).is_dir() for path in (relative, other_relative)):
        pytest.skip("both locked esbuild binaries must be installed")

    frozen = tmp_path / "runtime"
    manifest = capture_runtime(RUNTIME, frozen)
    modules = frozen / "node_modules"
    shutil.copytree(RUNTIME / "node_modules", modules, symlinks=True)
    package = modules / relative
    shutil.rmtree(package)
    package.symlink_to(modules / other_relative, target_is_directory=True)

    transform = subprocess.run(
        ["node", "-e", "require('esbuild').transformSync('let n = 0')"], cwd=frozen,
        capture_output=True, text=True,
    )
    assert transform.returncode != 0
    assert "does not match binary version" in transform.stderr
    with pytest.raises(VkfError, match="RUNTIME_ENVIRONMENT") as caught:
        verify_runtime(frozen, manifest)
    assert relative.as_posix() in caught.value.diagnostics[0].message
