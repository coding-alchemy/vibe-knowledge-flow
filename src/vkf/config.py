"""Read the shared local configuration without disclosing its contents."""

import json
from pathlib import Path
from typing import Any


def config_path(path: Path | None = None) -> Path:
    return (path if path is not None else Path.home() / ".config/vibe_config/config").expanduser().absolute()


def read_private_config(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_bytes())
        if not isinstance(document, dict):
            raise ValueError
        return document
    except (OSError, ValueError):
        pass
    raise ValueError("Cannot read configuration or its format is invalid")
