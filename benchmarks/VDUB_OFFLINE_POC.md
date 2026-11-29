# vdub 全离线源码 PoC

日期：2026-11-29  
设备：MacBook Air M1 (2020)，8GB 统一内存，macOS 15.7.7

## 结论

vdub 可以在 Apple Silicon 上构建，但其默认配置不适合 8GB M1，测试覆盖不足，日语参考的 Qwen ICL 路径会产生严重日语串音。仓库未提供许可证，因此不 Fork、不复制模块。

## 构建

- 固定提交：`2471423a780f4613ad912f7270ff9c535bbaaca9`。
- Rust：任务目录内独立安装 `rustc/cargo 1.100.1`，未修改 shell 配置或全局环境。
- `cargo build --release --locked`：成功，137.16 秒；最大 RSS 710,393,856 bytes。
- 构建警告：`reqwest-eventsource`、`tower` 为未使用依赖。
- `cargo test --locked`：8 通过、0 失败；但只覆盖 CLI 图案和情绪标签解析。

## 本机安全配置

上游默认值为 Qwen 1.7B BF16、TTS 并发 3、本地 LLM 示例 72B。PoC 使用独立 Python 3.11 环境：

- `mlx-audio 0.6.8`
- `mlx 0.32.5`
- `Qwen3-TTS 0.6B Base 8-bit`
- 串行执行

模型固定到提交 `50f45ef0047cde7e84c2ef04326acb8ada2436a7`。两份权重总计 1,986,754,306 bytes，SHA256 分别为 `9488e700…` 和 `836b7b35…`，与仓库 LFS OID 一致。正式生成设置 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`，并传本地模型路径。

## 英语参考 → 中文

| 句 | 墙钟 | 输出时长 | CER | LUFS | dBTP |
|---|---:|---:|---:|---:|---:|
| 01 | 76.13s（首次 Metal 冷启动） | 2.56s | 0.0000 | -25.87 | -9.25 |
| 02 | 7.10s | 3.60s | 0.1333 | -24.04 | -6.95 |
| 03 | 7.38s | 4.00s | 0.0000 | -24.74 | -6.55 |

首次冷启动包含隔离环境的 Metal 编译；热运行两句合计 14.48 秒。单进程 peak memory footprint 约 5.25–5.35GiB。三次独立进程后，swap 从 2.55GB 增至 6.56GB。

三句均通过 CER≤0.30，但主观音色相似度和自然度待匿名盲评。

## 日语参考 → 中文

| 句 | 墙钟 | 输出时长 | 回转写摘要 | CER | LUFS |
|---|---:|---:|---|---:|---:|
| 01 | 7.03s | 2.40s | 欢迎新驹秘注力差市 | 0.7778 | -25.60 |
| 02 | 8.90s | 4.80s | 日语罗马音串音 | 2.7333 | -26.22 |
| 03 | 8.53s | 4.08s | 汉字、片假名混合串音 | 0.9333 | -26.92 |

三句全部失败。swap 从 5.79GB 增至 7.24GB，总 swap 自动扩到 8GB。

## 根因

1. `scripts/qwen3_tts.py` 只把 `ref_audio/ref_text` 传给 `model.generate`，即只支持 ICL。
2. Rust 客户端把目标语言代码原样传入脚本；中文常用代码 `zh` 会传成 `lang_code="zh"`，但 MLX Audio 0.6.8 的该模型需要 `chinese`。
3. 没有 LinguaDub 已验证的 speaker-embedding-only 分支，日语参考文本和语音 token 会继续影响中文发音。
4. 每条字幕启动一个 Python 子进程并重新加载模型；即使串行，也会产生反复加载和换页。

这与此前 LinguaDub 的对照一致：日语 ICL 失败，而显式 `chinese` + speaker embedding 得到 `0 / 0.1333 / 0`。

## 判定

- 无许可证前，不 Fork、不复制 Rust/Python 源码。
- 不采用其“一字幕一模型进程”和默认并发策略。
- 可以独立实现其有价值的需求：本地 OpenAI 兼容翻译接口、参考音自动截取、第二音轨封装；实现时沿用 LinguaDub 自己的许可和测试体系。

