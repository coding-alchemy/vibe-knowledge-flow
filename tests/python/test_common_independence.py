import subprocess
import sys
from pathlib import Path


def test_common_import_does_not_load_domain_modules():
    script = """
import sys
from importlib.abc import MetaPathFinder

blocked = ('vkf.project', 'vkf.build', 'vkf.timeline', 'vkf.worker', 'vkf.model.film')

class Guard(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == name or fullname.startswith(name + '.') for name in blocked):
            raise AssertionError(fullname)

sys.meta_path.insert(0, Guard())
from vkf.common import errors, files, locking, media_tools, process, serialization

assert serialization.canonical_json({'b': 2, 'a': '😀'}) == '{"a":"😀","b":2}'.encode()
"""
    subprocess.run([sys.executable, "-c", script], check=True)


def test_common_serialization_preserves_bytes():
    from vkf.build.models import asset_ref as old_asset_ref, canonical_json as old_canonical_json
    from vkf.common.serialization import asset_ref, canonical_json

    assert canonical_json({"b": 2, "a": 1}) == b'{"a":1,"b":2}'
    assert canonical_json({"b": 2, "a": "😀"}) == old_canonical_json({"b": 2, "a": "😀"})
    assert old_asset_ref("x", b"abc") == asset_ref("x", b"abc")


def test_shared_write_lock_contends_with_project_lock(tmp_path: Path):
    from vkf.model.common import VkfError
    from vkf.project.locking import project_lock

    script = """
import sys
from pathlib import Path
from vkf.common.locking import write_lock

with write_lock(Path(sys.argv[1])):
    print('held', flush=True)
    sys.stdin.read()
"""
    with subprocess.Popen([sys.executable, "-c", script, str(tmp_path)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as child:
        try:
            assert child.stdout is not None and child.stdout.readline().strip() == "held"
            import pytest
            with pytest.raises(VkfError, match="PROJECT_LOCKED"):
                with project_lock(tmp_path, "write"):
                    pytest.fail("The project writer entered the shared lock")
        finally:
            child.communicate(timeout=10)
        assert child.returncode == 0
    with project_lock(tmp_path, "write"):
        pass
