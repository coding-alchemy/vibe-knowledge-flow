import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..common.serialization import canonical_json
from ..model.common import ContractModel, Diagnostic, JsonData, VkfError
from ..common.errors import error as project_error
from ..common.files import resource_path
from ..common.process import stop_process_group
from .config import resolve_credentials
from .models import AdapterConfig, GeneratedAudio, PluginRequest, PluginResult, ProviderDescription, VoicePreset

_TRANSPORT = ".adapter-"
_RUNTIME_ENV = {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT"}


def invoke_command(config: AdapterConfig, request: ContractModel, *, output_dir: Path) -> bytes:
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir.resolve(strict=True)
    credentials = resolve_credentials(config)
    env = {key: os.environ[key] for key in _RUNTIME_ENV if key in os.environ}
    env.update(credentials)
    with TemporaryDirectory(prefix=_TRANSPORT, dir=output) as directory:
        request_path = Path(directory) / "request.json"
        result_path = Path(directory) / "result.json"
        request_path.write_bytes(canonical_json({
            **request.model_dump(by_alias=True, mode="json"),
            "outputDir": str(output), "resultPath": str(result_path),
        }))
        try:
            child = subprocess.Popen(
                [*config.command, str(request_path)], cwd=config.cwd, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            raise project_error("ADAPTER_NOT_SUBMITTED", config.provider_id, "Cannot start adapter command") from exc
        try:
            exit_code = child.wait(timeout=config.timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            stop_process_group(child)
            raise project_error("ADAPTER_UNKNOWN", config.provider_id, "Adapter timed out; submission unknown") from exc
        except BaseException:
            stop_process_group(child)
            raise
        if not result_path.is_file() or result_path.resolve() != result_path:
            raise project_error("ADAPTER_UNKNOWN", config.provider_id, "Adapter exited without a trustworthy result")
        raw = result_path.read_bytes()
        for value in credentials.values():
            if (
                value.encode() in raw or json.dumps(value)[1:-1].encode() in raw
            ):
                raise project_error("ADAPTER_INVALID", config.provider_id, "Adapter returned credential material")
        if exit_code != 0:
            # A command may exit nonzero and still publish a structured failure.
            try:
                parsed = json.loads(raw)
            except ValueError as exc:
                raise project_error("ADAPTER_UNKNOWN", config.provider_id, "Adapter returned no valid failure") from exc
            if not isinstance(parsed, dict) or parsed.get("ok") is not False:
                raise project_error("ADAPTER_UNKNOWN", config.provider_id, "Adapter exited unsuccessfully")
        return raw


def _result(config: AdapterConfig, request: PluginRequest, output_dir: Path) -> PluginResult:
    if (config.provider_id, config.endpoint) != (request.preset.provider_id, request.endpoint):
        raise project_error("ADAPTER_UNSUPPORTED", config.provider_id, "Request does not match configured adapter")
    raw = invoke_command(config, request, output_dir=output_dir)
    try:
        result = PluginResult.model_validate_json(raw, by_alias=True, by_name=False)
        if (result.request_id, result.operation, result.request_fingerprint) != (
            request.request_id, request.operation, request.request_fingerprint,
        ):
            raise ValueError("Result identity differs from the request")
    except ValueError as exc:
        raise project_error("ADAPTER_INVALID", config.provider_id, "Invalid adapter response or request identity") from exc
    if _has_secret_fields(result.provenance):
        raise project_error("ADAPTER_INVALID", config.provider_id, "Adapter provenance contains a credential or URL field")
    if result.error:
        code = "ADAPTER_" + result.error.upper().replace("-", "_")
        request_id = result.provenance.get("requestId")
        raise VkfError([Diagnostic(code=code, path=config.provider_id, message=f"Adapter reported {result.error}",
                                  ids=[request_id] if isinstance(request_id, str) else [])])
    return result


def _has_secret_fields(data: JsonData) -> bool:
    if isinstance(data, dict):
        return any(
            any(word in key.lower() for word in ("secret", "accesstoken", "url", "authorization", "apikey"))
            or _has_secret_fields(value) for key, value in data.items()
        )
    if isinstance(data, list):
        return any(_has_secret_fields(value) for value in data)
    return isinstance(data, str) and ("https://" in data or "http://" in data)


def describe_adapter(config: AdapterConfig, preset: VoicePreset) -> ProviderDescription:
    with TemporaryDirectory(prefix="vkf-describe-") as directory:
        output = Path(directory)
        result = _result(config, PluginRequest(
            request_id=uuid4().hex, operation="describe", preset=preset, endpoint=config.endpoint,
            output_dir=str(output), result_path=str(output / "result.json"),
        ), output)
    description = result.description
    if description is None or (description.provider_id, description.model) != (preset.provider_id, preset.model):
        raise project_error("ADAPTER_INVALID", config.provider_id, "Description does not match the preset")
    return description


def _output_path(output: Path, relative: str) -> Path:
    try:
        output = output.resolve(strict=True)
        path = resource_path(output, Path(relative))
        if path == output or path.relative_to(output).parts[0].startswith(_TRANSPORT):
            raise ValueError("Reserved adapter path")
        return path
    except (OSError, RuntimeError, ValueError, VkfError) as exc:
        raise project_error("ADAPTER_INVALID", relative, "Adapter output is outside its allowed scope or invalid") from exc


def adapter_output(output: Path, relative: str) -> Path:
    path = _output_path(output, relative)
    try:
        if path.is_file() and path.stat().st_size > 0:
            return path
    except OSError as exc:
        raise project_error("ADAPTER_INVALID", relative, "Cannot read adapter output") from exc
    raise project_error("ADAPTER_INVALID", relative, "Expected a nonempty adapter output file")


def synthesize(config: AdapterConfig, request: PluginRequest, *, output_dir: Path) -> GeneratedAudio:
    result = _result(config, request, output_dir)
    if result.audio_file is None or result.request_fingerprint is None:
        raise project_error("ADAPTER_INVALID", config.provider_id, "Expected synthesis result")
    fields = {}
    if result.timing_file is not None:
        fields["timing_path"] = _output_path(output_dir, result.timing_file)
    return GeneratedAudio(
        request_fingerprint=result.request_fingerprint, audio_path=adapter_output(output_dir, result.audio_file),
        provenance=result.provenance, **fields,
    )
