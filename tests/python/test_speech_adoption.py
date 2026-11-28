import json
import shutil

import pytest

from factories import make_audio_project
from vkf.audio.models import phrase_fingerprint
from vkf.audio.speech import prepare_speech
from vkf.audio.task_models import SpeechOptions, SpeechTaskRequest, SpokenPhrase
from vkf.model.common import VkfError
from vkf.project.edit import read_draft, save_draft


def adoption_case(tmp_path):
    project = make_audio_project(tmp_path / "project")
    draft = read_draft(project)
    film = json.loads(draft.bytes)
    segment = film["segments"][0]
    voice = segment.pop("recording")
    segment["phrases"][0]["displayText"] = "两片"
    draft = save_draft(project, draft.sha256, json.dumps(film).encode())
    request = SpeechTaskRequest(request_id="standalone", language="zh-CN",
                                phrases=[SpokenPhrase(id="outside", speech_text="两个圆片")])
    evidence = json.loads((project / voice["anchors"]["provenance"]["path"]).read_bytes())
    evidence["phraseContentSha256"] = phrase_fingerprint(request.speech_request().phrases)
    evidence["items"][0]["phraseId"] = "outside"
    evidence["dependencies"] = []
    path = tmp_path / "external-evidence.json"
    path.write_text(json.dumps(evidence))
    task = tmp_path / "voice"
    result = prepare_speech(task, request, SpeechOptions(audio_file=project / voice["audio"]["path"], evidence_file=path))
    assert result.timing_ready
    return project, draft, task, result.candidate_id, voice["audio"]["sha256"]


def test_adoption_remaps_evidence_without_generation(tmp_path, monkeypatch):
    from vkf.project.audio import adopt_speech
    from vkf.project.resources import narration_resources

    def forbidden(*args, **kwargs):
        raise AssertionError("Adoption must not generate or align")

    monkeypatch.setattr("vkf.audio.speech.synthesize", forbidden)
    monkeypatch.setattr("vkf.audio.speech.align_audio", forbidden)
    project, draft, task, id, audio_hash = adoption_case(tmp_path)
    adopted = adopt_speech(project, task, id, "first", {"outside": "spoken"}, draft.sha256)
    target = adopted.film.segments[0]
    binding = target.recording
    assert binding.audio.sha256 == audio_hash
    assert binding.phrase_content_sha256 == phrase_fingerprint(target.phrases)
    assert [(item.start_sample, item.end_sample) for item in binding.anchors.items] == [(800, 2401)]
    shutil.rmtree(task)
    (project / "audio/assets/narration.wav").unlink()
    narration_resources(project, binding)


def test_adoption_cas_preserves_peer_change(tmp_path):
    from vkf.project.audio import adopt_speech

    project, draft, task, id, _ = adoption_case(tmp_path)
    data = json.loads(draft.bytes)
    data["projectId"] = "peer"
    peer = save_draft(project, draft.sha256, json.dumps(data).encode())
    with pytest.raises(VkfError, match="DRAFT_CONFLICT"):
        adopt_speech(project, task, id, "first", {"outside": "spoken"}, draft.sha256)
    with pytest.raises(VkfError, match="RECORDING_STALE"):
        adopt_speech(project, task, id, "first", {"outside": "wrong"}, peer.sha256)
    assert read_draft(project).bytes == peer.bytes
    adopted = adopt_speech(project, task, id, "first", {"outside": "spoken"}, peer.sha256)
    assert adopted.film.project_id == "peer"


def test_legacy_and_standalone_share_jobs(tmp_path):
    from speech_fixtures import speech_config
    from vkf.audio.models import PrepareOptions
    from vkf.project.audio import prepare_audio

    project = make_audio_project(tmp_path / "project")
    config, preset, calls = speech_config(tmp_path, record=True)
    (project / "voice.json").write_bytes(preset.read_bytes())
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="outside", speech_text="两个圆片")])
    standalone = prepare_speech(project, request, SpeechOptions(preset_path=preset, config_path=config))
    legacy = prepare_audio(project, PrepareOptions(segment_ids=["first"], preset_path="voice.json", config_path=config))
    assert legacy.items[0].job_id == standalone.jobs[0].job_id
    assert calls.read_text() == "synthesize\n"


def test_legacy_batch_bind_is_atomic(tmp_path):
    from vkf.audio.models import PrepareOptions
    from vkf.project.audio import bind_candidates, prepare_audio

    project = make_audio_project(tmp_path / "project")
    draft = read_draft(project)
    recorded = draft.film.segments[0].recording
    prepared = prepare_audio(project, PrepareOptions(
        segment_ids=["first"], audio_file=project / recorded.audio.path,
        evidence_file=project / recorded.anchors.provenance.path,
    ))
    candidate = prepared.items[0].candidate_id
    assert prepared.items[0].state == "ready"
    # A historical local import may retain its audio and manual anchors without the import job.
    (project / "audio/jobs" / prepared.items[0].job_id / "job.json").unlink()
    with pytest.raises(VkfError, match="AUDIO_CANDIDATE_INVALID"):
        bind_candidates(project, [candidate, "0" * 32], draft.sha256)
    assert read_draft(project).bytes == draft.bytes
    adopted = bind_candidates(project, [candidate], draft.sha256)
    assert adopted.film.segments[0].recording.audio.sha256 == recorded.audio.sha256


