# LinguaDub

LinguaDub 是面向 Apple Silicon 的本地视频转写、翻译和中文配音流水线。v0.1 采用模块化单体架构，各模型阶段以独立进程运行，避免在 8GB 统一内存机器上并存。

## v0.1 Demo 状态

初版 Demo 已完成。英语和日语均已在 MacBook Air M1 8GB 上跑通转写、人工审校翻译、跨语言中文音色合成、CER 门控、时间轴对齐、字幕封装和 QC，最终任务状态为 `qc_passed`。当前 120 项自动化测试通过。

源码仓库只保存代码、测试和脱敏后的实测报告。视频、音频、模型、任务目录、评分私钥、数据库以及包含本机绝对路径的请求和日志均由 `.gitignore` 排除。换机开发步骤见 [`docs/DEVELOPMENT_HANDOFF.md`](docs/DEVELOPMENT_HANDOFF.md)。

本地界面完整操作说明见 [`docs/LOCAL_UI_GUIDE.md`](docs/LOCAL_UI_GUIDE.md)。

## 当前进度

- 项目骨架、任务状态机和 SQLite 索引
- `doctor` 本机环境诊断
- `init` 视频任务初始化
- `probe` 媒体轨道探测
- `extract` 48kHz 源音频与 16kHz ASR 音频提取
- `transcribe` whisper.cpp 英/日语转写、SRT/JSON 与规范化 JSONL
- `export-review` / `import-review` 转写与翻译人工审校
- `translate` 手工空白草稿或本机 OpenAI-compatible 自动翻译草稿；强制保留人工批准门
- 转写 TSV 中的多说话人标注，以及翻译阶段说话人锁定校验
- `select-voice` 带授权记录的 3–8 秒音色参考
- `synthesize` 逐句中文 TTS，支持系统回退和 Qwen 适配器
- `align` 安全语速倍率门控、逐句时间轴拼接和两遍响度归一
- `render` 独立 SRT、软字幕 MP4 和硬字幕 MP4
- `qc` 时长、响度、真峰值及五时间点抽帧检查
- Qwen 中文回转写 CER 门控及系统音色自动回退
- `resume`、`run --until`、`rerun --stage`、`clean --generated-only`
- JSON/Markdown 统一任务报告
- `status` 运行中阶段、分块进度、目录增长、内存、swap 和磁盘查询
- `ui` 仅限本机访问的任务看板、串行继续/取消、授权音色参考、审校 TSV 导入导出、配音后端/回退摘要和下一步提示
- `voice-eval-create` / `voice-eval-score` 离线匿名 A/B 盲评、响度对齐和独立解盲
- `translation-eval-create` / `translation-eval-score` 离线匿名翻译 A/B 评测、双语分项汇总和至少三人准入门
- 盲评 v2 五分锚点、设备/置信度/伪影记录、逐句最低分和评价者一致性检查
- 无需服务器的本地 `evaluate.html`：直接试听参考音/A/B、校验完整性并下载 TSV 评分表
- 盲评音频两遍 loudnorm，可按材料配置目标 LUFS，并对公开包扫描后端名和本机路径泄漏
- Qwen 最多三句一次加载的短进程批处理 worker
- Qwen 显式目标语言、固定种子和按源语言分流的 ICL / speaker-embedding 克隆
- Qwen 按句段说话人路由授权参考音，每个说话人独立分批、重试和回退
- 源字幕轨与底部硬字幕启发式检测，自动调整中文字幕边距
- 阶段资源快照：内存空闲率、swap、磁盘、RSS/MLX 峰值
- 长音频 5 分钟目标分块、句间静音边界、5 秒重叠上下文和跨块文本去重
- Whisper 分块原子检查点；取消后校验输入指纹并复用已完成块
- 可恢复任务取消，可终止运行中的 Whisper、Qwen 和 FFmpeg
- 可配置的 8GiB 磁盘保留线和 50GiB 单任务上限

