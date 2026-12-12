# 独立语音准备与试听

给定确切口播、短语 ID 与语言。使用已有录音时直接导入；只有确需生成或调用对齐器时读[命令配置](configuration.md)。音频导入依赖锁定的 Python、FFmpeg 和 FFprobe，见[公共环境](../../../docs/usage.md#安装与工程目录)。从仓库根目录执行独立命令，也可用同入口 `vkf speech`。

## 在普通目录准备语音

`python -m vkf.audio prepare` 接受任务目录和[口播请求](../../../src/vkf/audio/task_models.py)。指定请求 ID 和语言，从分镜按顺序提取每条短语的唯一 ID 和非空送读文本。

```json
{"requestId":"intro","language":"zh-CN","phrases":[{"id":"line1","speechText":"这里有两个圆片。"}]}
```

独立命令的路径参数相对命令工作目录解析，候选资源路径相对任务目录。生成用[语音预设与独立合成](#语音预设与独立合成)的 `--preset`，导入用 `--file`，复用本任务已有候选用 `--candidate`，三选一。

```sh
uv run --locked --no-sync python -m vkf.audio prepare "$task" --request "$request" --file "$recording"
```

需要补对齐时，将导入返回的 `candidateId` 设为 `id`。示例使用[本地对齐配置](configuration.md#本地对齐)中的 `mlx-qwen3`。使用其他对齐器时，将 `--aligner` 的值换成已配置的 `providerId`。

```sh
uv run --locked --no-sync python -m vkf.audio prepare "$task" --request "$request" --candidate "$id" --aligner mlx-qwen3
uv run --locked --no-sync python -m vkf.audio status "$task"
```

按返回的 `candidateId` [定位 WAV 并交付](#试听与交付)。请求对齐后即使命令退出码为 1，也先查 `audioReady` 和诊断。已取得的音频可以保留，补齐[时间证据](#时间证据)后再用新返回的候选 ID。仅重读候选时，使用原 `--request` 和 `--candidate`，省略对齐参数。作业结果未知时按[作业复用与重试](#作业复用与重试)处理。

## 迁移候选

磁盘索引和 `files` 均完整、重读通过且没有 `CANDIDATE_REPREPARE` 的候选可以原样迁移。若重读提示 `CANDIDATE_REPREPARE` 且当前锚点可核实，用候选的 `result.anchors.provenance.path` 在源任务找到证据文件，以 `--evidence` 重备并保留所选时间。按诊断恢复必要文件或作业记录，保持原路径和已记录的 SHA-256。若对齐来源有歧义，恢复所需作业记录后，显式选择时间证据。用户明确要求重新计算时间时使用 `--aligner`。兼容条件见[候选依赖闭包](../../../docs/implementation.md#73-生成去重unknown-与候选依赖闭包)。

以下示例中，`$task` 是源任务，`$request` 是口播请求，`$id` 是旧候选 ID，`$moved` 是待创建的迁移目录。将命令返回的新 `candidateId` 对应 JSON 和其中的 `files` 一起复制。

```sh
evidence=$(uv run --locked --no-sync python - "$task" "$id" <<'PY'
import json
from pathlib import Path
import sys

task = Path(sys.argv[1]).resolve()
index = task / "audio/results" / (sys.argv[2] + ".json")
candidate = json.loads(index.read_bytes())
print(task / candidate["result"]["anchors"]["provenance"]["path"])
PY
) &&
report=$(uv run --locked --no-sync python -m vkf.audio prepare "$task" \
  --request "$request" --candidate "$id" --evidence "$evidence") &&
uv run --locked --no-sync python - "$task" "$moved" "$report" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

task, moved = (Path(value).resolve() for value in sys.argv[1:3])
report = json.loads(sys.argv[3])
if not report["timingReady"]:
    raise SystemExit("候选缺少可采用的时间证据")
index = Path("audio/results") / (report["candidateId"] + ".json")
raw = (task / index).read_bytes()
moved.mkdir()
for ref in json.loads(raw)["files"]:
    relative = Path(ref["path"])
    source = (task / relative).resolve()
    if relative.is_absolute() or ".." in relative.parts or not source.is_relative_to(task):
        raise SystemExit(f"候选文件路径无效：{relative}")
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != ref["sha256"]:
        raise SystemExit(f"候选文件哈希不符：{relative}")
    target = moved / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
target = moved / index
target.parent.mkdir(parents=True, exist_ok=True)
target.write_bytes(raw)
print(report["candidateId"])
PY
```

用打印的候选 ID 在迁移目录重读，再按[影片旁白采用](film.md)从该目录绑定。原样迁移也复制同一个磁盘索引及其完整清单，保留其中登记的作业记录和原始时间证据。

## 时间证据

提供方未返回时间时，检查 `ALIGNMENT_REQUIRED`。提供的时间或其依赖无效时，`PROVIDER_TIMING_UNAVAILABLE` 可与补对齐成功同时出现。以最终候选的锚点判断时间是否可用，保留原诊断。

时间证据须来自实际音频。对齐越界时保留原始结果和诊断，运行时不会自动加尾静音或截断锚点。有效条件见[时间证据契约](../../../docs/implementation.md#speech)。

独立和工程准备命令均可用 `--aligner` 请求对齐。已有实测证据时，给 `--file` 或 `--candidate` 配 `--evidence <path>`，省略 `--aligner`。依赖相对于证据文件目录，格式见 [TimingResult 与 EvidenceDocument](../../../src/vkf/audio/models.py)。

## 作业复用与重试

用 `vkf speech status "$task"` 或 `vkf audio status "$project"` 查作业。进行中的作业等原结果。`unknown` 时先核对提交结果和可能的计费，获准重试后以原操作和参数指定 `--retry-unknown <jobId>`。若仅对齐结果未知，复用已取得的音频。`--regenerate` 仅用于明确要求重新生成的预设请求，无法绕过未知作业。

## 本地语音库

本地语音库默认位于用户主目录下的 `~/.data/voice-library/`，可供多个项目共用。用户指定了其他库时，使用指定目录。首次建库时运行 `mkdir -p ~/.data/voice-library`。已有 `index.html` 或 `catalog.json` 时，从中找试听和预设。没有合适预设时，按下节准备，或参考 [Qwen 公开预设](../../../audio-plugins/qwen3-tts/README.md#普通话示例预设)。

独立合成时，把选定的预设路径传给 `--preset`。为 Film 准备旁白时，先把预设复制到对应的内容工程，再按[影片旁白采用](film.md#工程内准备与绑定)使用工程内相对路径。

维护语音库时，按用户实际反馈保留认可的试听及完整预设，区分「非常好」「可保留」和「勉强可用」。统一用稳定编号或名称指到可试听文件。将库备份到用户指定的位置，只公开用户明确选定的样例。

## 语音预设与独立合成

把 [VoicePreset](../../../src/vkf/audio/models.py) 格式的 JSON 保存为 `voice.json`。下例用于 Qwen。按已选提供方填写 `providerId`、`model` 和 `voice`，`language` 与口播请求一致，`providerOptions` 只填写该 Adapter 支持的参数，无附加参数时保留 `{}`。

遇到容易误读的词或意群，按短语 ID 记下应当听出的意思、可能听成的意思，以及有助区分的读音、重音或停顿。先在保留定稿含义的前提下试展开缩写、改标点或重分句。涉及否定范围、数字、单位或说话者归属的含义变化，先交回编剧。保留原定稿、实际送读文本和生效的预设版本。按所选模型及 Adapter 实际支持的能力使用语气参数和专有注音。已有录音按同一读法意图定位试听。

```json
{
  "schemaVersion": 1,
  "providerId": "qwen3-api",
  "model": "qwen3-tts-flash",
  "voice": "Cherry",
  "language": "zh-CN",
  "providerOptions": {}
}
```

按[命令配置](configuration.md#配置语音命令)核对提供方及真实调用授权。从仓库根目录运行，`task` 为普通任务目录，`request` 指向[口播请求](#在普通目录准备语音)，`preset` 指向刚保存的预设。

```sh
uv run --locked --no-sync python -m vkf.audio prepare "$task" --request "$request" --preset "$preset"
```

需要用语气指令合成时，同一 Qwen Adapter 支持 `model: "qwen-audio-3.1-tts-flash"`。选择该模型支持的音色，在 `providerOptions` 填写 `{"instruction": "用普通话，像在向朋友解释一件事，句尾自然收住。"}`。参数和端点规则见 [Qwen Adapter](../../../audio-plugins/qwen3-tts/README.md)。复用已选音色时沿用其模型、音色 ID 和完整语气参数；这些字段参与生成键，修改后重新生成。导入已听过的 WAV 可直接复用原音频，再按实际需要补对齐。

## 定稿同步与录音复用

试读可分开保留不同口播和对应候选。选定的读法若改变 `speechText`，即使只是等义展开或标点变化，也交由[脚本](../../vibe-script/references/script.md#分镜与台词)同步到定稿。显示文案和短语身份仍合适时，保留 `displayText` 和短语 ID。

已有 Film 时，把定稿合并到当前 `film.json`。短语顺序、`id`、`displayText`、`speechText` 或 `critical` 改动都会使该段原有的[完整短语指纹](../../../src/vkf/audio/models.py)失效。按[工程保存规则](../../vibe-knowledge-flow/references/project.md#保存与核对-film)在同一次 CAS 保存中更新短语及其引用，省略该段失效的 `recording`，保留原 WAV、候选和其他段的绑定。

按候选所在目录选择复用方式：

- [独立候选](film.md#采用普通任务目录的候选)有有效锚点、语言和逐条 `speechText` 匹配时，按顺序映射短语 ID 后直接采用。只改字幕也能沿用原样本区间。
- [工程内候选](film.md#工程内准备与绑定)须目标段、语言、完整短语指纹和锚点都匹配才能直接绑定。仅指纹变了、实际送读文本仍相同时，可用 `--candidate` 复用原声。只有符合定稿的 WAV 时用 `--file` 导入。短语边界仍对应时，用 `--evidence` 提供针对新请求、可回溯到原测量的时间证据。边界有变时按实际录音重对齐。

用保存返回的草稿哈希绑定当前候选，再核对实际录音和编译出的字幕与时间。

## 试听与交付

技术稿试听时核对缩写、数字和机制，情境稿试听时核对接话和停顿。未选声时，优先用已获认可的预设试读约 15–30 秒的代表口播。比较候选时使用同一稿件和可播放的编号小样，只补仍不满意或缺少的方向。把「成熟干练」「沉稳悦耳」等偏好落实到自然的语速、停顿和音色，实际听句尾是否收得干净、有无反复吸气或额外儿化。已选声且已有调用授权时，按已授权范围继续。

核听一份指定录音时，直接播放原录音中的相关完整意群，按需要带上前后句。只有委托比较不同读法时，才用同稿、同音色、同播放条件的编号干声小样。首遍给听者音频和中性的自由复述问题，定稿、字幕、提供方、疑词和预期答案留在制作侧。收到并保存自由复述原话后，再揭示定稿，定位具体词及前后句，核对读音、增漏、数字、单位和自然度。没有实际听者时，交付核听材料并将听辨标为待验。

确认误读后优先重做受影响的完整意群。需要按段生成时只重做该段。候选带前后句试听，核对语义、音色、响度、语速和停顿。只改试听关注点时复用原候选。实际送读文本或参数变化时按生成键核对是否要重新生成，分句边界变化时重对齐。入片交接保留候选 ID、WAV、锚点和混音须保住的词或停顿。

只要指定录音的 WAV 时，导入并在 `audioReady` 后交付 WAV。根据报告的 `candidateId` 在任务根 `audio/results/<candidateId>.json` 查找候选，再按 `result.audio.path` 定位文件。分别记录音频可解码、`timingReady` 和实际试听的结果。用于视频时读[影片接入](film.md)，核对当前口播、实际音频和完整短语锚点。对齐失败时保留可试听音频与诊断。
