from hashlib import sha256

from modular_fixtures import storyboard_data, write_result


def test_audience_excludes_author_answers(tmp_path):
    from vkf.authoring.export import export_authoring

    result = write_result(tmp_path / "task", storyboard_data())
    output = tmp_path / "views"
    export_authoring(result, output, audience_only=True)
    text = (output / "audience.md").read_text()
    assert "HIDDEN_RULE" not in text
    assert "屏幕上实际的一句话" in text
    assert "口播 · 用夹子固定展签" in text
    assert "字幕 · 夹住展签" in text
    assert "stage: storyboard" in text
    assert sha256(result.read_bytes()).hexdigest() in text

    data = storyboard_data()
    data["shots"][0]["screenContent"][0]["text"] = "只对可夹展板适用"
    write_result(result.parent, data)
    export_authoring(result, output, audience_only=True)
    assert "只对可夹展板适用" in (output / "audience.md").read_text()