## 开始使用

```bash
uv sync --extra dev
uv run linguadub doctor
uv run linguadub init /path/to/video.mp4 --language en
uv run linguadub probe <job-id>
uv run linguadub extract <job-id>
uv run linguadub transcribe <job-id>
uv run linguadub export-review <job-id> --stage transcript
uv run linguadub import-review <job-id> reviewed.tsv --stage transcript
uv run linguadub translate <job-id> --backend manual
uv run linguadub export-review <job-id> --stage translation
uv run linguadub import-review <job-id> translated.tsv --stage translation
uv run linguadub synthesize <job-id> --backend system
uv run linguadub align <job-id>
uv run linguadub render <job-id>
uv run linguadub qc <job-id>
uv run linguadub report <job-id>
uv run linguadub status <job-id>
uv run linguadub ui
uv run linguadub voice-eval-create spec.json evaluation-dir
uv run linguadub voice-eval-score evaluation-dir --scorecard evaluator-1.tsv
uv run linguadub translation-eval-create translation-spec.json translation-evaluation
uv run linguadub translation-eval-score translation-evaluation \
  --scorecard evaluator-1.tsv --scorecard evaluator-2.tsv --scorecard evaluator-3.tsv
```

`linguadub ui` 默认只监听 `127.0.0.1:8765`，启动时生成随机会话令牌并自动打开浏览器。界面可通过本机绝对路径创建英/日语任务，不复制源视频；可以查看任务、资源、阶段和产物，串行继续或取消，单独清除取消标记，下载/导入审校 TSV，配置并试听授权音色参考，以及按产物获取建议下一步。配音完成后会列出实际后端、Qwen 通过数、系统音色回退数、CER 和脱敏后的回退原因，不能只凭 `qc_passed` 判断全部句段均由 Qwen 生成。媒体支持 HTTP Range，但只允许源文件和任务目录内登记产物，拒绝任意路径及目录穿越；音色详情不返回本机绝对路径。界面拒绝 `0.0.0.0`、局域网地址和外部 Origin；模型与媒体仍由现有本地工作流执行。无图形环境可使用 `uv run linguadub ui --no-open`。

翻译评测包使用 1～5 分分别评价语义准确度、中文自然度、字幕简洁度和可配音性，并记录漏译、增译、数字、专有名词、语气、术语和长度问题。每条试验包含源语音及 A/B 中文音频，日语同时提供假名；音频统一为 24kHz 单声道、-20 LUFS。公开包只包含随机化后的 A/B，候选名称只保存在评测目录外层的 `private_key.json`；至少三名评价者完成全部试验后才给出候选准入结果。该结果只用于模型选型，不能自动批准任务译文。

公开的合成语音翻译评测页面：<https://little-hao.github.io/LinguaDub/translation-evaluation/>。页面不上传数据；完成后会在浏览器本地下载 TSV，请将评分表单独交回项目维护者。源语音由 Samantha/Kyoko 合成，中文 A/B 均由 Tingting 合成，只用于比较翻译听感和时长，不代表真人录音或跨语言音色克隆质量。

导出的审校 TSV 包含 `speaker` 列。应在转写审校阶段将各句标记为 `spk-01`、`spk-02` 等，再为每个标识调用一次 `select-voice --speaker <speaker>`。翻译审校不允许改变已批准的说话人，避免翻译文本意外切换音色路由。旧版不含 `speaker` 列的 TSV 仍可导入，并保留原有说话人。

外部工具可通过环境变量指定：