@pytest.mark.parametrize("regenerate", [False, True], ids=["different-preset", "same-preset-regenerated"])
def test_cached_alignment_binds_current_generation(tmp_path, regenerate):
    from speech_fixtures import speech_config
    from vkf.audio.candidates import read_speech_candidate
    from vkf.project.audio import adopt_speech

    config, preset, calls = speech_config(tmp_path, record=True)
    task = tmp_path / "voice"
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="p", speech_text="两个圆片")])
    options = SpeechOptions(preset_path=preset, aligner_id="fixture-align", config_path=config)
    first = prepare_speech(task, request, options)
    if not regenerate:
        voice = json.loads(preset.read_bytes())
        voice["model"] = "second-model"
        preset.write_text(json.dumps(voice))
    second = prepare_speech(task, request, options.model_copy(update={"regenerate": regenerate}))
    original_job, current_job = first.jobs[0], second.jobs[0]
    assert original_job.job_id != current_job.job_id and calls.read_text() == "synthesize\nsynthesize\n"
    assert (original_job.request_key == current_job.request_key) is regenerate
    assert first.jobs[-1].job_id == second.jobs[-1].job_id
    old = read_speech_candidate(task, first.candidate_id)
    candidate = read_speech_candidate(task, second.candidate_id)
    assert old.result.audio == candidate.result.audio and old.result.anchors.items == candidate.result.anchors.items
    expected = {**current_job.result.provenance, "generationJobId": current_job.job_id}
    doc_path = task / candidate.result.anchors.provenance.path
    doc = json.loads(doc_path.read_bytes())
    summary, = [ref for ref in doc["dependencies"] if ref["path"] == "vkf/generation.json"]
    assert json.loads((doc_path.parent / summary["path"]).read_bytes()) == expected

    project = make_audio_project(tmp_path / "project")
    adopted = adopt_speech(project, task, candidate.candidate_id, "first", {"p": "spoken"}, read_draft(project).sha256)
    binding = adopted.film.segments[0].recording
    adopted_path = project / binding.anchors.provenance.path
    assert read_speech_candidate(adopted_path.parent / "source", candidate.candidate_id) == candidate
    adopted_doc = json.loads(adopted_path.read_bytes())
    adopted_summary, = [ref for ref in adopted_doc["dependencies"] if ref["path"].endswith("/vkf/generation.json")]
    assert adopted_summary["sha256"] == summary["sha256"]
    assert json.loads((adopted_path.parent / adopted_summary["path"]).read_bytes()) == expected


def test_old_candidate_with_replayed_provider_timing_remains_audio_only(tmp_path):
    from speech_fixtures import speech_config
    from vkf.audio.candidates import candidate_path, evidence_files, read_speech_candidate
    from vkf.common.serialization import model_bytes
    from vkf.project.audio import adopt_speech

    config, preset, _ = speech_config(tmp_path)
    voice = json.loads(preset.read_bytes())
    voice["providerOptions"]["mode"] = "replay-timing"
    preset.write_text(json.dumps(voice))
    task = tmp_path / "voice"
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="p", speech_text="两个圆片")])
    options = SpeechOptions(preset_path=preset, config_path=config)
    first = prepare_speech(task, request, options)
    second = prepare_speech(task, request, options.model_copy(update={"regenerate": True}))
    valid = read_speech_candidate(task, first.candidate_id)
    second_candidate = read_speech_candidate(task, second.candidate_id)
    # ca92a7b accepted the replayed timing for the second job and published these provider anchors.
    files = {ref.path: ref for ref in second_candidate.files}
    files.update((ref.path, ref) for ref in evidence_files(task, valid.result.anchors.provenance))
    legacy = second_candidate.model_copy(update={"result": valid.result, "files": list(files.values()), "diagnostics": []})
    index = candidate_path(task, legacy.candidate_id)
    index.write_bytes(model_bytes(legacy))
    before = {path: path.read_bytes() for path in [index, *(task / ref.path for ref in legacy.files)]}

    reused = prepare_speech(task, request, SpeechOptions(candidate_id=legacy.candidate_id))
    assert reused.audio_ready and not reused.timing_ready
    assert "PROVIDER_TIMING_UNAVAILABLE" in {issue.code for issue in reused.diagnostics}
    assert read_speech_candidate(task, legacy.candidate_id).result.audio == valid.result.audio
    project = make_audio_project(tmp_path / "project")
    draft = read_draft(project)
    with pytest.raises(VkfError, match="ALIGNMENT_REQUIRED"):
        adopt_speech(project, task, legacy.candidate_id, "first", {"p": "spoken"}, draft.sha256)
    assert read_draft(project).bytes == draft.bytes

    repaired = prepare_speech(task, request, SpeechOptions(candidate_id=legacy.candidate_id,
                                                           aligner_id="fixture-align", config_path=config))
    assert repaired.timing_ready and "PROVIDER_TIMING_UNAVAILABLE" in {issue.code for issue in repaired.diagnostics}
    current = read_speech_candidate(task, repaired.candidate_id)
    assert json.loads((task / current.result.anchors.provenance.path).read_bytes())["method"] == "forced"
    adopt_speech(project, task, current.candidate_id, "first", {"p": "spoken"}, draft.sha256)
    assert all(path.read_bytes() == raw for path, raw in before.items())


