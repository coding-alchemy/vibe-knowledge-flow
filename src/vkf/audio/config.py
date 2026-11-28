"""Read local configuration without exposing credentials to project records."""

import json
import os
import re
from pathlib import Path
from typing import Any

from ..config import config_path as audio_config_path
from ..config import read_private_config
from ..common.errors import error as project_error
from .models import AdapterConfig, AudioConfig

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _read_document(path: Path) -> tuple[dict[str, Any], dict[str, str]]:
    try:
        document = read_private_config(path)
        credentials = document.get("credentials", {})
        if not isinstance(credentials, dict) or any(
            not _ENV_NAME.fullmatch(key) or not isinstance(value, str) or "\x00" in value
            for key, value in credentials.items()
        ):
            raise ValueError("Invalid credentials")
        return document, credentials
    except (OSError, ValueError):
        # JSON and validation exceptions may include the original credential text.
        raise project_error("AUDIO_CONFIG", path, "Cannot read configuration or its format is invalid") from None


def load_audio_config(path: Path | None = None) -> AudioConfig:
    actual = audio_config_path(path)
    if path is None and not actual.exists():
        return AudioConfig(adapters=[])
    document, _ = _read_document(actual)
    # Explicit legacy audio.json files remain usable; no fallback to the old location.
    payload = document.get("audio", {key: document[key] for key in ("adapters", "aligners") if key in document})
    if "audio" not in document and not payload:
        payload = {"adapters": []}
    try:
        config = AudioConfig.model_validate_json(json.dumps(payload), by_alias=True, by_name=False)
    except ValueError:
        raise project_error("AUDIO_CONFIG", actual, "Invalid audio command configuration") from None
    for adapter in [*config.adapters, *config.aligners]:
        adapter._config_path = actual
    return config


def resolve_credentials(config: AdapterConfig) -> dict[str, str]:
    """Resolve only this command's allowlist, without changing os.environ."""
    credentials = _read_document(config._config_path)[1] if config._config_path is not None else {}
    resolved = {}
    for name in config.credential_env:
        value = credentials[name] if name in credentials else os.environ.get(name, "")
        if value.strip():
            resolved[name] = value
    return resolved


def init_audio_config(path: Path | None = None) -> Path:
    actual = audio_config_path(path)
    try:
        actual.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(actual, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump({"audio": {"adapters": [], "aligners": []}, "credentials": {}}, stream, indent=2)
            stream.write("\n")
    except FileExistsError:
        raise project_error("AUDIO_CONFIG_EXISTS", actual, "Configuration already exists; it was not changed") from None
    except OSError:
        raise project_error("AUDIO_CONFIG", actual, "Cannot create configuration") from None
    return actual