```bash
export LINGUADUB_FFMPEG=/path/to/ffmpeg
export LINGUADUB_FFPROBE=/path/to/ffprobe
export LINGUADUB_WHISPER=/path/to/whisper-cli
export LINGUADUB_WHISPER_MODEL=/path/to/ggml-small-q5_1.bin
export LINGUADUB_MLX_TTS=/path/to/mlx_audio.tts.generate
export LINGUADUB_TRANSLATION_BASE_URL=http://127.0.0.1:1234
export LINGUADUB_TRANSLATION_MODEL=/path/or/local-model-name
export LINGUADUB_TRANSLATION_TIMEOUT_SECONDS=120
export LINGUADUB_TRANSLATION_MAX_ATTEMPTS=2
export LINGUADUB_TRANSLATION_DISABLE_THINKING=false
export LINGUADUB_TRANSLATION_REFINE=false
export LINGUADUB_TRANSLATION_CHARS_PER_SECOND=4.2
export LINGUADUB_ASR_CHUNK_SECONDS=300
export LINGUADUB_ASR_CHUNK_OVERLAP_SECONDS=5
export LINGUADUB_MINIMUM_FREE_GIB=8
export LINGUADUB_MAXIMUM_JOB_GIB=50
```

自动翻译为可选能力，默认仍为 `manual`。`local-openai` 仅接受带显式端口的 `localhost`、`127.0.0.1` 或 `::1` 回环地址，不使用付费 API，也不上传文本。服务需提供 OpenAI-compatible `POST /v1/chat/completions`；若配置地址已以 `/v1` 结尾则不会重复拼接。生成结果只写入 `translation.draft.jsonl`，必须经 `export-review` / `import-review` 人工确认后，流水线才会进入配音。可用以下命令启用：

```bash
uv run linguadub translate <job-id> --backend local-openai
# 或让恢复流程在转写批准后自动生成草稿
uv run linguadub resume <job-id> --translation-backend local-openai
```

当前自动化测试使用本机模拟 HTTP 服务验证接口、失败重试、ID 完整性与人工批准门，不代表任何实际翻译模型的质量或 M1 性能结论。

Qwen3 等默认启用思考模式的模型可显式设置 `LINGUADUB_TRANSLATION_DISABLE_THINKING=true`。适配器会在用户消息末尾添加其官方软开关 `/no_think`；其他模型应保持默认 `false`，避免把模型特定控制词混入翻译输入。

实验性受控改写可设置 `LINGUADUB_TRANSLATION_REFINE=true`。首稿会独立保存，二次结果只有在修复明确重复词，或安全缩短超长字幕时才被采用。12句本机PoC只接受1处变化，收益不足以覆盖第二次模型调用，因此默认保持关闭。针对唯一变化的公开音频盲评页面：<https://little-hao.github.io/LinguaDub/translation-refinement-evaluation/>。详见 [`benchmarks/TRANSLATION_REFINEMENT_POC.md`](benchmarks/TRANSLATION_REFINEMENT_POC.md)。

`mlx-community/Qwen3-1.7B-4bit` 已在 M1 8GB 上完成 12 句英日到中文 PoC：英语 6 句耗时 7.26 秒，日语 6 句耗时 6.29 秒，服务生命周期最大 RSS 约 2.13GiB。译文整体可懂，但日语仍有量词和重复用词问题，因此只作为可选草稿模型，`manual` 继续为默认后端。详见 [`benchmarks/LOCAL_TRANSLATION_POC.md`](benchmarks/LOCAL_TRANSLATION_POC.md)。

请求 `--backend qwen` 时，英语参考使用 ICL，日语参考使用 speaker embedding；两者均显式生成中文，并逐句经过中文回转写 CER 门控。不通过的句子会自动改用系统中文音色。

基于本机客观 CER 和单人盲评，英语 PoC 使用 `temperature=0.5`、`top_p=0.8`、`top_k=20`；日语首轮保持模型默认参数，仅在 CER 为 0.15～0.30 时用同一组保守参数重试，并选择 CER 更低的音频。该策略仍需至少 3 名独立评价者复核，不能视为正式发布结论。

长任务可在另一个终端取消和恢复：

```bash
uv run linguadub cancel <job-id>
uv run linguadub resume <job-id> --clear-cancel
```

