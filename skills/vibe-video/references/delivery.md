# 正式交付与便携重渲

导出或选回时，从仓库根目录核对已完成的构建及其[创作审阅](creative-review.md)。有旧通过失效时先记录撤销，再按实查结果复审。已有便携包可直接按[在新目录重渲](#在新目录重渲)操作。

## 导出并核对交付

确认 `content`、`visual` 和 `av` 的最新通过记录均覆盖该构建的整个 `range`。`export` 按构建导出。要正式导出局部工程包时，选择版本和范围都匹配的区间构建。缺少匹配构建时，先核对输入，再用 [render --range](production.md#构建恢复与预览) 渲染所需区间，按新构建实查并记录。

```sh
uv run --locked --no-sync vkf export "$project" "$build_id"
```

从返回的 `exportDir` 打开交付包，核对 `manifest.json`、`quality.json`、MP4、SRT、`runtime.json` 和包内并列的 `project/` 与 `runtime/`。有声时核对最终 WAV，含背景音乐时另核 `music-credits.md` 及包内来源证据。已发布包保留导出时的审阅快照。

`export` 只在导出当前输入对应的非草稿整片时自动更新 `current-export.json`。只查历史交付时打开对应的 `exports/<buildId>/`。明确要切换交付指针时，保留原构建目录，运行 `uv run --locked --no-sync vkf select-export "$project" "$build_id"`。命令成功即切换指针，返回值 `current` 表示所选包是否为当前输入的非草稿整片。

对外分发便携包时，把[项目许可证](../../../LICENSE)与包并列交付。保留已发布目录和 ZIP 的原有字节。

## 在新目录重渲

隔离前确定要重渲的全局半开帧区间，覆盖约定的关键动作、转场和片尾。原构建 PNG 留在原工程的构建目录。把所选区间的原 PNG 或逐帧 SHA-256、原构建 ID、输入修订、全局帧号及所需媒体对照留在重渲环境以外，供重渲完成后比较。涉及音频时，按[对照口径](../../../docs/implementation.md#delivery)保留对应区间的原 PCM 或其哈希。

确认交付来源和 `runtime/launch.py` 可信后，将整个交付包复制到新的可写目录。按包内 README 和 `runtime.json` 准备匹配的平台、Python、Node、Chromium、FFmpeg 与 FFprobe。以下命令从交付副本的根目录开始，按包内锁文件准备依赖。

```sh
cd runtime
uv sync --locked --no-dev --no-install-project
npm ci
npm exec -- playwright install chromium
```

运行前通过外部环境切断对原工程、原素材、独立任务、原仓库、已安装 Skill、私有配置及外网的访问，保留 Chromium 所需的本机回环，并用访问探针记录隔离结果。在副本的 `runtime/` 目录运行以下命令，重渲全局帧 `[0,30)`。

```sh
.venv/bin/python -I launch.py --project ../project --range 0:30
```

省略 `--range` 重渲整片。重渲产生新的构建 ID，审阅以实际检查的新构建为准。

按 `重渲帧序号 = 全局帧 - 片段起始帧` 对照留存的原 PNG 或逐帧哈希。记录原交付与重渲构建的身份、实际区间、资源哈希及媒体差异。手头只有交付包时，按包内媒体和清单检查可重渲性、输出规格和资源完整性。逐帧一致性需要原构建的帧对照。
