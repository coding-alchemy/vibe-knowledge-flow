from hashlib import sha256
from pathlib import Path

import pytest

from factories import silent_film

SOURCE_BYTES = b"\xef\xbb\xbf" + "甲😀乙\r\n".encode()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "source.md").write_bytes(SOURCE_BYTES)
    fonts = root / "assets" / "fonts"
    fonts.mkdir(parents=True)
    for name in ("NotoSansSC.ttf", "NotoSerifSC.ttf", "OFL-notosanssc.txt", "OFL-notoserifsc.txt", "sources.json"):
        (fonts / name).write_bytes(b"synthetic fixture")
    film = silent_film()
    film.sources[0].sha256 = sha256(SOURCE_BYTES).hexdigest()
    refs = [ref for unit in film.units for ref in unit.source_refs]
    refs.extend(ref for entity in film.entities for ref in entity.source_refs)
    for ref in refs:
        ref.sha256 = film.sources[0].sha256
        ref.start_offset, ref.end_offset = 1, 3
    (root / "film.json").write_text(film.model_dump_json(by_alias=True), encoding="utf-8")
    return root
