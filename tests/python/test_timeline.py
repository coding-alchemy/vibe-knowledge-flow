import json

import pytest

from vkf.model.common import MAX_SAFE_INTEGER, VkfError
from vkf.model.film import Film, SegmentTimeRef, parse_film
from vkf.themes import load_theme
from vkf.timeline.compile import compile_timeline, nearest_frame, visibility_frame

from factories import FIXTURES, film_data, silent_film


def test_rounding_and_silent_timeline():
    assert [nearest_frame(s) for s in [799, 800, 2400, -800]] == [0, 1, 2, 0]
    assert [visibility_frame(s) for s in [1, 1600, 1601]] == [1, 1, 2]
    timeline = compile_timeline(silent_film(), load_theme("warm-paper"))
    assert (timeline.fps, timeline.sample_rate, timeline.total_frames, timeline.total_samples) == (30, 48000, 60, 96000)
    assert timeline.cues == [] and timeline.sounds == []
    baseline = json.loads((FIXTURES / "baseline/timeline.json").read_bytes())
    assert timeline.model_dump(by_alias=True, mode="json") == baseline


def segment(edge="start", offset=0):
    return {"kind": "segment", "segmentId": "first", "edge": edge, "offsetFrames": offset}


@pytest.mark.parametrize("dependency,property_name", [
    ("parent", "rotation"), ("attachment", "x"), ("connector", "width"),
    ("parent", "width"),
])
def test_observation_dependency_chain(dependency, property_name):
    data = film_data("silent")
    data["segments"] = [dict(data["segments"][0], durationFrames=20)]
    shot = dict(data["shots"][0], end=segment("end"), entityIds=["group"])
    data["shots"] = [shot]
    shot["observation"] = [{"afterActionId": "observed", "before": segment(offset=16), "frames": 10}]
    group, child, _, target, *_ = data["entities"]
    data["entities"] = [group, child, target]
    for entity in data["entities"]:
        entity["visible"] = {"start": segment(), "end": segment("end")}
    if dependency == "attachment":
        child.pop("parentId")
        child["data"]["attachTo"] = "target"
        target["parentId"] = "group"
    if dependency == "connector":
        shot["entityIds"] = ["token"]
        child.pop("parentId")
        child.update(type="connector", data={"fromId": "group", "toId": "target"})
    action = data["actions"][0]
    data["actions"] = [
        dict(action, id="observed", entityId="token", property="opacity", start=segment(), durationFrames=1, **{"to": 1}),
        dict(action, id="dependency", entityId="target" if dependency == "connector" else "group",
             property=property_name, start=segment(offset=4), durationFrames=8),
    ]
    theme = load_theme("warm-paper")
    if (dependency, property_name) == ("parent", "width"):
        assert compile_timeline(parse_film(json.dumps(data).encode()), theme).total_frames == 20
        return
    with pytest.raises(VkfError) as error:
        compile_timeline(parse_film(json.dumps(data).encode()), theme)
    issue, = error.value.diagnostics
    assert (issue.code, issue.path, issue.ids, issue.deficit_frames) == (
        "OBSERVATION_CONFLICT", "/shots/observation", ["first", "first", "observed"], 6,
    )
    shot["observation"][0]["before"] = segment("end")
    timeline = compile_timeline(parse_film(json.dumps(data).encode()), theme)
    assert (timeline.actions[-1].end_frame, timeline.total_frames) == (12, 22)
    assert timeline.shots[-1].end_frame == 22


def test_observed_entity_must_belong_to_shot():
    data = film_data("silent")
    data["shots"][0]["entityIds"] = ["target"]
    data["actions"][0]["entityId"] = "token"
    with pytest.raises(VkfError) as error:
        compile_timeline(parse_film(json.dumps(data).encode()), load_theme("warm-paper"))
    issue, = error.value.diagnostics
    assert (issue.code, issue.ids) == ("OBSERVATION_VISIBILITY", ["opening", "token"])


@pytest.mark.parametrize("case", ["speech", "recording", "sfx", "action-sfx"])
def test_sound_is_rejected_before_timing(case):
    film = parse_film(json.dumps(film_data(case)).encode())
    film.shots[0].start = SegmentTimeRef(kind="segment", segment_id="missing", edge="start", offset_frames=0)
    with pytest.raises(VkfError) as error:
        compile_timeline(film, load_theme("warm-paper"))
    expected = {"speech": "ALIGNMENT_REQUIRED", "recording": "RECORDING_STALE"}.get(case, "AUDIO_FEATURE_NOT_IMPLEMENTED")
    assert {issue.code for issue in error.value.diagnostics} == {expected}


@pytest.mark.parametrize("ref", [
    segment("audioEnd"),
    {"kind": "phrase", "phraseId": "missing", "edge": "start", "offsetFrames": 0},
    segment(offset=-1), segment(offset=MAX_SAFE_INTEGER),
])
def test_invalid_compiled_time_reference(ref):
    data = film_data("silent")
    data["entities"][0]["visible"]["start"] = ref
    with pytest.raises(VkfError, match="INVALID_TIME_REFERENCE"):
        compile_timeline(Film.model_validate(data), load_theme("warm-paper"))


def test_duration_and_terminal_action_value():
    film = silent_film()
    film.actions[0] = film.actions[0].model_copy(update={"duration_frames": None})
    film.shots[0].observation = []
    action, = compile_timeline(film, load_theme("warm-paper")).actions
    assert (action.start_frame, action.end_frame, action.duration_frames, action.to) == (4, 16, 12, 305)


@pytest.mark.parametrize("case,code", [
    ("overlap", "ACTION_OVERLAP"),
    ("gap", "SHOT_RANGE"),
    ("transition-range", "TRANSITION_RANGE"),
    ("transition-visibility", "SHOT_VISIBILITY"),
    ("sample-overflow", "INVALID_DURATION"),
])
def test_compile_range_errors(case, code):
    data = film_data("silent")
    if case == "overlap":
        data["actions"].append(dict(data["actions"][0], id="overlap"))
    elif case == "gap":
        data["shots"][0]["end"] = segment(offset=29)
    elif case == "transition-range":
        opening = data["shots"][0]
        cut = segment(offset=10)
        data["shots"].insert(1, dict(opening, id="middle", start=cut, observation=[]))
        opening["end"] = cut
        data["shots"][-1]["transitionFrames"] = 21
    elif case == "transition-visibility":
        data["entities"][-1]["visible"]["start"] = segment(offset=25)
    elif case == "sample-overflow":
        data["segments"][0]["durationFrames"] = MAX_SAFE_INTEGER
    with pytest.raises(VkfError, match=code):
        compile_timeline(parse_film(json.dumps(data).encode()), load_theme("warm-paper"))