def test_project_candidate_bind_rejects_replayed_provider_timing(tmp_path):
    from speech_fixtures import speech_config
    from vkf.audio.models import PrepareOptions
    from vkf.common.serialization import model_bytes
    from vkf.project.audio import bind_candidates, candidate_path, prepare_audio, read_candidate

    config, preset, calls = speech_config(tmp_path, record=True)
    project = make_audio_project(tmp_path / "project")
    voice = json.loads(preset.read_bytes())
    voice["providerOptions"]["mode"] = "replay-timing"
    (project / "voice.json").write_text(json.dumps(voice))
    options = PrepareOptions(segment_ids=["first"], preset_path="voice.json", config_path=config)
    first = prepare_audio(project, options)
    second = prepare_audio(project, options.model_copy(update={"regenerate": True}))
    first_candidate = read_candidate(project, first.items[0].candidate_id)
    second_candidate = read_candidate(project, second.items[0].candidate_id)
    assert second_candidate.result.audio == first_candidate.result.audio
    # Older prepare reused the first provider result for the new generate job.
    legacy = second_candidate.model_copy(update={"result": first_candidate.result, "diagnostics": []})
    index = candidate_path(project, legacy.candidate_id)
    raw = model_bytes(legacy)
    index.write_bytes(raw)
    current = read_candidate(project, legacy.candidate_id)
    assert current.result.anchors is None
    assert "PROVIDER_TIMING_UNAVAILABLE" in [item.code for item in current.diagnostics]
    draft = read_draft(project)
    with pytest.raises(VkfError, match="ALIGNMENT_REQUIRED"):
        bind_candidates(project, [legacy.candidate_id], draft.sha256)
    assert read_draft(project).bytes == draft.bytes
    assert index.read_bytes() == raw
    job_file = project / "audio/jobs" / legacy.job_id / "job.json"
    job_bytes = job_file.read_bytes()
    job_file.unlink()
    with pytest.raises(VkfError, match="PROVIDER_TIMING_UNAVAILABLE"):
        bind_candidates(project, [legacy.candidate_id], draft.sha256)
    job_file.write_bytes(b"broken")
    with pytest.raises(VkfError, match="AUDIO_JOB_INVALID"):
        read_candidate(project, legacy.candidate_id)
    job_file.write_bytes(job_bytes)
    aligned = prepare_audio(project, PrepareOptions(
        segment_ids=["first"], candidate_id=legacy.candidate_id, config_path=config, aligner_id="fixture-align",
    ))
    binding = bind_candidates(project, [aligned.items[0].candidate_id], draft.sha256).film.segments[0].recording
    assert binding.audio == legacy.result.audio
    assert json.loads((project / binding.anchors.provenance.path).read_bytes())["method"] == "forced"
    assert calls.read_text() == "synthesize\nsynthesize\n"


def test_adoption_checks_legacy_generation_summary(tmp_path):
    from speech_fixtures import speech_config
    from vkf.audio.alignment import publish_evidence, read_evidence
    from vkf.audio.candidates import candidate_path, evidence_files, read_speech_candidate
    from vkf.common.serialization import asset_ref, canonical_json, model_bytes
    from vkf.project.audio import adopt_speech

    config, preset, _ = speech_config(tmp_path)
    task = tmp_path / "voice"
    project = make_audio_project(tmp_path / "project")
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="p", speech_text="两个圆片")])
    options = SpeechOptions(preset_path=preset, aligner_id="fixture-align", config_path=config)
    first = prepare_speech(task, request, options)
    voice = json.loads(preset.read_bytes())
    voice["model"] = "model-2"
    preset.write_text(json.dumps(voice))
    second = prepare_speech(task, request, options)
    old = read_speech_candidate(task, first.candidate_id)
    evidence_path = task / old.result.anchors.provenance.path
    document = read_evidence(evidence_path)
    summary = "vkf/generation.json"
    source = tmp_path / "legacy-generation.json"
    source.write_bytes(canonical_json(first.jobs[0].result.provenance))
    dependencies = {ref.path: evidence_path.parent / ref.path for ref in document.dependencies}
    dependencies[summary] = source
    refs = [ref for ref in document.dependencies if ref.path != summary] + [asset_ref(summary, source.read_bytes())]
    anchors = publish_evidence(task, old.result.audio, request.speech_request(), document.items,
                               document.model_copy(update={"dependencies": refs}), dependencies)
    # ca92a7b put the first job's summary inside the shared alignment outcome.
    for report in (first, second):
        candidate = read_speech_candidate(task, report.candidate_id)
        files = {ref.path: ref for ref in candidate.files}
        files.update((ref.path, ref) for ref in evidence_files(task, anchors.provenance))
        candidate = candidate.model_copy(update={"result": candidate.result.model_copy(update={"anchors": anchors}),
                                                 "files": list(files.values())})
        candidate_path(task, candidate.candidate_id).write_bytes(model_bytes(candidate))
    adopted = adopt_speech(project, task, first.candidate_id, "first", {"p": "spoken"}, read_draft(project).sha256)
    current = read_speech_candidate(task, second.candidate_id)
    assert current.result.audio == old.result.audio and current.result.anchors is None
    assert "ALIGNMENT_INVALID" in [issue.code for issue in current.diagnostics]
    with pytest.raises(VkfError, match="ALIGNMENT_REQUIRED"):
        adopt_speech(project, task, second.candidate_id, "first", {"p": "spoken"}, adopted.sha256)
    assert read_draft(project).bytes == adopted.bytes
    # Even without the generation record the saved preset still contradicts the old summary.
    record = f"audio/jobs/{second.jobs[0].job_id}/job.json"
    index = candidate_path(task, second.candidate_id)
    detached = json.loads(index.read_bytes())
    detached["files"] = [ref for ref in detached["files"] if ref["path"] != record]
    index.write_text(json.dumps(detached))
    with pytest.raises(VkfError, match="ALIGNMENT_INVALID"):
        adopt_speech(project, task, second.candidate_id, "first", {"p": "spoken"}, adopted.sha256)


