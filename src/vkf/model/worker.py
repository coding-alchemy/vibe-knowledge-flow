import re
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, model_validator

from .common import AssetRef, ContractModel, Count, Diagnostic, FrameRange, Id, JsonData, Omittable, ResourcePath
from .film import Entity

# A module specifier is resolved relative to the importing module, unlike a
# persisted project path. The host resource graph checks the resolved target.
DrawingSpecifier = Annotated[str, Field(pattern=re.compile(r"^\.\.?/[^\\\x00-\x1f]+(?![\s\S])"))]


class DrawingModule(ContractModel):
    source: str
    dependencies: dict[DrawingSpecifier, ResourcePath] = Field(json_schema_extra={"additionalProperties": False})


class AnalyzeDrawingPayload(ContractModel):
    path: ResourcePath
    source: str


class ExpandDrawingsPayload(ContractModel):
    entities: list[Entity]
    modules: dict[ResourcePath, DrawingModule] = Field(json_schema_extra={"additionalProperties": False})


def _reject_boolean_version(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("Worker protocol version must be numeric")
    return value


ProtocolVersion = Annotated[Literal[1], BeforeValidator(_reject_boolean_version)]


class InspectLayoutPayload(ContractModel):
    packet_path: Id
    resources_root: Id
    frames: list[Count]


class RenderFramesPayload(ContractModel):
    packet_path: Id
    resources_root: Id
    range: FrameRange


class WorkerRequest(ContractModel):
    protocol_version: ProtocolVersion
    request_id: Id
    operation: Literal["analyze-drawing", "expand-drawings", "inspect-layout", "render-frames"]
    payload: AnalyzeDrawingPayload | ExpandDrawingsPayload | InspectLayoutPayload | RenderFramesPayload
    output_dir: Omittable[Id] = None
    result_path: Omittable[Id] = None

    @model_validator(mode="after")
    def check_operation(self) -> "WorkerRequest":
        expected = {
            "analyze-drawing": AnalyzeDrawingPayload,
            "expand-drawings": ExpandDrawingsPayload,
            "inspect-layout": InspectLayoutPayload,
            "render-frames": RenderFramesPayload,
        }[self.operation]
        if not isinstance(self.payload, expected):
            raise ValueError("Payload does not match worker operation")
        return self


class AnalyzeDrawingResult(ContractModel):
    specifiers: list[DrawingSpecifier]


class ExpandDrawingsResult(ContractModel):
    # Python checks the expanded Entity and Film contracts in the resource
    # stage. This transport preserves the drawing output before that check.
    entities: list[dict[str, JsonData]]


class FrameDiagnostic(Diagnostic):
    frame: Count


class LayoutReport(ContractModel):
    sampled_frames: list[Count]
    diagnostics: list[FrameDiagnostic]


class RenderedFrame(ContractModel):
    frame: Count
    asset: AssetRef


class FramesResult(ContractModel):
    range: FrameRange
    frames: list[RenderedFrame]


class WorkerResult(ContractModel):
    protocol_version: ProtocolVersion
    request_id: Id
    ok: bool
    diagnostics: list[Diagnostic]
    output_refs: list[AssetRef]
    payload: AnalyzeDrawingResult | ExpandDrawingsResult | LayoutReport | FramesResult | None
