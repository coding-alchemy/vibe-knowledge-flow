import json
import os
import subprocess
import sys
from pathlib import Path
from subprocess import CompletedProcess
from typing import Literal

import pytest

from conftest import SOURCE_BYTES
from factories import film_data
from vkf.model.common import VkfError
from vkf.project.edit import read_draft, save_draft
from vkf.project.locking import project_lock
from vkf.project.source_range import validate_source_range


def test_utf16_bom_and_byte_cas(project: Path) -> None:
    raw = SOURCE_BYTES
    validate_source_range(raw, 1, 3)
    with pytest.raises(VkfError):
        validate_source_range(raw, 1, 2)
    before = read_draft(project)
    (project / "film.json").write_bytes(before.bytes + b"\n")
    with pytest.raises(VkfError) as error:
        save_draft(project, before.sha256, before.film)
    assert error.value.diagnostics[0].code == "DRAFT_CONFLICT"
    assert read_draft(project).bytes == before.bytes + b"\n"


def test_source_range_at_end() -> None:
    validate_source_range(SOURCE_BYTES, 3, 6)
    for start, end in [(0, 0), (3, 2), (4, 7), (-1, 2), (2, 6)]:
        with pytest.raises(VkfError):
            validate_source_range(SOURCE_BYTES, start, end)


def test_two_processes_use_same_draft_hash(project: Path) -> None:
    before = read_draft(project)
    processes = []
    for name in ("first-writer", "second-writer"):
        path = project / (name + ".json")
        candidate = before.film.model_copy(update={"project_id": name})
        path.write_text(candidate.model_dump_json(by_alias=True), encoding="utf-8")
        args = ["save", str(project), "--from", str(path), "--expected", before.sha256]
        processes.append(subprocess.Popen([sys.executable, "-m", "vkf", *args],
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
    results = [(*process.communicate(timeout=10), process.returncode) for process in processes]
    assert sorted(code for _, _, code in results) == [0, 1]
    for stdout, stderr, code in results:
        if code:
            assert not stdout
            assert "DRAFT_CONFLICT" in stderr
        else:
            assert not stderr
            assert json.loads(stdout)["draftHash"] == read_draft(project).sha256
    assert read_draft(project).film.project_id in {"first-writer", "second-writer"}


@pytest.mark.parametrize("kind", ["write", "build"])
def test_lock_respects_live_owner_and_recovers_after_death(project: Path, kind: Literal["write", "build"]) -> None:
    code = """
import sys, time
from pathlib import Path
from vkf.project.locking import project_lock
with project_lock(Path(sys.argv[1]), sys.argv[2]):
    print("locked", flush=True)
    time.sleep(30)
"""
    owner = subprocess.Popen([sys.executable, "-c", code, str(project), kind],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert owner.stdout is not None and owner.stdout.readline() == "locked\n"
        with pytest.raises(VkfError) as error, project_lock(project, kind):
            pytest.fail("A live owner's lock was taken")
        assert error.value.diagnostics[0].code == ("PROJECT_LOCKED" if kind == "write" else "BUILD_BUSY")
    finally:
        owner.kill()
        owner.communicate(timeout=5)
    with project_lock(project, kind):
        pass


def test_ownerless_write_lock_is_preserved(project: Path) -> None:
    lock = project / ".cache" / "write.lock"
    lock.mkdir(parents=True)
    with pytest.raises(VkfError, match="PROJECT_LOCKED"), project_lock(project, "write"):
        pytest.fail("An unknown lock was reclaimed")
    assert lock.is_dir()


def cli(*args: str) -> CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "vkf", *args], capture_output=True, text=True, timeout=10)


def test_cli_initializes_and_saves_a_structurally_valid_speech_draft(tmp_path: Path) -> None:
    target = tmp_path / "fresh"
    result = cli("init", str(target))
    assert result.returncode == 0 and not result.stderr
    draft = read_draft(target)
    assert draft.film.schema_version == 2 and b'"voice"' not in draft.bytes
    fonts = target / "assets" / "fonts"
    for name in ("NotoSansSC.ttf", "NotoSerifSC.ttf", "OFL-notosanssc.txt", "OFL-notoserifsc.txt", "sources.json"):
        assert (fonts / name).stat().st_size > 0
    repeated = cli("init", str(target))
    assert repeated.returncode == 1 and not repeated.stdout
    assert read_draft(target).sha256 == draft.sha256
    candidate = tmp_path / "candidate.json"
    candidate.write_text(json.dumps(film_data("speech")), encoding="utf-8")
    saved = cli("save", str(target), "--from", str(candidate), "--expected", draft.sha256)
    assert saved.returncode == 0 and not saved.stderr
    checked = cli("validate", str(target))
    assert checked.returncode == 0 and not checked.stderr
    assert read_draft(target).film.segments[0].kind == "speech"


def test_write_lock_rejects_cache_outside_project(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, project / ".cache")
    before = read_draft(project)
    with pytest.raises(VkfError, match="RESOURCE_PATH"):
        save_draft(project, before.sha256, before.film)
    assert list(outside.iterdir()) == []


def test_invalid_candidate_does_not_replace_draft(project: Path) -> None:
    before = read_draft(project)
    before.film.entities[0].data["nonFinite"] = float("inf")
    with pytest.raises(VkfError, match="INVALID_RECORD"):
        save_draft(project, before.sha256, before.film)
    assert read_draft(project).bytes == before.bytes


def test_cli_diagnoses_project_symlink_loop(tmp_path: Path) -> None:
    target = tmp_path / "loop"
    target.symlink_to(target.name)
    result = cli("storyboard", str(target))
    assert result.returncode == 1
    assert not result.stdout
    assert "RESOURCE_PATH" in result.stderr
    assert "Traceback" not in result.stderr
