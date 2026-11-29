# 第三方音色克隆质量比较

日期：2026-11-29  
参考音：VCTK p225（英语，CC BY 4.0）与 JVS `sample_jvs001`（日语，本机非商业 PoC）

## 结论

- 英语参考：vdub/Qwen 与 TransDub/F5 都通过三句中文 CER 门控；F5 为 0/0/0，Qwen 为 0/0.1333/0。F5 更慢，音色相似度和自然度必须通过盲评再判断。
- 日语参考：两条上游原生路径都失败。vdub/Qwen ICL 三句全部失败；F5 首句 CER 0.3333 且耗时 152.26 秒。
- LinguaDub 当前的日语 speaker embedding 路径仍是唯一已得到三句 `0/0.1333/0` 的合格方案，因此正式架构不更换。

## 客观指标

| 后端 | 参考语言 | CER | 性能摘要 | 结论 |
|---|---|---|---|---|
| vdub / Qwen 0.6B ICL | 英语 | 0 / 0.1333 / 0 | 热运行约 7s/句 | 可进入盲评 |
| F5-TTS v1 Base | 英语 | 0 / 0 / 0 | 38.5–43.7s/句 | 可进入盲评，速度差 |
| vdub / Qwen 0.6B ICL | 日语 | 0.7778 / 2.7333 / 0.9333 | 7.0–8.9s/句 | 拒绝 |
| F5-TTS v1 Base | 日语 | 0.3333（首句） | 152.26s/句 | 拒绝并停止后续 |
| LinguaDub / Qwen speaker embedding（既有实测） | 日语 | 0 / 0.1333 / 0 | 三句 12.41s | 保留正式路径 |

## 响度

| 后端 | 参考语言 | 各句 LUFS |
|---|---|---|
| vdub / Qwen | 英语 | -25.87 / -24.04 / -24.74 |
| vdub / Qwen | 日语 | -25.60 / -26.22 / -26.92 |
| F5 | 英语 | -21.98 / -20.28 / -21.31 |
| F5 | 日语 | -26.60（首句） |

候选响度差异足以影响主观偏好，因此盲评包已统一响度，不能直接试听原始文件后比较“听起来更饱满”。

## 人工评价状态

英语 Qwen 与 F5 的三句匿名 A/B 包：

- 评分页：`local-data/third-party-poc/vctk-third-party-blind-eval/package/evaluate.html`
- 评分表：`local-data/third-party-poc/vctk-third-party-blind-eval/package/scorecard.tsv`
- 解盲私钥：`local-data/third-party-poc/vctk-third-party-blind-eval/private_key.json`

包内包含参考音、英文参考文字和三句中文目标文字；候选已统一为 24kHz 单声道并做响度归一。当前没有本轮人工评分，所以：

- 音色相似度：待评；
- 自然度：待评；
- 人工可懂度：待评；
- 客观 CER：已完成。

正式通过仍要求至少 3 名独立评价者，并沿用 `VOICE_EVALUATION_PROTOCOL_V2.md` 的门槛。日语上游候选因客观 CER 已失败，不进入盲评，避免用主观评分覆盖已知内容错误。

## 最终选择

1. v0.1 默认继续使用 LinguaDub Qwen 路径。
2. 英语保留 ICL，日语强制 speaker embedding 与 `chinese`。
3. F5 仅作为英语实验后端：默认关闭、串行、显式本地 checkpoint、超时与 CER 门控。
4. 任何后端都必须经过逐句 CER、响度和时间轴门控；模型名称或“克隆成功”不能替代交付质量。
