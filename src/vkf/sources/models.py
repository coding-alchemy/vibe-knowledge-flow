from typing import Literal

from ..model.common import AssetRef, ContractModel
from ..model.film import Source


class SourceBundle(ContractModel):
    schema_version: Literal[1] = 1
    sources: list[Source]
    files: list[AssetRef]
    origins: dict[str, str]