def test_explicit_project_evidence_ignores_unrelated_legacy_alignment(tmp_path):
    from speech_fixtures import speech_config
    from vkf.audio.alignment import read_evidence
    from vkf.audio.jobs import run_job
    from vkf.audio.models import AudioJobResult, PrepareOptions
    from vkf.common.serialization import canonical_json, model_bytes
    from vkf.project.audio import bind_candidates, candidate_path, prepare_audio, read_candidate

    config, preset, _ = speech_config(tmp_path)
    old_project = make_audio_project(tmp_path / "with-history")
    clean_project = make_audio_project(tmp_path / "without-history")
    (old_project / "voice.json").write_bytes(preset.read_bytes())
    generated = prepare_audio(old_project, PrepareOptions(segment_ids=["first"], preset_path="voice.json",
                                                          config_path=config, aligner_id="fixture-align"))
    source = read_candidate(old_project, generated.items[0].candidate_id).result
    evidence = old_project / source.anchors.provenance.path
    wav = old_project / source.audio.path
    # Old align jobs bundled the generation summary alongside these same anchors.
    summary = json.loads((evidence.parent / "vkf/generation.json").read_bytes())
    snapshot = canonical_json({"evidenceSha256": None})
    inherited = run_job(old_project, "align", "a" * 64, snapshot,
                        lambda _: AudioJobResult(audio=source.audio, evidence=source.anchors, provenance=summary))
    bindings = []
    for project in (old_project, clean_project):
        imported = prepare_audio(project, PrepareOptions(segment_ids=["first"], audio_file=wav, evidence_file=evidence))
        row = imported.items[0]
        assert row.state == "ready"
        candidate = read_candidate(project, row.candidate_id)
        assert candidate.result.anchors == source.anchors
        draft = read_draft(project)
        if project == old_project:
            # A pre-upgrade import that actually inherited those anchors has no selected alignment reference.
            old = candidate.model_copy(update={"candidate_id": "b" * 32})
            del old.alignment_job_id
            candidate_path(project, old.candidate_id).write_bytes(model_bytes(old))
            record = project / "audio/jobs" / old.job_id / "job.json"
            for missing in ("none", "record", "directory"):
                if missing == "record":
                    record.rename(record.with_suffix(".saved"))
                elif missing == "directory":
                    record.parent.rename(tmp_path / "detached-import")
                    assert (project / "audio/jobs" / inherited.job_id / "job.json").is_file()
                reread = read_candidate(project, old.candidate_id)
                assert reread.result.audio == candidate.result.audio and reread.result.anchors is None
                with pytest.raises(VkfError, match="ALIGNMENT_INVALID"):
                    bind_candidates(project, [old.candidate_id], draft.sha256)
                assert read_draft(project).bytes == draft.bytes
        binding = bind_candidates(project, [row.candidate_id], draft.sha256).film.segments[0].recording
        active = read_evidence(project / binding.anchors.provenance.path)
        bindings.append((binding.audio.sha256, active.items, active.dependencies))
    assert bindings[0] == bindings[1]


