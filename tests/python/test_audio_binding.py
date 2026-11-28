import json
import sys
from pathlib import Path

import pytest

from factories import film_data
from test_audio_adapter import FAKE
from vkf.audio.binding import bind_candidates
from vkf.audio.models import PrepareOptions
from vkf.audio.pipeline import prepare_audio
from vkf.build.models import canonical_json
from vkf.model.common import VkfError
from vkf.project.edit import read_draft


def audio_setup(project: Path, tmp_path: Path):
    film = film_data("speech")
    (project / "film.json").write_bytes(canonical_json(film))
    preset = project / "voice.json"
    preset.write_bytes(canonical_json({
        "schemaVersion": 1, "providerId": "example", "model": "model", "voice": "voice",
        "language": "zh-CN", "providerOptions": {},
    }))
    config = tmp_path / "audio.json"
    config.write_bytes(canonical_json({"adapters": [{
        "providerId": "example", "command": [sys.executable, str(FAKE)], "cwd": str(tmp_path),
        "timeoutSeconds": 5, "credentialEnv": [], "endpoint": "test",
    }]}))
    return film, config


def test_bind_preserves_other_segments(project, tmp_path):
    film, config = audio_setup(project, tmp_path)
    options = PrepareOptions(segment_ids=["first"], preset_path="voice.json", config_path=config)
    report = prepare_audio(project, options)
    row = report.items[0]
    assert row.state == "needs-alignment"
    assert row.candidate_id and row.listening_path
    assert (project / row.listening_path).is_file()
    assert prepare_audio(project, options).items[0].job_id == row.job_id
    film["projectId"] = "edited-elsewhere"
    changed = canonical_json(film)
    (project / "film.json").write_bytes(changed)
    with pytest.raises(VkfError, match="DRAFT_CONFLICT"):
        bind_candidates(project, [row.candidate_id], report.draft_hash)
    assert read_draft(project).bytes == changed
    with pytest.raises(VkfError, match="ALIGNMENT_REQUIRED"):
        bind_candidates(project, [row.candidate_id], read_draft(project).sha256)
