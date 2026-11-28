from pathlib import Path

import pytest

from speech_fixtures import speech_wav


def test_import_without_film_is_audio_ready(tmp_path: Path, monkeypatch):
    from vkf.audio import speech
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.task_models import SpeechOptions, SpeechTaskRequest, SpokenPhrase

    def forbidden(*args, **kwargs):
        raise AssertionError("Offline import must not read configuration")

    monkeypatch.setattr(speech, "load_audio_config", forbidden)
    request = SpeechTaskRequest(request_id="intro", language="zh-CN",
                                phrases=[SpokenPhrase(id="opening", speech_text="两个圆片")])
    wav = speech_wav(tmp_path / "external.wav")
    task = tmp_path / "task"
    report = speech.prepare_speech(task, request, SpeechOptions(audio_file=wav, config_path=tmp_path / "missing.json"))
    assert report.audio_ready and not report.timing_ready
    assert report.candidate_id is not None
    candidate = read_speech_candidate(task, report.candidate_id)
    assert candidate.result.audio.total_samples == 3210
    assert not (task / "film.json").exists()
    assert "draftHash" not in candidate.model_dump(by_alias=True)


def spoken(id="intro", phrases=(("a", "甲\n乙"),)):
    from vkf.audio.task_models import SpeechTaskRequest, SpokenPhrase

    return SpeechTaskRequest(request_id=id, language="zh-CN", phrases=[
        SpokenPhrase(id=name, speech_text=text) for name, text in phrases
    ])


def test_alignment_failure_keeps_audio(tmp_path):
    from speech_fixtures import speech_config
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions

    config, _, _ = speech_config(tmp_path)
    task = tmp_path / "task"
    wav = speech_wav(tmp_path / "original.wav")
    first = prepare_speech(task, spoken(), SpeechOptions(audio_file=wav, aligner_id="broken-align", config_path=config))
    assert first.audio_ready and not first.timing_ready
    assert first.jobs[-1].state == "unknown"
    prepared = read_speech_candidate(task, first.candidate_id)
    second = prepare_speech(task, spoken("next", (("one", "甲"), ("two", "乙"))),
                            SpeechOptions(candidate_id=first.candidate_id, aligner_id="fixture-align",
                                          config_path=config))
    assert second.audio_ready and second.timing_ready
    final = read_speech_candidate(task, second.candidate_id)
    assert final.result.audio == prepared.result.audio
    assert final.job_ids[0] == prepared.job_ids[0]
    assert [item.phrase_id for item in final.result.anchors.items] == ["one", "two"]


def test_generation_reuses_audio_for_new_request_ids(tmp_path, capsys):
    from speech_fixtures import speech_config
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions

    config, preset, log = speech_config(tmp_path, record=True)
    task = tmp_path / "task"
    options = SpeechOptions(preset_path=preset, aligner_id="fixture-align", config_path=config)
    first = prepare_speech(task, spoken(), options)
    second = prepare_speech(task, spoken("again", (("other", "甲\n乙"),)), options)
    assert log.read_text() == "synthesize\n"
    candidates = [read_speech_candidate(task, report.candidate_id) for report in (first, second)]
    left, right = (item.result for item in candidates)
    assert left.audio == right.audio and left.anchors != right.anchors
    assert all(b"SENTINEL_ONLY_FOR_TEST" not in path.read_bytes() for path in task.rglob("*") if path.is_file())
    captured = capsys.readouterr()
    assert "SENTINEL_ONLY_FOR_TEST" not in captured.out + captured.err


