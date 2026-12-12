# 静音工程示例

先按[公共环境](../../../docs/usage.md#安装与工程目录)准备工具。从仓库根目录执行[初始化并导入资料示例](project.md#来源)，在同一终端沿用刚创建的 `project`。本例用初始化的主题与来源标记试跑制作链路。创作新片时按[制作简报](creative-workflow.md#1-写制作简报)设置外观和来源标记。

下面从刚导入的工程生成候选 Film，引用冻结原文的一句话，并安排一镜、一段静音和一条画面文字。

```sh
draft_hash=$(uv run --locked --no-sync python - "$project" <<'PYCODE'
import hashlib
import json
import sys
from pathlib import Path

project = Path(sys.argv[1])
raw = (project / "film.json").read_bytes()
film = json.loads(raw)
source = film["sources"][0]
text = "左盒有两片，右盒为空。"
snapshot = (project / source["snapshotPath"]).read_bytes().decode("utf-8-sig")
start_offset = len(snapshot[:snapshot.index(text)].encode("utf-16-le")) // 2
ref = {
    "sourceId": source["id"], "sha256": source["sha256"], "heading": ["圆片演示"],
    "startOffset": start_offset, "endOffset": start_offset + len(text.encode("utf-16-le")) // 2,
}
start = {"kind": "segment", "segmentId": "silence", "edge": "start", "offsetFrames": 0}
end = {**start, "edge": "end"}
film["units"] = [{
    "id": "initial", "question": "圆片一开始在哪个盒子？", "prerequisites": [],
    "claim": text, "claimType": "source-fact", "sourceRefs": [ref], "example": "",
    "conditions": [], "visualEvidence": ["opening / caption 显示初始分布"], "used": True,
}]
film["segments"] = [{"kind": "silence", "id": "silence", "unitRefs": ["initial"], "durationFrames": 180}]
film["entities"] = [{
    "id": "caption", "type": "text", "semanticRole": "初始分布", "space": "screen", "layer": 0,
    "geometry": {"x": 160, "y": 300, "width": 1600, "height": 250, "scale": 1, "rotation": 0, "opacity": 1},
    "data": {"text": text, "fontSize": 78, "colorRole": "text"},
    "sourceRefs": [ref], "visible": {"start": start, "end": end},
}]
film["shots"] = [{
    "id": "opening", "unitRefs": ["initial"], "purpose": "读懂初始分布", "start": start, "end": end,
    "entityIds": ["caption"], "camera": {"x": 0, "y": 0, "zoom": 1}, "transitionFrames": 0,
    "enterIntent": "提出盒中分布问题", "exitIntent": "读清左盒两片、右盒为空", "observation": [],
}]
(project / "candidate.json").write_text(json.dumps(film, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(hashlib.sha256(raw).hexdigest())
PYCODE
)

uv run --locked --no-sync vkf save "$project" --from "$project/candidate.json" --expected "$draft_hash"
uv run --locked --no-sync vkf validate "$project"
uv run --locked --no-sync vkf storyboard "$project"
uv run --locked --no-sync vkf timeline "$project"
uv run --locked --no-sync vkf render "$project" --range 0:30 --draft
uv run --locked --no-sync vkf render "$project"
```

前一次渲染只试出首秒。用最后一次返回的 `videoPath` 和 `buildId` 交付 6 秒整片，核对范围为 `[0,180)`。静音段无需录音，独立字幕为空。检查实际范围与诊断见[视频制作](../../vibe-video/references/production.md)。
