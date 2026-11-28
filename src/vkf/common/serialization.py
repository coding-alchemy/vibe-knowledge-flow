import json
from hashlib import sha256

from ..model.common import AssetRef, ContractModel


def canonical_json(value: object) -> bytes:
    # JSON escapes lone surrogates, which have no direct UTF-8 representation.
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      ensure_ascii=False).encode("utf-8", errors="backslashreplace")


def model_bytes(value: ContractModel) -> bytes:
    return canonical_json(value.model_dump(by_alias=True, mode="json"))


def asset_ref(path: str, raw: bytes) -> AssetRef:
    return AssetRef(path=path, sha256=sha256(raw).hexdigest())
