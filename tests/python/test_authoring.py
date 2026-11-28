from modular_fixtures import storyboard_data, write_result


def test_authoring_rejects_unknown_context_and_stale_inputs(tmp_path):
    from vkf.authoring.validate import validate_authoring

    data = storyboard_data()
    root = tmp_path / "task"
    path = write_result(root, data)
    assert validate_authoring(path) == []
    data["shots"][0]["entityIds"].append("unknown")
    data["shots"][0]["start"]["segmentId"] = "missing"
    data["inputs"] = [{"path": "context.json", "sha256": "0" * 64}]
    path = write_result(root, data)
    (root / "context.json").write_text("{}")
    diagnostics = validate_authoring(path)
    assert any(item.path == "/inputs/0" for item in diagnostics)
    assert any(item.path == "/shots/0/start/segmentId" for item in diagnostics)
    assert any(item.path.startswith("/shots/0/entityIds") for item in diagnostics)
    assert not (root / "film.json").exists()


def test_authoring_rejects_omitted_reordered_and_duplicate_phrases(tmp_path):
    from vkf.authoring.validate import validate_authoring

    for phrases in ([], ["p", "p"], ["second", "p"]):
        data = storyboard_data()
        data["segments"][0]["phrases"].append({
            "id": "second", "displayText": "乙", "speechText": "乙", "critical": False,
        })
        data["shots"][0]["phraseRefs"] = phrases
        result = write_result(tmp_path, data)
        assert any("phraseRefs" in item.path for item in validate_authoring(result))


def test_authoring_input_must_be_in_delivery_files(tmp_path):
    from hashlib import sha256
    from shutil import copyfile

    from vkf.authoring.validate import validate_authoring

    upstream = tmp_path / "upstream.json"
    upstream.write_text('{"text":"上游解释"}')
    ref = {"path": upstream.name, "sha256": sha256(upstream.read_bytes()).hexdigest()}
    data = {"stage": "explanation", "inputs": [ref], "paragraphs": [{"id": "p", "unitRefs": [], "text": "解释"}]}
    path = write_result(tmp_path, data)
    assert any(item.path == "/inputs/0" for item in validate_authoring(path))
    path = write_result(tmp_path, data | {"files": [ref | {"sha256": "a" * 64}]})
    assert any(item.path == "/inputs/0" for item in validate_authoring(path))
    path = write_result(tmp_path, data | {"files": [ref]})
    assert validate_authoring(path) == []
    moved = tmp_path / "moved"
    moved.mkdir()
    copyfile(upstream, moved / upstream.name)
    copyfile(path, moved / path.name)
    assert validate_authoring(moved / path.name) == []


def test_context_script_checks_cross_shot_first_occurrence(tmp_path):
    import json
    from copy import deepcopy
    from hashlib import sha256

    import pytest

    from vkf.authoring.export import export_authoring
    from vkf.authoring.validate import validate_authoring
    from vkf.model.common import VkfError

    data = storyboard_data()
    segments = data.pop("segments")
    for id in ("second", "unused"):
        segments[0]["phrases"].append({"id": id, "displayText": id, "speechText": id, "critical": False})
    raw = json.dumps({"segments": segments}).encode()
    (tmp_path / "script.json").write_bytes(raw)
    ref = {"path": "script.json", "sha256": sha256(raw).hexdigest()}
    data.update(segments=[], context={"recordsRef": ref}, files=[ref], inputs=[ref])
    first = data["shots"][0]
    second = deepcopy(first)
    second["id"] = "next"
    data["shots"].append(second)
    first["phraseRefs"], second["phraseRefs"] = ["second"], ["p"]
    path = write_result(tmp_path, data)
    assert any(item.code == "AUTHORING_PHRASE_ORDER" for item in validate_authoring(path))
    with pytest.raises(VkfError, match="AUTHORING_PHRASE_ORDER"):
        export_authoring(path, tmp_path / "view", audience_only=True)
    first["phraseRefs"], second["phraseRefs"] = ["p"], ["p", "second"]
    path = write_result(tmp_path, data)
    assert validate_authoring(path) == []
