import argparse
import json
import sys
from pathlib import Path

from pydantic import BaseModel
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaValue, models_json_schema
from pydantic_core import core_schema

from .audio.models import PluginRequest, PluginResult, VoicePreset
from .delivery.review import ReviewFile
from .model.audio import AnchorEvidence, AudioAsset, NarrationBinding, PhraseAnchor, SpeechRequest, SpeechResult
from .model.capabilities import Capabilities
from .model.common import Diagnostic, FrameRange
from .model.film import Film
from .model.worker import WorkerRequest, WorkerResult
from .music.models import MusicRequest, MusicResult
from .timeline.packet import ScenePacket
from .web.views import BuildView, PreviewState

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"
SCHEMA_MODELS: dict[str, tuple[type[BaseModel], ...]] = {
    "film": (Film, Diagnostic, FrameRange),
    "worker": (WorkerRequest,),
    "worker-result": (WorkerResult,),
    "scene-packet": (ScenePacket,),
    "review": (ReviewFile,),
    "preview": (BuildView, PreviewState),
    "speech-plugin-request": (PluginRequest,),
    "speech-plugin-result": (PluginResult,),
    "music-request": (MusicRequest,),
    "music-result": (MusicResult,),
    "audio": (
        SpeechRequest, AudioAsset, PhraseAnchor, AnchorEvidence, SpeechResult,
        NarrationBinding, Capabilities, VoicePreset,
    ),
}


class ContractSchema(GenerateJsonSchema):
    def field_title_should_be_set(self, schema: object) -> bool:
        # Named definitions keep their titles; inline fields need no TS alias.
        return False

    def tagged_union_schema(self, schema: core_schema.TaggedUnionSchema) -> JsonSchemaValue:
        result = super().tagged_union_schema(schema)
        # The standard oneOf/const keywords already enforce the tag. The
        # OpenAPI discriminator annotation is unsupported by strict validators.
        result.pop("discriminator", None)
        return result


def schemas() -> dict[str, JsonSchemaValue]:
    output = {}
    for name, models in SCHEMA_MODELS.items():
        refs, definitions = models_json_schema(
            [(model, "validation") for model in models], schema_generator=ContractSchema,
        )
        # Single wire message schemas point to their primary root. Audio is a
        # collection of definitions for future callers, with no active protocol.
        root = {} if name == "audio" else refs[models[0], "validation"]
        output[name] = {"$schema": ContractSchema.schema_dialect, **root, **definitions}
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate JSON Schema from VKF models")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    stale = []
    for name, schema in schemas().items():
        path = CONTRACTS_DIR / f"{name}.schema.json"
        expected = (json.dumps(schema, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()
        if args.check:
            if not path.is_file() or path.read_bytes() != expected:
                stale.append(path.name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(expected)
    if stale:
        print(f"Regenerate schemas with python -m vkf.contracts: {', '.join(stale)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
