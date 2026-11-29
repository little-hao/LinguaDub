# TransDub Studio 全离线源码 PoC

日期：2026-11-29  
设备：MacBook Air M1 (2020)，8GB 统一内存，macOS 15.7.7

## 结论

TransDub Studio 源码可以安装和运行测试，但官方分发缺少它所依赖的 F5 服务，不能按官方仓库单独完成音色克隆。补充部署官方 F5-TTS 后，英语→中文可懂度很好，日语→中文在本机性能和 CER 均不合格。

## 源码与安装

- TransDub Studio：提交 `1daec814c56d2e0e2cf2551a6ff2d9345a3a344a`，GPL-3.0。
- 官方 DMG：SHA256 `9ec71345b531da627a006085a0eec2e1005b3a4f9e0b89e58b049800d1425bfe`，与发布值一致。
- DMG 和源码均未包含启动器引用的 `f5-tts-service`、`start_service.sh` 或停止脚本。
- 官方 F5-TTS：标签 1.1.22，提交 `9c614e9657089213efc6a7421b30630be138a3f5`，MIT。

首次 `uv sync --frozen` 失败，因为 `pyproject.toml` 指向可变化的 `faster-whisper master.tar.gz`，锁文件预期 SHA256 为 `16903f…`，当前下载为 `cffd467…`。PoC 副本改为明确提交 `6cb639e70786aea42b9233006ae60eaf07190bdb` 后完成安装。

安装环境共 303 个包，`.venv` 约 3.1GB。`PySoundFile 0.9` 与 `soundfile 0.13.1` 同时覆盖同名模块，导致找不到 `libsndfile.dylib`；在隔离环境中重装相同版本 `soundfile 0.13.1` 后恢复。

## 源码测试

- 结果：558 通过、1 失败、2 警告。
- 墙钟：99.12 秒。
- 最大 RSS：571,899,904 bytes。
- 唯一失败：DeepSeek `max_tokens` 实现为 32768，测试期望 16384；与本次 F5 路径无关，但说明发布提交内部不一致。

## F5 依赖对齐

F5-TTS 1.1.22 的未锁依赖最初解析为 `torch 2.15.0 / torchaudio 2.11.1 / torchcodec 0.17.0`。TorchCodec 需要 FFmpeg 共享库，现有便携 FFmpeg 只有可执行文件，首轮推理失败。

按官方兼容表在隔离环境对齐为：

- `torch 2.7.1`
- `torchaudio 2.7.1`
- `torchcodec 0.5`
- torchaudio 实际音频后端：`soundfile`

F5 主权重固定到模型提交 `84e5a410d9cead4de2f847e7c9369a6440bdfaca`：

- `model_1250000.safetensors`：1,348,435,761 bytes；SHA256 `670900fd14e6c458b95da6e9ed317cdb20dbaf7a1c02ac06a05475a9d32b6a38`。
- `vocab.txt`：13,800 bytes。

所有正式生成均设置 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`，使用显式本地 checkpoint 和词表。

## 英语参考 → 中文

参考音：VCTK p225，3.923 秒；参考文本为配套原文。NFE=32，MPS，三句分别启动独立 CLI 进程。

| 句 | 墙钟 | 输出时长 | CER | LUFS | dBTP |
|---|---:|---:|---:|---:|---:|
| 01 | 39.61s | 2.069s | 0.0000 | -21.98 | -6.01 |
| 02 | 38.50s | 3.317s | 0.0000 | -20.28 | -4.29 |
| 03 | 43.72s | 3.317s | 0.0000 | -21.31 | -4.38 |

三句总墙钟 121.83 秒、输出 8.704 秒，整体 RTF 约 14.0。峰值 footprint 约 5.46–5.63GiB。中文回转写只有繁体字和标点差异，归一 CER 全为 0。

## 日语参考 → 中文

参考音：JVS `sample_jvs001`，7.578 秒；参考文本含日文假名并使用语料原文。

首句结果：

- 墙钟 152.26 秒，其中扩散 139.45 秒；输出 1.941 秒，RTF 约 78.4。
- peak memory footprint 7,412,127,680 bytes，约 6.90GiB。
- swap 运行中升至约 6.64GB，进程出现严重换页。
- 回转写“欢迎进行皮猪里测试”，CER 0.3333，超过 0.30 硬门槛。

基于首句同时出现性能和质量失败，第 2/3 句主动停止，没有伪造或外推结果。

## TransDub 客户端兼容性

F5 Gradio 服务在 `127.0.0.1:7861` 离线启动成功，公开 `/basic_tts`。接口的 9 个参数名与 TransDub `_f5tts.py` 完全一致。使用 TransDub 环境自带 `gradio_client 2.2.0` 发起英文请求成功，热请求墙钟 24.97 秒，返回音频、频谱、参考文本和种子。

因此客户端协议兼容已实测；问题在于官方 TransDub 分发缺服务、F5 依赖未锁，以及 8GB M1 的实际性能，不是接口名称猜测。

## 判定

- 不 Fork TransDub 作为 LinguaDub 主架构。
- 参考音筛选、低内存串行、固定种子、重试监督和中文回转写门控值得独立实现。
- F5 可保留为英语实验后端；日语默认禁用。