def test_import_reuses_alignment_without_copying_another_original(tmp_path, monkeypatch):
    import struct
    from hashlib import sha256

    from speech_fixtures import speech_config, speech_wav
    from vkf.audio import speech
    from vkf.audio.alignment import publish_evidence, read_evidence
    from vkf.audio.candidates import candidate_path, read_speech_candidate
    from vkf.audio.jobs import job_path, run_job
    from vkf.common.serialization import asset_ref, model_bytes
    from vkf.project.audio import adopt_speech

    config, _, _ = speech_config(tmp_path)
    task = tmp_path / "voice"
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="spoken", speech_text="两个圆片")])
    pcm = speech_wav(tmp_path / "pcm.wav").read_bytes()
    wavs = [tmp_path / f"{label}.wav" for label in ("A", "B")]
    for wav in wavs:
        chunk = b"JUNK" + struct.pack("<I", 2) + (wav.stem + "!").encode()
        wav.write_bytes(pcm[:4] + struct.pack("<I", len(pcm) + len(chunk) - 8) + pcm[8:] + chunk)
    a_hash, b_hash = [sha256(wav.read_bytes()).hexdigest() for wav in wavs]
    options = SpeechOptions(audio_file=wavs[0], aligner_id="fixture-align", config_path=config)
    first = prepare_speech(task, request, options)
    source, align = first.jobs
    assert source.result.audio.sha256 not in (a_hash, b_hash)
    assert source.result.original.sha256 == a_hash
    legacy = run_job(task, "align", align.request_key, (task / align.request.path).read_bytes(),
                     lambda _: source.result.model_copy(update={"evidence": align.result.evidence}), fresh=True)
    historical = [candidate_path(task, first.candidate_id), job_path(task, legacy.job_id) / "job.json",
                  job_path(task, source.job_id) / "job.json"]
    before = [path.read_bytes() for path in historical]
    monkeypatch.setattr(speech, "align_audio", lambda *args, **kwargs: pytest.fail("Repeated alignment"))
    second = prepare_speech(task, request, options.model_copy(update={"audio_file": wavs[1]}))
    assert second.timing_ready
    selected = read_speech_candidate(task, second.candidate_id)
    original = read_speech_candidate(task, first.candidate_id)
    assert selected.result == original.result
    assert {ref.sha256 for ref in selected.files}.intersection({a_hash, b_hash}) == {b_hash}

    automatic = original.result.anchors
    assert [(item.start_sample, item.end_sample) for item in automatic.items] == [(0, 3210)]
    items = [automatic.items[0].model_copy(update={"start_sample": 240, "end_sample": 2900})]
    document = read_evidence(task / automatic.provenance.path).model_copy(update={
        "method": "manual", "items": items, "dependencies": [],
    })
    manual = publish_evidence(task, selected.result.audio, request.speech_request(), items, document, {})
    selected_report = prepare_speech(task, request, SpeechOptions(candidate_id=second.candidate_id,
                                                                  evidence_file=task / manual.provenance.path))
    selected = read_speech_candidate(task, selected_report.candidate_id)
    record = job_path(task, legacy.job_id) / "job.json"
    refs = {ref.path: ref for ref in selected.files}
    refs.update((ref.path, ref) for ref in (
        legacy.request, source.result.original, automatic.provenance,
        asset_ref(record.relative_to(task).as_posix(), record.read_bytes()),
    ))
    old_b = selected.model_copy(update={
        "candidate_id": "a" * 32,
        "job_ids": [selected.job_ids[0], legacy.job_id, selected.alignment_job_id],
        "files": list(refs.values()),
    })
    del old_b.alignment_job_id
    old_index = candidate_path(task, old_b.candidate_id)
    old_index.write_bytes(model_bytes(old_b))
    historical.append(old_index)
    before.append(old_index.read_bytes())
    direct = make_audio_project(tmp_path / "direct")
    bound = adopt_speech(direct, task, old_b.candidate_id, "first", {"spoken": "spoken"}, read_draft(direct).sha256)
    direct_evidence = direct / bound.film.segments[0].recording.anchors.provenance.path
    assert {ref.sha256 for ref in read_evidence(direct_evidence).dependencies}.intersection({a_hash, b_hash}) == {b_hash}
    original_record = job_path(task, selected.job_ids[0]) / "job.json"
    detached = original_record.with_suffix(".saved")
    original_record.rename(detached)
    draft = read_draft(direct)
    with pytest.raises(VkfError, match="ALIGNMENT_INVALID") as error:
        adopt_speech(direct, task, old_b.candidate_id, "first", {"spoken": "spoken"}, draft.sha256)
    assert any("--file" in issue.message for issue in error.value.diagnostics)
    assert read_draft(direct).bytes == draft.bytes
    detached.rename(original_record)
    obsolete = task / automatic.provenance.path
    obsolete.rename(obsolete.with_suffix(".saved"))
    assert read_speech_candidate(task, old_b.candidate_id).result.anchors == manual
    foreign = task / source.result.original.path
    foreign.rename(foreign.with_suffix(".saved"))
    reread = read_speech_candidate(task, old_b.candidate_id)
    assert reread.result.anchors == old_b.result.anchors
    assert "CANDIDATE_REPREPARE" in {issue.code for issue in reread.diagnostics}
    assert old_index.read_bytes() == before[-1]
    missing = task / second.jobs[0].result.original.path
    missing.rename(missing.with_suffix(".saved"))
    with pytest.raises(VkfError, match="RECORDING_INVALID") as error:
        adopt_speech(direct, task, old_b.candidate_id, "first", {"spoken": "spoken"}, draft.sha256)
    assert any(issue.path == missing.relative_to(task).as_posix() and b_hash in issue.message
               for issue in error.value.diagnostics)
    assert read_draft(direct).bytes == draft.bytes
    shutil.copyfile(wavs[1], missing)
    second = prepare_speech(task, request, SpeechOptions(candidate_id=old_b.candidate_id,
                                                         evidence_file=task / manual.provenance.path))
    assert second.timing_ready
    selected = read_speech_candidate(task, second.candidate_id)
    assert selected.result.anchors == manual
    assert {ref.sha256 for ref in selected.files}.intersection({a_hash, b_hash}) == {b_hash}
    moved = tmp_path / "moved"
    index = candidate_path(task, second.candidate_id).relative_to(task)
    for path in (index, *(ref.path for ref in selected.files)):
        destination = moved / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(task / path, destination)
    assert read_speech_candidate(moved, second.candidate_id) == selected
    assert [path.read_bytes() for path in historical] == before
    task.rename(tmp_path / "offline")
    project = make_audio_project(tmp_path / "project")
    bound = adopt_speech(project, moved, second.candidate_id, "first", {"spoken": "spoken"}, read_draft(project).sha256)
    recording = bound.film.segments[0].recording
    assert recording.audio.sha256 == selected.result.audio.sha256
    assert [(item.start_sample, item.end_sample) for item in recording.anchors.items] == [(240, 2900)]
    path = project / recording.anchors.provenance.path
    assert {ref.sha256 for ref in read_evidence(path).dependencies}.intersection({a_hash, b_hash}) == {b_hash}
    actual = {sha256(file.read_bytes()).hexdigest() for file in path.parent.rglob("*") if file.is_file()}
    assert actual.intersection({a_hash, b_hash}) == {b_hash}
    assert manual.provenance.sha256 in actual


