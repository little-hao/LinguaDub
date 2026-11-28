# VCTK 授权音色本机 A/B 盲评包

日期：2026-11-28  
参考音：VCTK 0.92 `p225_358_mic1`，CC BY 4.0  
用途：仅本机 PoC，不上传、不发布  
本地目录：`local-data/authorized-voices/vctk/blind-eval/`

## 包结构

- `package/`：可交给评价者的参考音、A/B 音频、公开清单、说明和空白评分表。
- `private_key.json`：真实 A/B 后端映射、源路径和原始哈希，不给评价者。
- `normalization/`：两遍 loudnorm 测量和应用日志。

包中只有 VCTK 客观 CER 门控已通过的 `vctk-batch-02` 与 `vctk-batch-03`。`vctk-batch-01` 因 CER 0.3333 已在盲评前剔除，不用人工主观评分覆盖已知可懂度失败。

## 匿名性与响度复核

- 公开 `package/` 对 `qwen|macos|tingting|system|/Users/` 的不区分大小写扫描无匹配。
- 公开清单只包含 A/B 标签与相对音频路径。
- 参考音：-19.59 LUFS / -2.00 dBTP。
- trial-001 A/B：-20.01 / -20.00 LUFS，-2.99 / -6.13 dBTP。
- trial-002 A/B：-20.35 / -20.01 LUFS，-1.99 / -5.75 dBTP。
- 短语音响度与 -20 LUFS 目标的最大偏差为 0.41 LU，真峰值未超过 -1.99 dBTP。

首版公开清单的材料说明含有后端名，第二版又暴露单遍 loudnorm 对短参考音产生 -18.23 LUFS 偏差。两版均未作为正式包，已移到废纸篓。当前包已移除后端名并改用两遍 loudnorm。

## 评分规则

- 每名评价者对 A/B 分别评定音色相似度、自然度和可懂度，1–5 分。
- 记录 A/B/tie 偏好和可选备注。
- 至少 3 名独立评价者才产生 pass/fail；人数不足固定为 `insufficient_ratings`。
- 门槛：音色相似度均值 ≥ 3.5，自然度均值 ≥ 3.5，可懂度均值 ≥ 4.0。

当前未填写人工评分，因此只能确认“正式盲评包已就绪”，不能声称音色相似度已通过。
