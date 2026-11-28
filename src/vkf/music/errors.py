from pathlib import Path

from ..model.common import Diagnostic, VkfError


def music_error(code: str, path: Path | str, message: str) -> VkfError:
    return VkfError([Diagnostic(code=code, path=str(path), message=message, ids=[])])
