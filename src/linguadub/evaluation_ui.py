from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any


def render_evaluator_html(manifest: dict[str, Any], score_fields: Iterable[str]) -> str:
    manifest_json = json.dumps(manifest, ensure_ascii=False).replace(
        "<", "\\u003c"
    ).replace(">", "\\u003e").replace("&", "\\u0026")
    fields_json = json.dumps(list(score_fields), ensure_ascii=False)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>LinguaDub 匿名音色评价</title>
  <style>
    :root {{ color-scheme: light; font-family: "Segoe UI", sans-serif; }}
    body {{ margin: 0; background: #f5f6f8; color: #1d2433; }}
    main {{ max-width: 980px; margin: auto; padding: 28px 18px 64px; }}
    h1 {{ margin-bottom: 8px; }}
    .muted {{ color: #5e6878; }}
    .notice {{ background: #fff7d6; border-left: 4px solid #d59b00; padding: 12px 16px; border-radius: 6px; }}
    .panel, .trial {{ background: white; border: 1px solid #dfe3e8; border-radius: 12px; padding: 18px; margin-top: 18px; box-shadow: 0 2px 8px #0000000a; }}
    .top-grid, .candidate-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }}
    .candidate {{ border: 1px solid #e3e6eb; border-radius: 10px; padding: 14px; }}
    label {{ display: block; margin: 10px 0 4px; font-weight: 600; }}
    input[type=text], select, textarea {{ width: 100%; box-sizing: border-box; border: 1px solid #bbc2cc; border-radius: 7px; padding: 9px; background: white; }}
    textarea {{ min-height: 74px; resize: vertical; }}
    audio {{ width: 100%; margin: 6px 0 8px; }}
    .defects {{ display: flex; flex-wrap: wrap; gap: 7px 12px; margin-top: 6px; }}
    .defects label {{ display: inline-flex; gap: 5px; margin: 0; font-weight: 400; font-size: 13px; }}
    .rubric {{ font-size: 14px; line-height: 1.55; }}
    .rubric summary {{ cursor: pointer; font-weight: 700; }}
    button {{ margin-top: 24px; border: 0; border-radius: 9px; padding: 12px 20px; background: #1769e0; color: white; font-size: 16px; font-weight: 700; cursor: pointer; }}
    button:hover {{ background: #0d56bd; }}
    #status {{ margin-top: 12px; font-weight: 600; }}
    @media (max-width: 720px) {{ .top-grid, .candidate-grid {{ grid-template-columns: 1fr; }} }}
  </style>
</head>
<body>
<main>
  <h1>LinguaDub 匿名音色评价 v2</h1>
  <p class="muted">仅在本地运行；页面不联网，不包含解盲私钥。</p>
  <div class="notice">请独立完成所有试验，全程使用同一设备和固定音量。分开判断“像不像同一个人”和“说得自不自然”。</div>

  <section class="panel">
    <div class="top-grid">
      <div><label for="evaluator-id">评价者代号</label><input id="evaluator-id" type="text" required placeholder="例如 user-01"></div>
      <div><label for="device">试听设备</label><select id="device" required><option value="">请选择</option><option value="headphones">耳机 headphones</option><option value="earbuds">耳塞 earbuds</option><option value="speakers">音箱 speakers</option></select></div>
    </div>
    <details class="rubric"><summary>查看评分锚点</summary>
      <p><b>音色相似度：</b>1=明显不同人；2=大部分不像；3=部分相似但有漂移；4=很可能同一人；5=高度可信的同一人。</p>
      <p><b>自然度：</b>1=严重机械/失真；2=频繁伪影；3=可听懂但问题明显；4=整体自然；5=接近真人。</p>
      <p><b>可懂度：</b>1=几乎无法听懂；2=大量错误；3=主要意思可理解；4=几乎全部清晰；5=每个字词都正确。</p>
    </details>
    <div id="reference-meta"></div>
  </section>

  <form id="evaluation-form"></form>
  <button id="download" type="button">校验并下载评分表</button>
  <div id="status" aria-live="polite"></div>
</main>
<script type="application/json" id="manifest-data">{manifest_json}</script>
<script>
const manifest = JSON.parse(document.getElementById('manifest-data').textContent);
const scoreFields = {fields_json};
const scoreNames = {{ similarity: '音色相似度', naturalness: '自然度', intelligibility: '可懂度' }};
const defectTags = (manifest.allowed_defect_tags || []).filter(tag => tag !== 'none');
const form = document.getElementById('evaluation-form');
const referenceMeta = document.getElementById('reference-meta');
if (manifest.reference_text) {{
  const language = document.createElement('p');
  language.textContent = '参考音语言：' + (manifest.reference_language || '未标记') + '；目标语言：' + (manifest.target_language || '未标记');
  const transcript = document.createElement('p');
  transcript.textContent = '参考音文本：' + manifest.reference_text;
  referenceMeta.append(language, transcript);
}}

function makeSelect(name, options, placeholder='请选择') {{
  const select = document.createElement('select');
  select.name = name;
  select.required = true;
  const empty = document.createElement('option');
  empty.value = '';
  empty.textContent = placeholder;
  select.appendChild(empty);
  options.forEach(([value, label]) => {{
    const option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    select.appendChild(option);
  }});
  return select;
}}

function labelledControl(parent, labelText, control) {{
  const label = document.createElement('label');
  label.textContent = labelText;
  parent.append(label, control);
}}

function candidateCard(trial, candidate) {{
  const card = document.createElement('div');
  card.className = 'candidate';
  card.dataset.label = candidate.label;
  const heading = document.createElement('h3');
  heading.textContent = '候选 ' + candidate.label;
  const audio = document.createElement('audio');
  audio.controls = true;
  audio.preload = 'metadata';
  audio.src = candidate.audio;
  card.append(heading, audio);
  Object.entries(scoreNames).forEach(([metric, title]) => {{
    labelledControl(card, title, makeSelect(metric + '_' + candidate.label, [['1','1'],['2','2'],['3','3'],['4','4'],['5','5']]));
  }});
  const defectTitle = document.createElement('label');
  defectTitle.textContent = '听感问题（可多选；不选表示 none）';
  const defects = document.createElement('div');
  defects.className = 'defects';
  defectTags.forEach(tag => {{
    const label = document.createElement('label');
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.name = 'defects_' + candidate.label;
    checkbox.value = tag;
    label.append(checkbox, document.createTextNode(tag));
    defects.appendChild(label);
  }});
  card.append(defectTitle, defects);
  return card;
}}

manifest.trials.forEach((trial, index) => {{
  const section = document.createElement('section');
  section.className = 'trial';
  section.dataset.trialId = trial.id;
  const heading = document.createElement('h2');
  heading.textContent = `试验 ${{index + 1}}（目标文本）：${{trial.text}}`;
  const refLabel = document.createElement('label');
  refLabel.textContent = '参考音';
  const reference = document.createElement('audio');
  reference.controls = true;
  reference.preload = 'metadata';
  reference.src = trial.reference_audio;
  const grid = document.createElement('div');
  grid.className = 'candidate-grid';
  trial.candidates.forEach(candidate => grid.appendChild(candidateCard(trial, candidate)));
  section.append(heading, refLabel, reference, grid);
  labelledControl(section, '偏好', makeSelect('preference', [['A','A'],['B','B'],['tie','持平 tie']]));
  labelledControl(section, '判断置信度', makeSelect('confidence', [['1','1 低'],['2','2 中'],['3','3 高']]));
  const comments = document.createElement('textarea');
  comments.name = 'comments';
  comments.placeholder = '可选：简短记录听感证据，不猜测生成来源';
  labelledControl(section, '评论', comments);
  form.appendChild(section);
}});

document.querySelectorAll('audio').forEach(audio => audio.addEventListener('play', () => {{
  document.querySelectorAll('audio').forEach(other => {{ if (other !== audio) other.pause(); }});
}}));

function cleanCell(value) {{ return String(value ?? '').replace(/[\\t\\r\\n]+/g, ' ').trim(); }}
function value(section, name) {{ return section.querySelector(`[name="${{name}}"]`).value; }}

document.getElementById('download').addEventListener('click', () => {{
  const evaluator = document.getElementById('evaluator-id');
  const device = document.getElementById('device');
  if (!evaluator.reportValidity() || !device.reportValidity() || !form.reportValidity()) {{
    document.getElementById('status').textContent = '请先完成所有必填项。';
    return;
  }}
  const rows = [...document.querySelectorAll('.trial')].map(section => {{
    const row = Object.fromEntries(scoreFields.map(field => [field, '']));
    row.evaluator_id = evaluator.value;
    row.listening_device = device.value;
    row.trial_id = section.dataset.trialId;
    ['A','B'].forEach(label => {{
      ['similarity','naturalness','intelligibility'].forEach(metric => row[metric + '_' + label] = value(section, metric + '_' + label));
      const selected = [...section.querySelectorAll(`[name="defects_${{label}}"]:checked`)].map(item => item.value);
      row['defects_' + label] = selected.length ? selected.join(',') : 'none';
    }});
    row.preference = value(section, 'preference');
    row.confidence = value(section, 'confidence');
    row.comments = value(section, 'comments');
    return row;
  }});
  const lines = [scoreFields.join('\\t'), ...rows.map(row => scoreFields.map(field => cleanCell(row[field])).join('\\t'))];
  const blob = new Blob(['\\ufeff' + lines.join('\\n') + '\\n'], {{ type: 'text/tab-separated-values;charset=utf-8' }});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'scorecard-' + evaluator.value.replace(/[^A-Za-z0-9_-]+/g, '-') + '.tsv';
  link.click();
  URL.revokeObjectURL(link.href);
  document.getElementById('status').textContent = '评分表已下载。请保留原文件，不要查看私钥。';
}});
</script>
</body>
</html>
"""