@pytest.mark.parametrize("mode", ["missing-timing", "empty-timing"])
def test_adapter_unavailable_timing_preserves_generated_candidate(tmp_path, mode):
    import json

    from speech_fixtures import speech_config
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions

    config, preset, log = speech_config(tmp_path, record=True)
    voice = json.loads(preset.read_bytes())
    voice["providerOptions"]["mode"] = mode
    preset.write_text(json.dumps(voice))
    task = tmp_path / "task"
    request = spoken()
    options = SpeechOptions(preset_path=preset, config_path=config)
    first = prepare_speech(task, request, options)
    assert first.audio_ready and not first.timing_ready
    assert [job.state for job in first.jobs] == ["succeeded"]
    assert "PROVIDER_TIMING_UNAVAILABLE" in {issue.code for issue in first.diagnostics}
    candidate = read_speech_candidate(task, first.candidate_id)
    assert all(not ref.path.endswith("/timing.json") for ref in candidate.files)
    assert prepare_speech(task, request, options).jobs == first.jobs

    aligned = prepare_speech(task, request, SpeechOptions(
        candidate_id=first.candidate_id, aligner_id="fixture-align", config_path=config,
    ))
    assert aligned.timing_ready
    assert read_speech_candidate(task, aligned.candidate_id).result.audio == candidate.result.audio
    assert log.read_text() == "synthesize\n"


def test_candidate_readiness_checks_actual_bytes(tmp_path):
    import pytest
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions
    from vkf.model.common import VkfError

    task = tmp_path / "task"
    result = prepare_speech(task, spoken(), SpeechOptions(audio_file=speech_wav(tmp_path / "audio.wav")))
    candidate = read_speech_candidate(task, result.candidate_id)
    (task / candidate.result.audio.path).write_bytes(b"invalid")
    for invalid in (result.candidate_id, "../candidate"):
        with pytest.raises(VkfError, match="AUDIO_CANDIDATE_INVALID"):
            read_speech_candidate(task, invalid)


def test_shared_root_unknown_blocks_regenerate(tmp_path):
    import pytest
    from vkf.audio.jobs import run_job
    from vkf.common.errors import error
    from vkf.common.locking import write_lock
    from vkf.model.common import VkfError

    calls = []

    def submit(directory):
        with write_lock(tmp_path):
            calls.append(directory)
        raise error("ADAPTER_UNKNOWN", directory, "Synthetic unknown response")

    first = run_job(tmp_path, "generate", "a" * 64, b"{}", submit)
    assert first.state == "unknown"
    for fresh in (False, True):
        assert run_job(tmp_path, "generate", "a" * 64, b"{}", submit, fresh=fresh) == first
    assert len(calls) == 1
    with pytest.raises(VkfError, match="AUDIO_RETRY_INVALID"):
        run_job(tmp_path, "generate", "b" * 64, b"{}", submit, retry=first.job_id)
    second = run_job(tmp_path, "generate", "a" * 64, b"{}", submit, retry=first.job_id)
    assert second.job_id != first.job_id and len(calls) == 2


def test_candidate_file_manifest_can_be_realigned_in_another_root(tmp_path):
    from shutil import copyfile

    from speech_fixtures import speech_config
    from vkf.audio.candidates import candidate_path, read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions

    task = tmp_path / "task"
    request = spoken()
    first = prepare_speech(task, request, SpeechOptions(audio_file=speech_wav(tmp_path / "original.wav")))
    candidate = read_speech_candidate(task, first.candidate_id)
    independent = tmp_path / "independent"
    relative = candidate_path(task, candidate.candidate_id).relative_to(task)
    for path in [relative, *(Path(ref.path) for ref in candidate.files)]:
        (independent / path).parent.mkdir(parents=True, exist_ok=True)
        copyfile(task / path, independent / path)
    config, _, _ = speech_config(tmp_path)
    second = prepare_speech(independent, request, SpeechOptions(
        candidate_id=candidate.candidate_id, aligner_id="fixture-align", config_path=config,
    ))
    assert second.timing_ready and second.jobs[0].job_id == first.jobs[0].job_id
    assert read_speech_candidate(independent, second.candidate_id).result.audio == candidate.result.audio