@pytest.mark.parametrize("standalone", [False, True], ids=["project", "standalone"])
@pytest.mark.parametrize("missing_summary", [False, True], ids=["conflicting-summary", "missing-summary"])
def test_missing_generation_job_uses_selected_request_fingerprint(tmp_path, standalone, missing_summary):
    from speech_fixtures import speech_config
    from vkf.audio.alignment import publish_evidence, read_evidence
    from vkf.audio.candidates import candidate_path as speech_path, evidence_files, read_speech_candidate
    from vkf.audio.models import PrepareOptions
    from vkf.common.serialization import asset_ref, canonical_json, model_bytes
    from vkf.project.audio import adopt_speech, bind_candidates, candidate_path, prepare_audio, read_candidate

    config, preset, _ = speech_config(tmp_path)
    project = make_audio_project(tmp_path / "project")
    task = tmp_path / "voice" if standalone else project
    task.mkdir(exist_ok=True)
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="spoken", speech_text="两个圆片")])
    voice = json.loads(preset.read_bytes())
    rows = []
    for settings in (voice, {**voice, "providerOptions": {"mode": "different-option"}}):
        path = task / "voice.json"
        path.write_bytes(canonical_json(settings))
        if standalone:
            report = prepare_speech(task, request, SpeechOptions(preset_path=path, config_path=config,
                                                                 aligner_id="fixture-align"))
            rows.append((read_speech_candidate(task, report.candidate_id), report.jobs[0].job_id))
        else:
            report = prepare_audio(project, PrepareOptions(segment_ids=["first"], preset_path=path.name,
                                                           config_path=config, aligner_id="fixture-align"))
            row = report.items[0]
            rows.append((read_candidate(project, row.candidate_id), row.job_id))

    original, selected = (row[0] for row in rows)
    assert original.result.audio == selected.result.audio
    selected_request = selected.request.speech_request() if standalone else selected.request
    evidence = task / original.result.anchors.provenance.path
    document = read_evidence(evidence)
    summary_path = "vkf/generation.json"
    old_summary = json.loads((evidence.parent / summary_path).read_bytes())
    old_summary.pop("generationJobId")
    request_keys = [json.loads((task / "audio/jobs" / id / "request.json").read_bytes())["requestFingerprint"]
                    for _, id in rows]
    assert old_summary["generationKey"] == request_keys[0] != request_keys[1]
    raw = canonical_json(old_summary)
    refs = [ref for ref in document.dependencies if ref.path != summary_path]
    sources = {ref.path: evidence.parent / ref.path for ref in refs}
    sources[summary_path] = raw
    anchors = publish_evidence(task, original.result.audio, selected_request, document.items,
                               document.model_copy(update={"dependencies": [*refs, asset_ref(summary_path, raw)]}),
                               sources)
    missing = publish_evidence(task, original.result.audio, selected_request, document.items,
                               document.model_copy(update={"dependencies": refs}),
                               {ref.path: sources[ref.path] for ref in refs})
    read_candidate_file = read_speech_candidate if standalone else read_candidate
    draft = read_draft(project)
    for candidate, job_id in reversed(rows):
        active = missing if candidate == selected and missing_summary else anchors
        old = candidate.model_copy(update={"result": candidate.result.model_copy(update={"anchors": active})})
        record = task / "audio/jobs" / job_id / "job.json"
        if standalone:
            files = {ref.path: ref for ref in candidate.files}
            files.update((ref.path, ref) for ref in evidence_files(task, active.provenance))
            old = old.model_copy(update={"files": list(files.values())})
            index = speech_path(task, old.candidate_id)
        else:
            index = candidate_path(task, old.candidate_id)
        index.write_bytes(model_bytes(old))
        if candidate == selected:
            complete = read_candidate_file(task, candidate.candidate_id)
            assert complete.result.audio == candidate.result.audio and complete.result.anchors is None
        record.unlink()
        reloaded = read_candidate_file(task, candidate.candidate_id)
        assert reloaded.result.audio == candidate.result.audio
        if standalone:
            bind = lambda: adopt_speech(project, task, candidate.candidate_id, "first",
                                        {"spoken": "spoken"}, draft.sha256)
        else:
            bind = lambda: bind_candidates(project, [candidate.candidate_id], draft.sha256)
        if candidate == selected:
            assert reloaded.result.anchors is None
            reason, = [issue for issue in reloaded.diagnostics if issue.code == "ALIGNMENT_INVALID"]
            assert ("Missing vkf/generation.json" if missing_summary else "fingerprint") in reason.message
            assert reason.path == f"audio/jobs/{job_id}/request.json"
            with pytest.raises(VkfError, match="ALIGNMENT_INVALID"):
                bind()
            assert read_draft(project).bytes == draft.bytes
        else:
            assert reloaded.result.anchors == anchors
            assert bind().film.segments[0].recording.audio.sha256 == original.result.audio.sha256