默认任务目录为项目内 `jobs/`。输入文件保持原位，只在任务清单中记录绝对路径和 SHA-256，不上传、不覆盖。

## 已验证基线

本地 UI 已使用 VCTK 英语和 JVS 日语授权短样本完成真实端到端验收。最终 Qwen 运行分别为：英语 CER 0.0000、合成 14.26 秒、MLX 峰值 4.49GiB；日语 CER 0.0400、合成 16.40 秒、MLX 峰值 4.28GiB，两者均无系统音色回退并通过封装 QC。日语对齐倍率达到下限 0.75，仍需人工复核节奏；本轮未给出新的音色相似度或自然度主观分数。完整过程和缓存误配回退记录见 [`benchmarks/LOCAL_UI_AUTHORIZED_ACCEPTANCE.md`](benchmarks/LOCAL_UI_AUTHORIZED_ACCEPTANCE.md)。

在 MacBook Air M1 8GB 上用 36.874 秒英语合成测试视频完成端到端回归：最终时长误差 7ms，响度 -16.0 LUFS，真峰值 -1.4 dBFS，自动 QC 通过。官方 VCTK 0.92 `p225` 授权参考音的三句中文 CER 为 0.3333、0.0667、0.0000；两句通过，一句逐句回退。

VCTK 授权样本三句生成耗时 16.13 秒，输出共 11.76 秒，MLX 峰值约 5.25GiB，swap 从 1,527.69MB 增至 3,583.94MB。英语克隆因此保留为受逐句 CER 门控的可选能力。

43.805 秒日语合成测试视频也已完成端到端回归：最终时长误差 5ms，响度 -16.0 LUFS，真峰值 -1.4 dBFS。官方 JVS 授权参考音的初始 ICL 路径三句 CER 为 0.7778、2.8000、0.9333；修正目标语言后仍失败。改用明确 `chinese` + speaker embedding 后，CER 为 0.0000、0.1333、0.0000，3/3 通过。

修复路径三句生成耗时 12.41 秒，输出共 9.28 秒，MLX 峰值约 4.00GiB，仍须 TTS 独占、串行、短进程。这解决了本组可懂度失败，但音色相似度/自然度还需盲评。

日语中间 CER 重试已用 JVS 授权参考音真实触发：3 句平均 CER 从 0.1953 降至 0.1137，9 句中 8 句最终使用 Qwen，1 句回退系统音色。详见 [`benchmarks/JAPANESE_CER_RETRY.md`](benchmarks/JAPANESE_CER_RETRY.md)。

双说话人路由已用两种本地合成授权音色完成实测：6 句全部通过，包含 1 句中间 CER 重试，MLX 峰值约 4.43GiB。详见 [`benchmarks/MULTI_SPEAKER_ROUTING.md`](benchmarks/MULTI_SPEAKER_ROUTING.md)。

三句 Qwen 批处理只加载一次模型，实测 22.86 秒，MLX 峰值约 5.21GiB。底部字幕检测在无字幕源视频上判定为 false，在已有硬字幕成品上判定为 true，并将 `MarginV` 从 24 自动提高到 108。

36.928 秒英语样本用 10 秒核心区强制走 4 块回归（正式默认为 300 秒）：重叠上下文和去重后无时间码重叠，处理 6.86 秒，峰值 RSS 约 447MiB，swap 为 0。

43.840 秒日语样本强制 5 秒目标块时，静音边界将其合并为 5 个完整句段块；转写覆盖至 43.836 秒，无时间码重叠。218.944 秒循环日语中途取消后实测复用 3 个检查点块，剩余 22 块成功继续。

30 分 38.848 秒 ASR 长负载使用正式默认 300 秒目标块，生成 7 个静音对齐块；处理 244.82 秒，约 7.51 倍实时，峰值 RSS 约 499MiB，swap 0。最终 231 段无重叠，末端差 9ms，任务目录 225MiB。

