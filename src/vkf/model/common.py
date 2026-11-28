import re
from typing import Annotated, Any, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

MAX_SAFE_INTEGER = 2**53 - 1


def _whole_number(value: object) -> object:
    # JSON Schema and the legacy JS runtime accept integral JSON numbers (e.g. 30.0).
    if isinstance(value, float) and value.is_integer() and abs(value) <= MAX_SAFE_INTEGER:
        return int(value)
    return value


SafeInt = Annotated[int, Field(ge=-MAX_SAFE_INTEGER, le=MAX_SAFE_INTEGER), BeforeValidator(_whole_number)]
Count = Annotated[int, Field(ge=0, le=MAX_SAFE_INTEGER), BeforeValidator(_whole_number)]
PositiveCount = Annotated[int, Field(gt=0, le=MAX_SAFE_INTEGER), BeforeValidator(_whole_number)]
Finite = Annotated[float, Field(allow_inf_nan=False)]
Positive = Annotated[Finite, Field(gt=0)]
NonNegative = Annotated[Finite, Field(ge=0)]
Id = Annotated[str, Field(min_length=1)]
# Wire paths use forward slashes. Reject drive or URI prefixes, parent components,
# backslashes, and control characters in both Python and the generated Schema.
ResourcePath = Annotated[str, Field(pattern=re.compile(
    r"^(?!/|[A-Za-z][A-Za-z0-9+.-]*:)(?![\s\S]*(?:^|/)\.\.(?:/|$))[^\\\x00-\x1f]+(?![\s\S])"
))]
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$", min_length=64, max_length=64)]

type JsonData = None | bool | int | Finite | str | list[JsonData] | dict[str, JsonData]

T = TypeVar("T")


def _non_null(value: object) -> object:
    if value is None:
        raise ValueError("Omit this field when it has no value")
    return value


def _omittable_schema(schema: dict[str, Any]) -> None:
    schema.pop("default", None)
    # Python uses None for omitted values. On the wire only omission is valid.
    variants = [variant for variant in schema.pop("anyOf") if variant != {"type": "null"}]
    if len(variants) == 1:
        schema.update(variants[0])
    else:
        schema["anyOf"] = variants


Omittable = Annotated[
    T | None,
    BeforeValidator(_non_null),
    Field(exclude_if=lambda value: value is None, json_schema_extra=_omittable_schema),
]


class ContractModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
    )


class Diagnostic(ContractModel):
    code: str
    path: str
    message: str
    ids: list[str]
    deficit_frames: Omittable[Count] = None


class VkfError(Exception):
    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        self.diagnostics = diagnostics
        super().__init__(", ".join(f"{issue.code} {issue.path}" for issue in diagnostics))


class AssetRef(ContractModel):
    path: ResourcePath
    sha256: Sha256


class FrameRange(ContractModel):
    start_frame: Count
    end_frame: Count

    @model_validator(mode="after")
    def check_range(self) -> "FrameRange":
        if self.end_frame <= self.start_frame:
            raise ValueError("Frame range must be nonempty and increasing")
        return self


def json_pointer(*parts: str | int) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)