def test_legacy_alignment_history_does_not_prove_the_selected_job(tmp_path):
    from speech_fixtures import speech_config
    from vkf.audio.candidates import candidate_path, read_speech_candidate
    from vkf.audio.jobs import run_job
    from vkf.audio.models import AudioJobResult
    from vkf.common.serialization import asset_ref, canonical_json, model_bytes
    from vkf.project.audio import adopt_speech

    task = tmp_path / "voice"
    config, preset, _ = speech_config(tmp_path)
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="spoken", speech_text="两个圆片")])
    generated = prepare_speech(task, request, SpeechOptions(preset_path=preset, aligner_id="fixture-align",
                                                            config_path=config))
    source = read_speech_candidate(task, generated.candidate_id)
    evidence = task / source.result.anchors.provenance.path
    imported = prepare_speech(task, request, SpeechOptions(audio_file=task / source.result.audio.path,
                                                           evidence_file=evidence))
    candidate = read_speech_candidate(task, imported.candidate_id)
    summary = json.loads((evidence.parent / "vkf/generation.json").read_bytes())
    inherited = run_job(task, "align", "a" * 64, canonical_json({"evidenceSha256": None}),
                        lambda _: AudioJobResult(audio=candidate.result.audio, evidence=candidate.result.anchors,
                                                 provenance=summary))
    record = task / "audio/jobs" / inherited.job_id / "job.json"
    files = [*candidate.files, inherited.request, asset_ref(record.relative_to(task).as_posix(), record.read_bytes())]
    project = make_audio_project(tmp_path / "project")
    draft = read_draft(project)
    # Both legacy indexes record the same history and evidence. Only the IDs differ.
    for candidate_id in ("b" * 32, "c" * 32):
        legacy = candidate.model_copy(update={"candidate_id": candidate_id, "files": files,
                                             "job_ids": [candidate.job_ids[0], inherited.job_id, candidate.job_ids[-1]]})
        del legacy.alignment_job_id
        candidate_path(task, candidate_id).write_bytes(model_bytes(legacy))
        read = read_speech_candidate(task, candidate_id)
        assert read.result.audio == candidate.result.audio and read.result.anchors is None
        with pytest.raises(VkfError, match="ALIGNMENT_INVALID") as error:
            adopt_speech(project, task, candidate_id, "first", {"spoken": "spoken"}, draft.sha256)
        assert any("Ambiguous alignment origin" in issue.message and "--evidence" in issue.message
                   for issue in error.value.diagnostics)
        assert read_draft(project).bytes == draft.bytes

    recovered = prepare_speech(task, request, SpeechOptions(candidate_id=candidate_id, evidence_file=evidence))
    assert recovered.timing_ready
    current = read_speech_candidate(task, recovered.candidate_id)
    assert current.job_ids[-1] == current.alignment_job_id == imported.jobs[-1].job_id
    forced = prepare_speech(task, request, SpeechOptions(candidate_id=recovered.candidate_id,
                                                         config_path=config, aligner_id="fixture-align"))
    reselected = prepare_speech(task, request, SpeechOptions(candidate_id=forced.candidate_id, evidence_file=evidence))
    active = read_speech_candidate(task, reselected.candidate_id)
    assert reselected.timing_ready and active.alignment_job_id == imported.jobs[-1].job_id
    assert active.job_ids[-1] == forced.jobs[-1].job_id != active.alignment_job_id
    adopted = adopt_speech(project, task, active.candidate_id, "first", {"spoken": "spoken"}, draft.sha256)
    assert adopted.film.segments[0].recording.audio.sha256 == source.result.audio.sha256


@pytest.mark.parametrize(("standalone", "selected_alignment"), [(False, True), (True, True), (True, False)],
                         ids=["project", "standalone", "legacy-standalone"])
def test_explicit_provider_evidence_keeps_foreign_timing_after_source_record_is_removed(tmp_path, standalone,
                                                                                      selected_alignment):
    from hashlib import sha256

    from speech_fixtures import speech_config
    from vkf.audio.alignment import read_evidence
    from vkf.audio.candidates import candidate_path, read_speech_candidate
    from vkf.audio.models import PrepareOptions
    from vkf.common.serialization import canonical_json, model_bytes
    from vkf.project.audio import adopt_speech, bind_candidates, prepare_audio, read_candidate

    config, preset, _ = speech_config(tmp_path)
    project = make_audio_project(tmp_path / "project")
    task = tmp_path / "voice" if standalone else project
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="spoken", speech_text="两个圆片")])
    if standalone:
        generated = prepare_speech(task, request, SpeechOptions(preset_path=preset, config_path=config,
                                                                aligner_id="fixture-align"))
        job_id = generated.jobs[0].job_id
        candidate = read_speech_candidate(task, generated.candidate_id)
    else:
        shutil.copyfile(preset, project / "voice.json")
        generated = prepare_audio(project, PrepareOptions(segment_ids=["first"], preset_path="voice.json",
                                                           config_path=config, aligner_id="fixture-align"))
        job_id = generated.items[0].job_id
        candidate = read_candidate(project, generated.items[0].candidate_id)
    evidence = json.loads((task / candidate.result.anchors.provenance.path).read_bytes())
    folder = tmp_path / "external"
    (folder / "raw").mkdir(parents=True)
    raw = b'{"foreignConvention": [0, 3210]}\n'
    (folder / "raw/timing.json").write_bytes(raw)
    raw_hash = sha256(raw).hexdigest()
    evidence.update(method="provider", dependencies=[{"path": "raw/timing.json", "sha256": raw_hash}])
    path = folder / "evidence.json"
    path.write_bytes(canonical_json(evidence))
    if standalone:
        explicit = prepare_speech(task, request, SpeechOptions(candidate_id=candidate.candidate_id, evidence_file=path))
        assert explicit.timing_ready
        if not selected_alignment:
            legacy = read_speech_candidate(task, explicit.candidate_id)
            assert explicit.jobs[-1].result.evidence.provenance != legacy.result.anchors.provenance
            del legacy.alignment_job_id
            candidate_path(task, explicit.candidate_id).write_bytes(model_bytes(legacy))
        read = lambda: read_speech_candidate(task, explicit.candidate_id)
        bind = lambda: adopt_speech(project, task, explicit.candidate_id, "first", {"spoken": "spoken"},
                                    read_draft(project).sha256)
    else:
        explicit = prepare_audio(project, PrepareOptions(segment_ids=["first"], candidate_id=candidate.candidate_id,
                                                          evidence_file=path))
        assert explicit.items[0].state == "ready"
        read = lambda: read_candidate(project, explicit.items[0].candidate_id)
        bind = lambda: bind_candidates(project, [explicit.items[0].candidate_id], read_draft(project).sha256)

    for detached in (False, True):
        if detached:
            record = task / "audio/jobs" / job_id / "job.json"
            record.rename(record.with_suffix(".saved"))
        reloaded = read()
        assert reloaded.result.anchors is not None
        active = bind().film.segments[0].recording
        doc = project / active.anchors.provenance.path
        refs = [item for item in read_evidence(doc).dependencies if item.sha256 == raw_hash]
        assert refs and all((doc.parent / ref.path).read_bytes() == raw for ref in refs)
    if not selected_alignment:
        record.with_suffix(".saved").rename(record)
        reformatted = path.with_name("formatted.json")
        reformatted.write_text(json.dumps(evidence, indent=2))
        duplicate = prepare_speech(task, request, SpeechOptions(candidate_id=explicit.candidate_id,
                                                               evidence_file=reformatted))
        legacy = read_speech_candidate(task, duplicate.candidate_id)
        assert legacy.result.anchors == read().result.anchors
        del legacy.alignment_job_id
        candidate_path(task, legacy.candidate_id).write_bytes(model_bytes(legacy))
        draft = read_draft(project)
        for detached in (True, False):
            if detached:
                record.rename(record.with_suffix(".saved"))
            else:
                record.with_suffix(".saved").rename(record)
            ambiguous = read_speech_candidate(task, legacy.candidate_id)
            assert ambiguous.result.audio == candidate.result.audio and ambiguous.result.anchors is None
            assert any("Ambiguous alignment origin" in issue.message for issue in ambiguous.diagnostics)
            with pytest.raises(VkfError, match="ALIGNMENT_INVALID"):
                adopt_speech(project, task, legacy.candidate_id, "first", {"spoken": "spoken"}, draft.sha256)
            assert read_draft(project).bytes == draft.bytes
        repaired = prepare_speech(task, request, SpeechOptions(candidate_id=legacy.candidate_id, evidence_file=path))
        assert repaired.timing_ready
        record.rename(record.with_suffix(".saved"))
        adopt_speech(project, task, repaired.candidate_id, "first", {"spoken": "spoken"}, draft.sha256)


