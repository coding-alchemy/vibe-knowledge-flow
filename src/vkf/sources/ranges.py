from ..model.common import MAX_SAFE_INTEGER
from ..common.errors import error as project_error


def source_contents(raw: bytes) -> str:
    # Match the legacy UTF-8 decoding while excluding a single leading BOM.
    return raw.decode("utf-8-sig", errors="replace")


def validate_source_range(raw: bytes, start: int, end: int) -> None:
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= MAX_SAFE_INTEGER:
        raise project_error("INVALID_RANGE", "source", "Source range must use nonnegative, increasing UTF-16 offsets")
    text = source_contents(raw).encode("utf-16-le")
    length = len(text) // 2
    if end > length:
        raise project_error("INVALID_RANGE", "source", f"Source range [{start}, {end}) exceeds {length} UTF-16 code units")
    for offset in (start, end):
        if offset < length and 0xDC <= text[2 * offset + 1] <= 0xDF:
            raise project_error("INVALID_RANGE", "source", f"Source range [{start}, {end}) splits a UTF-16 surrogate pair")
