# 背景音乐选择、资产与音乐床

按[公共环境](../../../docs/usage.md#安装与工程目录)准备所需工具。除生成示例录音的命令外，从仓库根目录运行 VKF。

在已有 Python 和锁定依赖的环境里，可用 `python -m vkf.music` 或 `uv run --locked --no-sync vkf music` 查询曲库、导入音乐和生成音乐床。独立入口无需 Film、Node、Chromium、旁白服务或私有配置。导入使用 FFmpeg 和 FFprobe，音乐床计算只使用 Python。完整短片继续按[视频制作](../../vibe-video/SKILL.md)准备视频工具链。

## 1. 查找候选

根据受众、用途和偏好，从曲库推荐 2–3 首。有稿件或粗剪时，选一个共同的片中窗口比较，注明起止及配乐在这里的任务，例如保住结论句的否定词，或留出观众判断的空档。沿用已有的片中时间和短语锚点，尚无时间轴时以原句或动作定位。只有简报和曲库时，按同一配乐任务比较候选，例如为面向初学者的解释留出清楚的人声空间。片中落点与人声实混留到有稿件和对应素材时核验。

- **逐首给出可复听的源选段。** 写明曲名、作者、实际录音的版本或文件及来源。录音可取得时，为同一配乐任务选段，给可播放的样音或入口及原录音内的起止时间。指出合适的乐句或事件和需避开的特点，有共同片中窗口时再说明大致落点。用实际听过的范围或源音频测量支撑判断，分别标明已检查和待与人声实混复核之处。源音频测量可帮助定位待听位置，听感须据实际试听。
- **只有目录时给初筛。** 说明逐首匹配依据，注明录音版本、源选段、试听或许可的缺项。可直接复听的选段用于比较，缺音频的候选待取得录音再核对。
- **逐首记录许可范围。** 据具体录音的许可依据，分别写明能否用于预定的成片，以及能否在便携工程包中分发原录音和转码音频。附条件与待核事项。

只需推荐时，交付上述比较和可得的试听材料，留给用户选择，到此停止。

按[默认配乐](../../vibe-knowledge-flow/references/creative-workflow.md#默认配乐与旁白)制作时，优先复用适合本片的已认可曲目。否则直接在当前合格候选中代选一首，混入待审视频，并附曲名、选择理由和试听入口。用户指定曲目或希望亲自试听选择时，按其要求执行。缺少可采用的曲目或许可依据时，说明缺项。先给画面时明确标为无配乐草稿。

采用前按实际选段核实以上两项权限，保存来源和许可证据。仅核清成片使用时，交接需注明便携工程分发尚无依据。如果许可证无法用当前支持的类型如实登记，保留许可和试听结论，停止导入。普通推荐任务由用户选择一首，或委托 Agent 从当前候选中代选。代选时说明理由，任务包含制作时继续制作。候选不可用时，已获组内代选授权可继续选该组的其他曲目。用户只指定了一首时，交回其余候选供选择或委托代选。普通推荐的候选全组不可用时，重新推荐并取得对新组的选择或代选授权。

曲库是本地 JSON，按稳定 ID 区分曲目。查询中的每个词都须出现在标题、作者或标签中，忽略大小写。空查询返回全部条目。目录中的标签、许可和旁白友好度是选曲线索，采用前核对具体录音、许可和实际听感。

```sh
mkdir -p /tmp/vkf-music-demo
cat > /tmp/vkf-music-demo/catalog.json <<'JSON'
{"schemaVersion":1,"tracks":[{"id":"synthetic","title":"合成示例","creator":"Fixture","sourceUrl":"https://example.com/track","licenseId":"CC0-1.0","licenseUrl":"https://example.com/license","tags":["示例"]}]}
JSON
uv run --locked --no-sync python -m vkf.music search --catalog /tmp/vkf-music-demo/catalog.json --query 示例
```

`--catalog` 优先。也可在 `~/.config/vibe_config/config` 的现有 JSON 对象中设置 `bgm.catalogPath`。相对路径以配置文件所在目录为基准，支持 `~`。将 `bgm` 合并到原对象，保留原有字段。只有查询读取此设置。

## 2. 导入和生成音乐床

以下命令创建合成测试素材和虚构的来源说明。实际采用时保存官方曲目、录音和许可的本地证据，`usageNotes` 记录在成片使用及在工程包分发文件的核查依据。曲目声明支持 CC0 1.0 和 CC BY 4.0。

```sh
cd /tmp/vkf-music-demo
ffmpeg -nostdin -v error -f lavfi -i 'sine=frequency=440:duration=2' -c:a pcm_s16le original.wav
printf '<p>Synthetic test only</p>\n' > evidence.html
cat > metadata.json <<'JSON'
{
  "schemaVersion": 1,
  "title": "合成示例",
  "creator": "Fixture",
  "sourceUrl": "https://example.com/track",
  "licenseId": "CC0-1.0",
  "licenseUrl": "https://example.com/license",
  "acquiredAt": "2026-11-11T10:00:00+08:00",
  "checkedAt": "2026-11-11T10:01:00+08:00",
  "checkedBy": "Fixture",
  "attribution": "合成示例 · Fixture",
  "usageNotes": "合成测试素材，用于示范成片与便携工程。",
  "evidenceFiles": ["evidence.html"]
}
JSON
```

从仓库根目录执行下面的命令。示例的输出目录 `out` 须尚不存在。

```sh
demo=/tmp/vkf-music-demo
uv run --locked --no-sync python -m vkf.music import \
  --file "$demo/original.wav" --metadata "$demo/metadata.json" --asset-root "$demo/assets" \
  > "$demo/music.json"

uv run --locked --no-sync python - "$demo" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
asset = json.loads((root / "music.json").read_bytes())
request = {
    "schemaVersion": 1,
    "totalSamples": 48000,
    "placements": [{
        "id": "bed", "music": asset, "startSample": 0, "endSample": 48000,
        "gainDb": -18, "fadeInSamples": 4800, "fadeOutSamples": 4800,
        "duckingDb": -8,
    }],
    "speechIntervals": [{"startSample": 12000, "endSample": 28800}],
    "range": {"startSample": 4800, "endSample": 43200},
}
(root / "request.json").write_text(json.dumps(request), encoding="utf-8")
PY

uv run --locked --no-sync python -m vkf.music render \
  --request "$demo/request.json" --asset-root "$demo/assets" --output "$demo/out"
```

`evidenceFiles` 相对于元数据文件所在目录。导入结果中的 `audio` 和 `provenance` 相对于 `--asset-root`，同一资产目录包含原文件、规范化 WAV、来源记录及证据子目录。内容哈希相同的导入可复用。音乐输出固定为 48 kHz、16-bit、双声道 PCM。单声道源等量复制到左右声道。

请求中的播放、源选段、旁白活动及输出区间都是半开样本区间。样本数按每声道计。`speechIntervals` 控制音乐降音量。`bgm.wav` 只含音乐床，最终旁白混音由短片工作流完成。`music-credits.md` 分别列出本段用曲和全部工程素材，`result.json` 记录音频与署名引用、实际用曲。`range` 只裁切输出，循环、淡化和旁白降音量沿整段样本时间计算。

Python 使用同一接口：

```python
from pathlib import Path
from vkf.music.catalog import load_catalog, search_catalog
from vkf.music.assets import import_music, inspect_music
from vkf.music.models import MusicRequest
from vkf.music.render import render_music

root = Path("/tmp/vkf-music-demo")
tracks = search_catalog(load_catalog(root / "catalog.json"), "示例")
asset = import_music(root / "original.wav", root / "metadata.json", root / "assets",
                     ffmpeg=Path("/opt/homebrew/bin/ffmpeg"), ffprobe=Path("/opt/homebrew/bin/ffprobe"))
verified = inspect_music(asset, root / "assets")
request = MusicRequest.model_validate_json((root / "request.json").read_bytes())
result = render_music(request, root / "assets", root / "api-out")
```

## 3. 采用到短片

按[素材接入](../../vibe-knowledge-flow/references/project.md#接入独立素材)迁入普通任务目录的资产，复用已核验的 WAV、原录音和许可证据。也可直接以工程内的 `music/` 作为导入根。

默认一首曲子贯穿全片和镜头切换，明确的情绪转折可另换曲。可先用无旁白+BGM 制作代表片段。检查音乐进入、讲话时的音量、恢复和退出，需要循环时试听接缝。只改音乐时复用已有旁白与时间证据。

1. 把工程内资产记录的 `audio` 放进 `tracks[].asset`，把 `provenance` 放进 `tracks[].licenseRef`。直接以 `music/` 为根导入时，在导入输出的两个 `path` 前加 `music/`。存证文件自身的内部路径和字节继续随资产目录携带。
2. 给轨道填写 `id`、`kind: "bgm"`、`start`、`end` 和 `gainDb`。起止用已有段落或短语 TimeRef。可选 `sourceStartSample`、`sourceEndSample`、`loop`、`loopCrossfadeFrames`、`fadeInFrames`、`fadeOutFrames`、`duckingDb`。例如整片首段从开始到结束的时间引用分别为 `{"kind":"segment","segmentId":"first","edge":"start","offsetFrames":0}` 和同对象的 `"edge":"end"`。旧的 BGM 占位记录须用导入结果补齐。
3. 按[保存 Film](../../vibe-knowledge-flow/references/project.md#保存与核对-film)采用轨道。用 `vkf timeline` 检查时间，按[视频制作](../../vibe-video/references/production.md#构建恢复与预览)渲染代表片段。音乐不能超出成片或与另一条 BGM 重叠。源不足时缩短范围或显式开启循环。削波错误可通过降低音乐增益后重渲处理。
4. 实际试听对应构建的 `mix.wav` 或 MP4。含音乐的构建使用立体声，即使当前片段正好没有音乐。怀疑音乐遮词时，对照同一词的干声和实际混音，沿编译时间轴记下短语、片中样本和相应源乐句。单个重拍撞词先试移音乐入点，整段编配繁忙先试同曲换段，持续偏响试调增益。循环突兀时分别查接缝、乐句重启和片尾截断。固定干声、画面和试听条件，每轮只改一个因素，复听原词、邻句、回升、接缝和片尾。
5. 定位源乐句使用规范化 48 kHz 音频的半开区间 `[sourceStartSample, sourceEndSample)`。独立 `bgm.wav` 可核对音乐床。Film 的自动降音量按整条旁白录音的排程区间计算，句内停顿仍在该区间内。需要逐字避让时先试选段或移动入点，现有控制仍不足时交回未解决的区间。将试听结果和未检查的窗口按[正式审阅](../../vibe-video/references/creative-review.md)绑定实际 WAV、短语和范围。
6. 三类审阅通过且许可允许分发全部音乐资源时，按[交付说明](../../vibe-video/references/delivery.md)导出。交付包括最终混音、冻结署名和全部音乐资源。仅局部出片时，署名中的用曲范围与工程素材范围分别列明。