def test_realigning_legacy_generation_keeps_only_its_own_original(tmp_path, monkeypatch):
    import struct
    from hashlib import sha256

    from speech_fixtures import speech_config
    from vkf.audio import speech
    from vkf.audio.alignment import read_evidence
    from vkf.audio.candidates import candidate_path, read_speech_candidate
    from vkf.audio.jobs import job_path, run_job
    from vkf.common.serialization import asset_ref, model_bytes
    from vkf.project.audio import adopt_speech

    config, preset, calls = speech_config(tmp_path, record=True)
    task = tmp_path / "voice"
    request = SpeechTaskRequest(request_id="outside", language="zh-CN",
                                phrases=[SpokenPhrase(id="spoken", speech_text="两个圆片")])
    options = SpeechOptions(preset_path=preset, aligner_id="fixture-align", config_path=config)
    generated = prepare_speech(task, request, options)
    source, alignment = generated.jobs
    audio = (task / source.result.original.path).read_bytes()
    chunk = b"JUNK" + struct.pack("<I", 2) + b"A!"
    external = tmp_path / "other.wav"
    external.write_bytes(audio[:4] + struct.pack("<I", len(audio) + len(chunk) - 8) + audio[8:] + chunk)
    imported = prepare_speech(task, request, options.model_copy(update={"preset_path": None, "audio_file": external}))
    other = imported.jobs[0].result
    assert other.audio == source.result.audio and other.original.sha256 != source.result.original.sha256
    legacy_align = run_job(task, "align", alignment.request_key, (task / alignment.request.path).read_bytes(),
                           lambda _: other.model_copy(update={"evidence": alignment.result.evidence}), fresh=True)
    record = job_path(task, legacy_align.job_id) / "job.json"
    generated_candidate = read_speech_candidate(task, generated.candidate_id)
    legacy = generated_candidate.model_copy(update={
        "candidate_id": "1" * 32,
        "job_ids": [source.job_id, legacy_align.job_id],
        "result": generated_candidate.result.model_copy(update={"anchors": alignment.result.evidence}),
        "files": [*generated_candidate.files, other.original, legacy_align.request,
                  asset_ref(record.relative_to(task).as_posix(), record.read_bytes())],
    })
    del legacy.alignment_job_id
    old_index = candidate_path(task, legacy.candidate_id)
    old_bytes = model_bytes(legacy)
    old_index.write_bytes(old_bytes)
    monkeypatch.setattr(speech, "align_audio", lambda *args, **kwargs: pytest.fail("Repeated alignment"))
    repaired = prepare_speech(task, request, SpeechOptions(candidate_id=legacy.candidate_id, aligner_id="fixture-align",
                                                           config_path=config))
    assert repaired.timing_ready and calls.read_text() == "synthesize\n"
    clean = read_speech_candidate(task, repaired.candidate_id)
    assert clean.result.anchors.items == alignment.result.evidence.items
    assert source.result.original in clean.files and other.original.sha256 not in {ref.sha256 for ref in clean.files}
    assert old_index.read_bytes() == old_bytes
    evidence_dir = (task / clean.result.anchors.provenance.path).parent
    assert json.loads((evidence_dir / "vkf/generation.json").read_bytes())["generationJobId"] == source.job_id

    moved = tmp_path / "moved"
    for relative in [candidate_path(task, repaired.candidate_id).relative_to(task), *(ref.path for ref in clean.files)]:
        destination = moved / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(task / relative, destination)
    task.rename(tmp_path / "offline")
    project = make_audio_project(tmp_path / "project")
    bound = adopt_speech(project, moved, clean.candidate_id, "first", {"spoken": "spoken"}, read_draft(project).sha256)
    path = project / bound.film.segments[0].recording.anchors.provenance.path
    dependencies = read_evidence(path).dependencies
    assert any(ref.path.endswith(source.result.original.path) and ref.sha256 == source.result.original.sha256
               for ref in dependencies)
    assert other.original.sha256 not in {ref.sha256 for ref in dependencies}
    assert other.original.sha256 not in {sha256(file.read_bytes()).hexdigest()
                                          for file in path.parent.rglob("*") if file.is_file()}
