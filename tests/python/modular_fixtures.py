import json
from pathlib import Path


def write_result(root: Path, data: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    result = root / "result.json"
    base = {"schemaVersion": 1, "context": {}, "inputs": [], "sources": [], "files": [], "diagnostics": []}
    result.write_text(json.dumps(base | data, ensure_ascii=False))
    return result


def storyboard_data() -> dict:
    start = {"kind": "segment", "segmentId": "intro", "edge": "start", "offsetFrames": 0}
    return {
        "stage": "storyboard",
        "segments": [{"kind": "speech", "id": "intro", "unitRefs": [], "trailingHoldFrames": 0,
                      "phrases": [{"id": "p", "displayText": "夹住展签", "speechText": "用夹子固定展签", "critical": True}]}],
        "objects": [{"id": "card", "semanticRole": "label", "sourceRefs": []}],
        "shots": [{"id": "show", "unitRefs": [], "purpose": "HIDDEN_RULE", "start": start, "end": start | {"edge": "end"},
                   "entityIds": ["card"], "enterIntent": "HIDDEN_RULE", "exitIntent": "HIDDEN_RULE",
                   "screenContent": [{"entityId": "card", "text": "屏幕上实际的一句话", "description": "展签显示在板上"}],
                   "changes": [{"entityIds": ["card"], "before": "纸放在桌上", "after": "纸被夹住"}],
                   "observationIntent": ["HIDDEN_RULE"], "phraseRefs": ["p"]}],
    }
