# JVS 授权参考音盲评包

日期：2026-11-28  
材料：JVS 官方 `sample_jvs001`，仅用于本机非商业 PoC  
目的：在三句候选均通过客观中文 CER 门控后，匿名比较日语说话人特征路径与系统中文基线的音色相似度、自然度和可懂度。

## 产物

- 评价者包：`local-data/authorized-voices/jvs/blind-eval/package/`
- 本地评分页：`local-data/authorized-voices/jvs/blind-eval/package/evaluate.html`
- 独立解盲私钥：`local-data/authorized-voices/jvs/blind-eval/private_key.json`
- 可复现随机种子：`20261128`
- 评价协议：`schema_version=2`，中文五分锚点与完整性/一致性校验。
- 试验数：3；每个试验包含同一中文文本的 A/B 两个候选。

评价者只应收到 `package/`；`private_key.json` 不得与评分表一起发送。

## 客观检查

- 三句克隆候选的归一化 CER 为 0.0000、0.1333、0.0000，均不高于 0.30。
- 参考音与 6 个候选均转换为 24kHz、单声道 WAV，并使用两遍 loudnorm。
- 包内 7 个 WAV 的综合响度为 -20.08 至 -19.99 LUFS，真峰值不高于 -2.00 dBTP。
- 公开目录已扫描后端名、克隆模式和本机绝对路径，结果为无泄漏。
- 首次包因公开说明含后端名而作废，已移入废纸篓；当前包是重新生成并通过扫描的版本。

## 验收规则

至少需要 3 名、建议 5 名独立评价者。每人在独立评分表中完成全部试验，对 A/B 的音色相似度、自然度和可懂度按锚定的 1–5 分量表评分，并记录设备、置信度、偏好和伪影标签。评价者不足 3 人时，结果固定为 `insufficient_ratings`，不出具通过结论。

除总均值门槛外，任一句音色相似度/自然度均值不得低于 3.0，可懂度不得低于 3.5。报告同时输出 95% 区间、逐句最低分、评价者一致性、A/B 配对差和伪影计数。完整规则见 `benchmarks/VOICE_EVALUATION_PROTOCOL_V2.md`。

## 首次实际人工评分

已导入用户 `hao` 的 3 行完整评分，试听设备为音箱，平均置信度 2.333。评分表 SHA-256 为 `82a5fa1713a5f69ec0fe9f128bd13614906ef94ef1e0c762af50a95c0d460ad3`。

- Qwen speaker embedding：音色相似度 4.000，自然度 3.667，可懂度 3.667，偏好 3/3。
- macOS Tingting：三个维度均为 2.000，偏好 0/3。
- Qwen 的伪影记录为发音、机械感、语速各 1 次；系统基线的发音和机械感各 3 次。
- Qwen 已达到音色和自然度均值门槛，但未达到可懂度均值 4.0 与最低句 3.5 门槛。

当前只有 1 名评价者，低于最低 3 名要求，因此两者结论均为 `insufficient_ratings`，不能发布通过结论。完整结果见 `local-data/authorized-voices/jvs/blind-eval/results.json` 和 `results.md`。

该结果已用于后续采样参数调优；新一轮英语/日语盲评见 `benchmarks/AUTHORIZED_BILINGUAL_TUNING.md`。