def test_moved_candidate_preserves_unknown_alignment(tmp_path):
    import json
    import shutil
    import sys

    import pytest

    from speech_fixtures import speech_config
    from vkf.audio.candidates import candidate_path, read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions
    from vkf.model.common import VkfError

    config, _, _ = speech_config(tmp_path)
    calls = tmp_path / "calls.txt"
    options = json.loads(config.read_bytes())
    options["audio"]["aligners"][1]["command"] = [
        sys.executable, "-c",
        f"from pathlib import Path; p = Path({str(calls)!r}); p.open('a').write('called\\n'); raise SystemExit(1)",
    ]
    config.write_text(json.dumps(options))
    root = tmp_path / "original"
    request = spoken()
    original = prepare_speech(root, request, SpeechOptions(audio_file=speech_wav(tmp_path / "input.wav"),
                                                           aligner_id="broken-align", config_path=config))
    unknown = original.jobs[-1]
    assert unknown.state == "unknown"
    candidate = read_speech_candidate(root, original.candidate_id)
    moved = tmp_path / "moved"
    for file in [candidate_path(root, original.candidate_id).relative_to(root), *map(Path, (ref.path for ref in candidate.files))]:
        (moved / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / file, moved / file)
    shutil.rmtree(root)
    retry = SpeechOptions(candidate_id=original.candidate_id, aligner_id="broken-align", config_path=config)
    reused = prepare_speech(moved, request, retry)
    assert reused.audio_ready and not reused.timing_ready and reused.jobs[-1].job_id == unknown.job_id
    assert calls.read_text() == "called\n"
    successful = prepare_speech(moved, request, retry.model_copy(update={"aligner_id": "fixture-align"}))
    assert successful.timing_ready
    latest = read_speech_candidate(moved, successful.candidate_id)
    moved_again = tmp_path / "moved-again"
    latest_path = candidate_path(moved, successful.candidate_id).relative_to(moved)
    for file in [latest_path, *(Path(ref.path) for ref in latest.files)]:
        (moved_again / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(moved / file, moved_again / file)
    still_unknown = prepare_speech(moved_again, request, retry.model_copy(
        update={"candidate_id": successful.candidate_id},
    ))
    assert still_unknown.jobs[-1].job_id == unknown.job_id
    assert calls.read_text() == "called\n"
    # Before the fix, candidate manifests carried the unknown job ID but omitted its record.
    candidate_file = candidate_path(moved, original.candidate_id)
    job_path = moved / f"audio/jobs/{unknown.job_id}/job.json"
    original_candidate_bytes, original_job_bytes = candidate_file.read_bytes(), job_path.read_bytes()
    older_candidate = candidate.model_copy(update={"files": [
        ref for ref in candidate.files if ref.path != f"audio/jobs/{unknown.job_id}/job.json"
    ]})
    job_path.unlink()
    candidate_file.write_text(older_candidate.model_dump_json(by_alias=True))
    with pytest.raises(VkfError, match="AUDIO_JOB_INVALID"):
        prepare_speech(moved, request, retry)
    assert calls.read_text() == "called\n"
    candidate_file.write_bytes(original_candidate_bytes)
    job_path.write_bytes(original_job_bytes)
    retried = prepare_speech(moved, request, retry.model_copy(update={"retry_unknown_job_id": unknown.job_id}))
    assert retried.jobs[-1].job_id != unknown.job_id
    assert calls.read_text() == "called\ncalled\n"


def _provider_with_timing(monkeypatch, *, raw_available=True):
    import json
    from hashlib import sha256

    from vkf.audio import speech
    from vkf.audio.models import GeneratedAudio

    calls = []

    def synthesize(adapter, request, *, output_dir):
        calls.append(request.request_id)
        audio = speech_wav(output_dir / "original.wav")
        raw = output_dir / "engine.json"
        raw_bytes = b'{"provider":"raw evidence"}'
        if raw_available:
            raw.write_bytes(raw_bytes)
        timing = output_dir / "timing.json"
        timing.write_text(json.dumps({
            "audioProtocolVersion": 1, "requestId": request.request_id,
            "audioSha256": sha256(audio.read_bytes()).hexdigest(), "text": request.text,
            "unit": "samples", "sampleRate": 48000, "tool": "fixture",
            "spans": [{"textStart": 0, "textEnd": len(request.text), "start": "0", "end": "3210"}],
            "rawEvidence": {"path": raw.name, "sha256": sha256(raw_bytes).hexdigest()},
        }))
        return GeneratedAudio(request_fingerprint=request.request_fingerprint, audio_path=audio,
                              timing_path=timing, provenance={})

    monkeypatch.setattr(speech, "synthesize", synthesize)
    return calls


def test_moved_candidate_keeps_provider_raw_timing_dependency(tmp_path, monkeypatch):
    import shutil

    import pytest

    from speech_fixtures import speech_config
    from vkf.audio.candidates import candidate_path, read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions
    from vkf.model.common import VkfError

    config, preset, _ = speech_config(tmp_path)
    calls = _provider_with_timing(monkeypatch)
    root, moved = tmp_path / "original", tmp_path / "moved"
    options = SpeechOptions(preset_path=preset, config_path=config)
    first = prepare_speech(root, spoken(phrases=(("p", "甲"),)), options)
    assert first.timing_ready
    candidate = read_speech_candidate(root, first.candidate_id)
    monkeypatch.chdir(tmp_path)
    assert read_speech_candidate(Path("original"), first.candidate_id) == candidate
    for prefix in ("/var", "/tmp"):
        canonical_prefix = Path(prefix).resolve()
        if canonical_prefix != Path(prefix) and root.is_relative_to(canonical_prefix):
            alias = Path(prefix) / root.relative_to(canonical_prefix)
            assert read_speech_candidate(alias, first.candidate_id) == candidate
    raw = Path(first.jobs[0].result.timing.path).with_name("engine.json")
    assert raw.as_posix() in {ref.path for ref in candidate.files}
    for file in [candidate_path(root, first.candidate_id).relative_to(root), *map(Path, (ref.path for ref in candidate.files))]:
        (moved / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / file, moved / file)
    shutil.rmtree(root)
    result = prepare_speech(moved, spoken(phrases=(("new-id", "甲"),)), options)
    assert result.timing_ready and len(calls) == 1
    original_file = candidate_path(moved, first.candidate_id)
    original_candidate_bytes = original_file.read_bytes()
    incomplete = candidate.model_copy(update={"files": [ref for ref in candidate.files if ref.path != raw.as_posix()]})
    original_file.write_text(incomplete.model_dump_json(by_alias=True))
    with pytest.raises(VkfError, match="AUDIO_CANDIDATE_INVALID"):
        read_speech_candidate(moved, first.candidate_id)
    original_file.write_bytes(original_candidate_bytes)
    (moved / raw).write_bytes(b"damaged")
    with pytest.raises(VkfError, match="AUDIO_CANDIDATE_INVALID"):
        read_speech_candidate(moved, first.candidate_id)


def test_missing_provider_raw_evidence_keeps_audio_for_explicit_alignment(tmp_path, monkeypatch):
    from speech_fixtures import speech_config
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions

    config, preset, _ = speech_config(tmp_path)
    calls = _provider_with_timing(monkeypatch, raw_available=False)
    task = tmp_path / "task"
    request = spoken(phrases=(("p", "甲"),))
    first = prepare_speech(task, request, SpeechOptions(preset_path=preset, config_path=config))
    assert first.audio_ready and not first.timing_ready
    assert any(issue.code == "PROVIDER_TIMING_UNAVAILABLE" for issue in first.diagnostics)
    original = read_speech_candidate(task, first.candidate_id)
    assert original.result.anchors is None
    aligned = prepare_speech(task, request, SpeechOptions(
        candidate_id=first.candidate_id, aligner_id="fixture-align", config_path=config,
    ))
    assert aligned.timing_ready and len(calls) == 1
    assert read_speech_candidate(task, aligned.candidate_id).result.audio == original.result.audio


def test_abandoned_job_is_stable_before_candidate_publication(tmp_path):
    import json
    import subprocess
    import sys

    from speech_fixtures import speech_config
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions

    task = tmp_path / "task"
    wav = speech_wav(tmp_path / "input.wav")
    config, _, _ = speech_config(tmp_path)
    request = spoken()
    original = prepare_speech(task, request, SpeechOptions(audio_file=wav))
    # Stop at the reserved alignment callback so no child adapter survives the killed owner.
    owner_code = """
import sys
import time
from pathlib import Path
from vkf.audio import speech
from vkf.audio.task_models import SpeechOptions, SpeechTaskRequest

def hold(*args, **kwargs):
    print('running', flush=True)
    time.sleep(30)

speech.align_audio = hold
speech.prepare_speech(Path(sys.argv[1]), SpeechTaskRequest.model_validate_json(sys.argv[4]),
                      SpeechOptions(candidate_id=sys.argv[2], aligner_id='broken-align', config_path=Path(sys.argv[3])))
"""
    # The subprocess waits in the alignment callback. The parent observes the running job.
    with subprocess.Popen([sys.executable, "-c", owner_code, str(task), original.candidate_id, str(config),
                           request.model_dump_json(by_alias=True)], stdout=subprocess.PIPE, text=True) as owner:
        try:
            assert owner.stdout.readline().strip() == "running"
            waiting = prepare_speech(task, request, SpeechOptions(
                candidate_id=original.candidate_id, aligner_id="broken-align", config_path=config,
            ))
            assert waiting.jobs[-1].state == "running"
        finally:
            owner.kill()
            owner.wait(timeout=5)
    job = waiting.jobs[-1]
    record = task / "audio/jobs" / job.job_id / "job.json"
    assert json.loads(record.read_bytes())["state"] == "running"
    ready = prepare_speech(task, request, SpeechOptions(
        candidate_id=waiting.candidate_id, aligner_id="fixture-align", config_path=config,
    ))
    assert ready.timing_ready and json.loads(record.read_bytes())["state"] == "unknown"
    candidate = read_speech_candidate(task, ready.candidate_id)
    reused = prepare_speech(task, request, SpeechOptions(
        candidate_id=ready.candidate_id, aligner_id="broken-align", config_path=config,
    ))
    assert reused.jobs[-1].job_id == job.job_id
    assert read_speech_candidate(task, ready.candidate_id) == candidate


def test_concurrently_completed_alignment_survives_candidate_move(tmp_path, monkeypatch):
    import json
    import shutil
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    import pytest

    from speech_fixtures import speech_config
    from vkf.audio import speech
    from vkf.audio.candidates import candidate_path, evidence_files, read_speech_candidate
    from vkf.audio.models import JobRecord
    from vkf.audio.task_models import SpeechOptions
    from vkf.model.common import VkfError

    config, _, _ = speech_config(tmp_path)
    settings = json.loads(config.read_bytes())
    first_aligner, second_aligner = settings["audio"]["aligners"]
    second_aligner["command"] = first_aligner["command"]
    config.write_text(json.dumps(settings))
    root, moved = tmp_path / "task", tmp_path / "moved"
    request = spoken()
    original = speech.prepare_speech(root, request, SpeechOptions(audio_file=speech_wav(tmp_path / "input.wav")))
    options = SpeechOptions(candidate_id=original.candidate_id, aligner_id=first_aligner["providerId"], config_path=config)
    started, release = Event(), Event()
    align_audio = speech.align_audio
    terminal_job_files = speech.terminal_job_files
    calls = []

    def controlled_align(project, aligner, *args, **kwargs):
        calls.append(aligner.provider_id)
        if aligner.provider_id == first_aligner["providerId"]:
            started.set()
            assert release.wait(10)
        return align_audio(project, aligner, *args, **kwargs)

    monkeypatch.setattr(speech, "align_audio", controlled_align)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(speech.prepare_speech, root, request, options)
        try:
            assert started.wait(10)
            waiting = speech.prepare_speech(root, request, options)
            assert waiting.jobs[-1].state == "running"
            old_id = waiting.jobs[-1].job_id

            def collect_after_first_finishes(project, jobs):
                if any(job.job_id == old_id and job.state == "running" for job in jobs):
                    release.set()
                    assert first.result(timeout=10).timing_ready
                return terminal_job_files(project, jobs)

            monkeypatch.setattr(speech, "terminal_job_files", collect_after_first_finishes)
            ready = speech.prepare_speech(root, request, options.model_copy(update={
                "candidate_id": waiting.candidate_id, "aligner_id": second_aligner["providerId"],
            }))
        finally:
            release.set()

    assert ready.timing_ready
    candidate = read_speech_candidate(root, ready.candidate_id)
    old_record = Path("audio/jobs") / old_id / "job.json"
    old_job = JobRecord.model_validate_json((root / old_record).read_bytes())
    assert old_job.state == "succeeded"
    historical = evidence_files(root, old_job.result.evidence.provenance)
    assert len(historical) > 1
    assert {ref.path for ref in historical} <= {ref.path for ref in candidate.files}
    relative = candidate_path(root, ready.candidate_id).relative_to(root)
    for file in [relative, *(Path(ref.path) for ref in candidate.files)]:
        (moved / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / file, moved / file)
    shutil.rmtree(root)

    # Even if the historical file is present, the manifest must declare it.
    missing = historical[-1]
    incomplete = candidate.model_copy(update={"files": [ref for ref in candidate.files if ref != missing]})
    path = moved / relative
    raw = path.read_bytes()
    path.write_text(incomplete.model_dump_json(by_alias=True))
    with pytest.raises(VkfError, match="AUDIO_CANDIDATE_INVALID"):
        read_speech_candidate(moved, ready.candidate_id)
    path.write_bytes(raw)
    assert read_speech_candidate(moved, ready.candidate_id) == candidate
    reused = speech.prepare_speech(moved, request, options.model_copy(update={"candidate_id": ready.candidate_id}))
    assert reused.timing_ready and reused.jobs[-1].job_id == old_id
    assert calls == [first_aligner["providerId"], second_aligner["providerId"]]
    (moved / missing.path).unlink()
    with pytest.raises(VkfError, match="AUDIO_CANDIDATE_INVALID"):
        read_speech_candidate(moved, ready.candidate_id)


@pytest.mark.parametrize("mode", ["provider-timing", "wrong-timing-request", "long-timing"])
def test_provider_timing_identity_and_bounds(tmp_path, mode):
    import json
    from speech_fixtures import speech_config
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions

    config, preset, log = speech_config(tmp_path, record=True)
    voice = json.loads(preset.read_bytes())
    voice["providerOptions"]["mode"] = mode
    preset.write_text(json.dumps(voice))
    task = tmp_path / "task"
    options = SpeechOptions(preset_path=preset, config_path=config)
    request = spoken("paragraph", (("p", "甲"),))
    original = prepare_speech(task, request, options)
    candidate = read_speech_candidate(task, original.candidate_id)
    assert original.audio_ready and candidate.result.audio.total_samples == 3210
    if mode == "provider-timing":
        assert original.timing_ready
        assert json.loads((task / candidate.result.anchors.provenance.path).read_bytes())["method"] == "provider"
        return

    assert not original.timing_ready and candidate.result.anchors is None
    assert "PROVIDER_TIMING_UNAVAILABLE" in {issue.code for issue in candidate.diagnostics}
    for fallback in (options.model_copy(update={"aligner_id": "fixture-align"}),
                     SpeechOptions(candidate_id=candidate.candidate_id, config_path=config, aligner_id="fixture-align")):
        aligned = prepare_speech(task, request, fallback)
        assert aligned.timing_ready
        ready = read_speech_candidate(task, aligned.candidate_id)
        assert ready.result.audio == candidate.result.audio
        assert "PROVIDER_TIMING_UNAVAILABLE" in {issue.code for issue in ready.diagnostics}
        assert json.loads((task / ready.result.anchors.provenance.path).read_bytes())["method"] == "forced"
    assert log.read_text() == "synthesize\n"


def test_replayed_provider_timing_cannot_reuse_provider_anchors(tmp_path):
    import json
    from speech_fixtures import speech_config
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions

    config, preset, _ = speech_config(tmp_path)
    voice = json.loads(preset.read_bytes())
    voice["providerOptions"]["mode"] = "replay-timing"
    preset.write_text(json.dumps(voice))
    task = tmp_path / "task"
    options = SpeechOptions(preset_path=preset, aligner_id="fixture-align", config_path=config)
    first = prepare_speech(task, spoken(), options)
    second = prepare_speech(task, spoken(), options.model_copy(update={"regenerate": True}))
    assert first.jobs[0].result.timing.sha256 == second.jobs[0].result.timing.sha256
    assert first.jobs[0].job_id != second.jobs[0].job_id
    assert first.jobs[-1].job_id != second.jobs[-1].job_id
    assert first.timing_ready and second.timing_ready
    for result, method in ((first, "provider"), (second, "forced")):
        candidate = read_speech_candidate(task, result.candidate_id)
        assert json.loads((task / candidate.result.anchors.provenance.path).read_bytes())["method"] == method
        assert ("PROVIDER_TIMING_UNAVAILABLE" in {d.code for d in result.diagnostics}) == (method == "forced")


def _external_evidence(tmp_path, source, dependency):
    import json
    from vkf.common.serialization import asset_ref

    path = tmp_path / "external" / "timing.json"
    raw = b"manually checked timing"
    dependency_path = path.parent / dependency
    dependency_path.parent.mkdir(parents=True)
    dependency_path.write_bytes(raw)
    path.write_text(json.dumps({
        "method": "manual", "tool": "fixture", "audioSha256": source.audio.sha256,
        "phraseContentSha256": source.phrase_content_sha256,
        "items": [{"phraseId": "a", "startSample": 0, "endSample": 3210}],
        "dependencies": [asset_ref(dependency, raw).model_dump(by_alias=True)],
    }))
    return path


@pytest.mark.parametrize("method", ["forced", "manual"])
def test_import_reuses_legacy_anchors_without_the_generating_job(tmp_path, monkeypatch, method):
    from speech_fixtures import speech_config
    from vkf.audio import speech
    from vkf.audio.alignment import publish_evidence, read_evidence
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.jobs import job_path, run_job
    from vkf.audio.task_models import SpeechOptions
    from vkf.common.serialization import asset_ref, canonical_json

    task = tmp_path / "voice"
    config, preset, log = speech_config(tmp_path, record=True)
    request = spoken()
    aligner = "fixture-align" if method == "forced" else None
    generated = speech.prepare_speech(task, request, SpeechOptions(
        preset_path=preset, aligner_id=aligner, config_path=config,
    ))
    source = generated.jobs[0]
    evidence_file = None
    if method == "manual":
        generated_result = read_speech_candidate(task, generated.candidate_id).result
        evidence_file = _external_evidence(tmp_path, generated_result, "vkf/generation.json")
        generated = speech.prepare_speech(task, request, SpeechOptions(
            candidate_id=generated.candidate_id, evidence_file=evidence_file,
        ))
    alignment = generated.jobs[-1]
    anchors = alignment.result.evidence
    path = task / anchors.provenance.path
    base = read_evidence(path)

    summary_bytes = canonical_json(source.result.provenance)
    summary_ref = asset_ref("vkf/generation.json", summary_bytes)

    def legacy_result(directory):
        # ca92a7b copied the producer's whole result into the align job,
        # replacing a manual dependency with the same path, if present.
        summary = directory / "generation.json"
        summary.write_bytes(summary_bytes)
        refs = [dep for dep in base.dependencies if dep.path != summary_ref.path]
        document = base.model_copy(update={"dependencies": [*refs, summary_ref]})
        dependencies = {dep.path: path.parent / dep.path for dep in base.dependencies}
        dependencies[summary_ref.path] = summary
        evidence = publish_evidence(task, source.result.audio, request.speech_request(),
                                    anchors.items, document, dependencies)
        return source.result.model_copy(update={"evidence": evidence})

    legacy = run_job(task, "align", alignment.request_key, (task / alignment.request.path).read_bytes(),
                     legacy_result, fresh=True)
    old_path = job_path(task, legacy.job_id) / "job.json"
    old_bytes = old_path.read_bytes()
    monkeypatch.setattr(speech, "align_audio", lambda *args, **kwargs: pytest.fail("Repeated forced alignment"))
    imported = speech.prepare_speech(task, request, SpeechOptions(
        audio_file=task / source.result.original.path, aligner_id=aligner, evidence_file=evidence_file, config_path=config,
    ))
    assert imported.audio_ready and imported.timing_ready
    candidate = read_speech_candidate(task, imported.candidate_id)
    assert candidate.result.audio == source.result.audio and candidate.result.anchors.items == anchors.items
    active = read_evidence(task / candidate.result.anchors.provenance.path)
    assert active.dependencies == base.dependencies
    assert summary_ref.sha256 not in {item.sha256 for item in candidate.files}
    assert source.result.original.path not in {item.path for item in candidate.files}
    assert old_path.read_bytes() == old_bytes
    assert log.read_text() == "synthesize\n"


@pytest.mark.parametrize("dependency", ["vkf", "vkf/generation.json"])
def test_external_evidence_conflicting_with_generation_summary_keeps_audio(tmp_path, dependency):
    from speech_fixtures import speech_config
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions

    config, preset, log = speech_config(tmp_path, record=True)
    task = tmp_path / "voice"
    request = spoken()
    first = prepare_speech(task, request, SpeechOptions(preset_path=preset, config_path=config))
    source = read_speech_candidate(task, first.candidate_id).result
    path = _external_evidence(tmp_path, source, dependency)
    report = prepare_speech(task, request, SpeechOptions(candidate_id=first.candidate_id, evidence_file=path))
    assert report.audio_ready and not report.timing_ready
    assert "ALIGNMENT_INVALID" in {issue.code for issue in report.diagnostics}
    candidate = read_speech_candidate(task, report.candidate_id)
    assert candidate.result.audio == source.audio and candidate.result.anchors is None
    assert (path.parent / dependency).read_bytes() == b"manually checked timing"
    assert log.read_text() == "synthesize\n"


@pytest.mark.parametrize("summary_version", ["current", "legacy", "another-job"])
def test_reimport_candidate_evidence_preserves_matching_generation_summary(tmp_path, summary_version):
    from speech_fixtures import speech_config
    from vkf.audio.alignment import publish_evidence, read_evidence
    from vkf.audio.candidates import read_speech_candidate
    from vkf.audio.speech import prepare_speech
    from vkf.audio.task_models import SpeechOptions
    from vkf.common.serialization import asset_ref, canonical_json

    config, preset, log = speech_config(tmp_path, record=True)
    task = tmp_path / "voice"
    request = spoken()
    first = prepare_speech(task, request, SpeechOptions(
        preset_path=preset, aligner_id="fixture-align", config_path=config,
    ))
    source = read_speech_candidate(task, first.candidate_id).result
    path = task / source.anchors.provenance.path
    expected_calls = "synthesize\n"
    if summary_version != "current":
        producer = first.jobs[0]
        if summary_version == "another-job":
            second = prepare_speech(task, request, SpeechOptions(
                preset_path=preset, aligner_id="fixture-align", config_path=config, regenerate=True,
            ))
            producer = second.jobs[0]
            expected_calls += "synthesize\n"
            assert first.jobs[0].result.provenance != producer.result.provenance
        document = read_evidence(path)
        dependencies = {ref.path: path.parent / ref.path for ref in document.dependencies}
        raw = canonical_json(producer.result.provenance)
        name = "vkf/generation.json"
        dependencies[name] = raw
        refs = [asset_ref(name, raw) if ref.path == name else ref for ref in document.dependencies]
        anchors = publish_evidence(task, source.audio, request.speech_request(), document.items,
                                   document.model_copy(update={"dependencies": refs}), dependencies)
        source = source.model_copy(update={"anchors": anchors})
        path = task / anchors.provenance.path
    summary = path.parent / "vkf/generation.json"
    original = summary.read_bytes()
    report = prepare_speech(task, request, SpeechOptions(candidate_id=first.candidate_id, evidence_file=path))
    assert report.audio_ready and report.timing_ready == (summary_version != "another-job")
    result = read_speech_candidate(task, report.candidate_id).result
    if summary_version == "another-job":
        assert result.audio == source.audio and result.anchors is None
        assert "ALIGNMENT_INVALID" in {issue.code for issue in report.diagnostics}
    else:
        assert result == source
    assert summary.read_bytes() == original
    assert log.read_text() == expected_calls
