const $ = (id) => document.querySelector(id);
const question = $('#question');
const button = $('#runButton');
const download = $('#download');
const instructionInput = $('#instruction');
const reviseButton = $('#reviseButton');
const initialStepsHtml = $('#steps').innerHTML;

let currentJobId = null;      // 当前正在查看的版本（某个 job）
let currentConvId = null;     // 当前查看版本所属的会话
let convState = null;         // GET /api/conversations/{cid}：各版本与状态
let isRunning = false;        // 是否有任务正在执行（首轮或修订）
let lastEvents = [];
let pollTimer = null;

/* 修订任务四步进度：后端 revision 链路实际回报的百分比是 10 → 86 → 90 → 96/98 → 100 */
const REVISE_STEPS = [
  { min: 10, title: '读取会话上下文', small: '上一版研报 + 证据包 + 历史修改要求' },
  { min: 86, title: '大模型定向修订', small: '只改本次要求涉及的部分，其余保持原样' },
  { min: 90, title: '修订校验', small: '重新做事实校验与表述质检' },
  { min: 96, title: 'PDF 导出', small: '生成可下载的新版报告' },
];

function formatInt(n) {
  const v = Number(n);
  return Number.isFinite(v) && v > 0 ? v.toLocaleString('zh-CN') : '';
}

function jobLabel(job) {
  if (job.label) return job.label;
  return (job.created_at || '').slice(11, 16);  // 旧任务没有序号时退回创建时刻
}

function versionLabel(job) {
  if (!job || !job.version) return '';
  if (job.kind === 'revision') {
    const base = job.based_on_version || (job.修订 && job.修订.基于版本);
    return `${job.version} 修订版${base ? `（基于 ${base}）` : ''}`;
  }
  return `${job.version} 初稿`;
}

function renderSteps(job) {
  const stepsEl = $('#steps');
  const isRev = job.kind === 'revision';
  if (isRev) {
    if (stepsEl.dataset.mode !== 'revision') {
      stepsEl.dataset.mode = 'revision';
      stepsEl.innerHTML = REVISE_STEPS.map((s, i) =>
        `<li data-min="${s.min}"><span>0${i + 1}</span><div><b>${s.title}</b><small>${s.small}</small></div><em></em></li>`).join('');
    }
  } else if (stepsEl.dataset.mode === 'revision') {
    stepsEl.dataset.mode = 'initial';
    stepsEl.innerHTML = initialStepsHtml;
  }
  const value = job.percent ?? 0;
  const events = job.events || [];
  const nodes = [...stepsEl.querySelectorAll('li')];
  if (!isRev) {
    nodes.forEach((node) => {
      const threshold = Number(node.dataset.min);
      node.classList.toggle('done', value >= 100 || value >= threshold + 12);
      node.classList.toggle('active', value < 100 && value >= threshold && value < threshold + 12);
      const time = events.find((e) => e.percent >= threshold && e.percent < threshold + 12);
      node.querySelector('em').textContent = time ? time.time : '';
    });
    return;
  }
  const bounds = REVISE_STEPS.map((s, i) => ({
    start: s.min,
    end: i + 1 < REVISE_STEPS.length ? REVISE_STEPS[i + 1].min : 100,
  }));
  let activeIdx = -1;
  if (value < 100) bounds.forEach((b, i) => { if (value >= b.start) activeIdx = i; });
  nodes.forEach((node, i) => {
    const done = value >= 100 || i < activeIdx;
    node.classList.toggle('done', done);
    node.classList.toggle('active', !done && i === activeIdx);
    const time = events.find((e) => e.percent >= bounds[i].start && e.percent < bounds[i].end);
    node.querySelector('em').textContent = time ? time.time : '';
  });
}

function render(job) {
  if (job.id) {
    currentJobId = job.id;
    if (job.conversation_id) currentConvId = job.conversation_id;
  }
  const value = job.percent ?? 0;
  $('#stage').textContent = job.stage || '等待任务';
  $('#percent').textContent = `${value}%`;
  $('#detail').textContent = job.detail || '';
  $('#progressBar').style.width = `${value}%`;
  const label = jobLabel(job);
  const tag = $('#jobTag');
  if (job.id) {
    if (job.kind === 'revision') {
      tag.textContent = `修订 ${job.version || ''}${label ? ` · 任务 ${label}` : ''}`.trim();
    } else {
      tag.textContent = label ? `任务 ${label}` : '任务执行中';
    }
  } else {
    tag.textContent = '准备中';
  }
  tag.title = job.created_at ? `创建于 ${job.created_at}` : '';
  renderSteps(job);
  const events = job.events || [];
  $('#logCount').textContent = events.length;
  $('#log').innerHTML = events.map((e) =>
    `<li><b>${e.time}</b> ${e.percent}% · ${e.stage} — ${e.detail}</li>`).join('');
  if (events.length !== lastEvents.length) {
    $('#log').scrollTop = $('#log').scrollHeight;
    lastEvents = events;
  }
  if (job.正文) showResult(job);
  if (job.id) {
    if (job.pdf_path) {
      download.href = `/api/reports/${job.id}/pdf`;
      download.classList.remove('hidden');
    } else if (job.status !== 'running') {
      download.classList.add('hidden');
    }
  }
  renderVersionBar();
}

function showResult(job) {
  $('#resultEmpty').classList.add('hidden');
  $('#resultBody').classList.remove('hidden');
  const vlabel = versionLabel(job);
  const baseTitle = job.交付类型 ? `研报正文（${job.交付类型}）` : '研报正文';
  $('#resultTitle').textContent = vlabel ? `${baseTitle} · ${vlabel}` : baseTitle;

  const meta = $('#resultMeta');
  const rev = job.修订;
  if (rev && rev.版本) {
    const extra = [];
    if (rev.上一版汉字数 && rev.本版汉字数) extra.push(`${formatInt(rev.上一版汉字数)} → ${formatInt(rev.本版汉字数)} 汉字`);
    else if (rev.本版汉字数) extra.push(`${formatInt(rev.本版汉字数)} 汉字`);
    if (rev.时间) extra.push(rev.时间);
    meta.innerHTML = `<b>${escapeHtml(rev.版本)} 修改要求：</b>${escapeHtml(rev.修改要求 || '')}` +
      (extra.length ? ` · ${escapeHtml(extra.join(' · '))}` : '');
    meta.classList.remove('hidden');
  } else {
    meta.classList.add('hidden');
    meta.textContent = '';
  }

  const note = $('#resultNote');
  if (job.降级) {
    note.classList.remove('hidden');
    note.textContent = '本次为数据成稿：模型正文未生成，正文由图谱检索与确定性计算结果直接排布，数字均可回溯。';
  } else {
    note.classList.add('hidden');
    note.textContent = '';
  }
  $('#resultText').innerHTML = renderMarkdown(job.正文 || '');
  renderVersionBar();
}

/* 正文是 Markdown，直接贴出来用户看到的是 # 和 |---|，这里渲染成标题、表格和段落。 */
function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function inlineMd(text) {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/`(.+?)`/g, '<code>$1</code>');
}

function renderMarkdown(md) {
  const lines = String(md).replace(/\r\n/g, '\n').split('\n');
  const out = [];
  let i = 0;
  const cells = (row) => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
  while (i < lines.length) {
    const line = lines[i].trim();
    if (!line) { i += 1; continue; }
    if (line.startsWith('|')) {
      const block = [];
      while (i < lines.length && lines[i].trim().startsWith('|')) { block.push(lines[i].trim()); i += 1; }
      const body = block.map(cells).filter((cs) => !cs.every((c) => /^[-: ]*$/.test(c)));
      if (!body.length) continue;
      const head = body[0];
      const rows = body.slice(1).map((cs) =>
        `<tr>${head.map((_, k) => `<td>${inlineMd(cs[k] ?? '')}</td>`).join('')}</tr>`).join('');
      out.push(`<table><thead><tr>${head.map((c) => `<th>${inlineMd(c)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table>`);
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      const level = Math.min(heading[1].length + 2, 6);
      out.push(`<h${level}>${inlineMd(heading[2])}</h${level}>`);
      i += 1;
      continue;
    }
    if (/^([-*])\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^([-*])\s+/.test(lines[i].trim())) {
        items.push(`<li>${inlineMd(lines[i].trim().replace(/^[-*]\s+/, ''))}</li>`);
        i += 1;
      }
      out.push(`<ul>${items.join('')}</ul>`);
      continue;
    }
    if (/^（?共\s*\d+\s*(行|家)/.test(line)) {
      out.push(`<p class="muted">${inlineMd(line)}</p>`);
      i += 1;
      continue;
    }
    out.push(`<p>${inlineMd(line)}</p>`);
    i += 1;
  }
  return out.join('');
}

/* ---------------- 会话与版本（上下文管理） ---------------- */

function convTurns() {
  return convState && Array.isArray(convState.turns) ? convState.turns : [];
}

function baseTurn() {
  // 修订永远基于会话里最新一个「已完成」的版本
  return [...convTurns()].reverse().find((t) => t.status === 'completed' && t.job_id) || null;
}

async function loadConversation(cid) {
  if (!cid) { convState = null; renderVersionBar(); return; }
  try {
    const res = await fetch(`/api/conversations/${cid}`);
    if (!res.ok) throw new Error('会话不存在');
    convState = await res.json();
  } catch (_) {
    convState = null;
  }
  renderVersionBar();
}

function renderVersionBar() {
  const bar = $('#versionBar');
  const box = $('#reviseBox');
  const turns = convTurns();
  if (!turns.length) {
    bar.classList.add('hidden');
    bar.innerHTML = '';
    box.classList.add('hidden');
    return;
  }
  bar.classList.remove('hidden');
  bar.innerHTML = turns.map((t) => {
    const cls = ['vpill'];
    if (t.job_id && t.job_id === currentJobId) cls.push('active');
    if (t.status === 'running') cls.push('running');
    else if (t.status === 'failed') cls.push('failed');
    const label = `${t.version || 'v?'} ${t.kind === 'revision' ? '修订' : '初稿'}`;
    const mark = t.status === 'running' ? ' · 生成中' : (t.status === 'failed' ? ' · 未生效' : '');
    const tip = t.kind === 'revision'
      ? `基于 ${t.based_on_version || '上一版'}：${t.instruction || ''}`
      : (t.instruction || '');
    return `<button type="button" class="${cls.join(' ')}" data-vjob="${escapeHtml(t.job_id || '')}"` +
      ` title="${escapeHtml(tip)}"${t.job_id ? '' : ' disabled'}>${escapeHtml(label + mark)}</button>`;
  }).join('');

  const base = baseTurn();
  if (!base) { box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  const baseVer = base.version || 'v1';
  // 有修订在跑时，下一个版本就是那一版（如 v4 生成中），否则才是会话轮数 + 1
  const running = turns.find((t) => t.status === 'running');
  const next = running && running.version ? running.version : `v${turns.length + 1}`;
  $('#reviseBase').textContent = `基于 ${baseVer} 生成 ${next}`;

  const viewing = turns.find((t) => t.job_id === currentJobId);
  let hint = `提交后在 ${baseVer} 的基础上生成 ${next}：只改要求涉及的部分，其余保持不变`;
  if (viewing && viewing.job_id !== base.job_id && viewing.status === 'completed') {
    hint = `正在回看 ${viewing.version}；提交修改将基于最新版 ${baseVer} 生成 ${next}`;
  }
  if (isRunning) {
    hint = running
      ? `正在基于 ${running.based_on_version || baseVer} 生成 ${running.version}，上方「真实执行状态」显示实时进度`
      : hint;
  }
  $('#reviseHint').textContent = hint;
}

function setRevisionError(message) {
  const el = $('#reviseError');
  if (!el) return;
  if (!message) {
    el.classList.add('hidden');
    el.textContent = '';
    return;
  }
  el.textContent = message;
  el.classList.remove('hidden');
}

function setRunningUI(kind) {
  isRunning = true;
  button.disabled = true;
  button.textContent = kind === 'initial' ? '正在执行…' : '生成研报 PDF';
  reviseButton.disabled = true;
  reviseButton.textContent = kind === 'revision' ? '正在修订…' : '提交修改';
}

function clearRunning() {
  isRunning = false;
  button.disabled = false;
  button.textContent = '生成研报 PDF';
  reviseButton.disabled = false;
  reviseButton.textContent = '提交修改';
  renderVersionBar();
}

async function poll(jobId) {
  window.clearTimeout(pollTimer);
  try {
    const response = await fetch(`/api/reports/${jobId}`);
    if (!response.ok) throw new Error('无法获取任务状态');
    const job = await response.json();
    render(job);
    if (job.status === 'running') {
      if (!isRunning) setRunningUI(job.kind === 'revision' ? 'revision' : 'initial');
      const known = convTurns().some((t) => t.job_id === job.id);
      if (job.conversation_id && (!convState || convState.conversation_id !== job.conversation_id || !known)) {
        await loadConversation(job.conversation_id);
      }
      pollTimer = window.setTimeout(() => poll(jobId), 900);
      return;
    }
    if (job.conversation_id) await loadConversation(job.conversation_id);
    if (job.revision_failed) {
      setRevisionError(job.detail || '修改未生效，仍保留上一版');
      clearRunning();
      loadHistory();
      return;
    }
    if (job.正文) showResult(job);
    clearRunning();
    loadHistory();
  } catch (err) {
    clearRunning();
    button.textContent = '重新生成';
    $('#detail').textContent = `状态查询异常：${err.message}`;
  }
}

async function loadHistory() {
  try {
    const res = await fetch('/api/reports');
    const rows = await res.json();
    const list = $('#history');
    list.innerHTML = rows.length ? rows.map((r) => {
      const raw = ((r.kind === 'revision' ? r.instruction : r.question) || r.question || '').trim();
      const ver = r.version ? `<i class="ver">${escapeHtml(r.version)}</i>` : '';
      const label = r.label ? `${escapeHtml(r.label)} ` : '';
      const state = r.stage === '修改未生效' ? '修改未生效' : `${r.percent}% · ${r.stage}`;
      return `<li data-id="${escapeHtml(r.id)}" title="${escapeHtml(raw)}"><b>${label}${ver}${escapeHtml(raw.slice(0, 34))}</b>` +
        `<span>${escapeHtml(state)}</span></li>`;
    }).join('') : '<li class="muted">暂无任务</li>';
    list.querySelectorAll('li[data-id]').forEach((li) => li.addEventListener('click', () => {
      setRevisionError('');
      poll(li.dataset.id);
    }));
  } catch (_) {}
}

async function loadMeta() {
  try {
    const health = await (await fetch('/api/health')).json();
    $('#health').classList.add('ok');
    $('#healthText').textContent = `服务正常 · ${health.agent_entry} · ${health.model_report}`;
  } catch (_) {
    $('#health').classList.add('bad');
    $('#healthText').textContent = '服务不可用';
  }
  try {
    const cat = await fetch('/api/catalog');
    if (!cat.ok) throw new Error();
    const c = await cat.json();
    const values = [c['公司数'], c['指标数'], (c['年份'] || []).length];
    document.querySelectorAll('#metrics .metric b').forEach((b, i) => b.textContent = values[i] ?? '—');
  } catch (_) {
    document.querySelectorAll('#metrics .metric b').forEach((b) => b.textContent = '—');
  }
  loadHistory();
}

/* ---------------- 交互 ---------------- */

document.querySelectorAll('.ask-card .chip').forEach((chip) => chip.addEventListener('click', () => {
  question.value = chip.textContent.trim();
  question.focus();
}));

document.querySelectorAll('.revise .chip').forEach((chip) => chip.addEventListener('click', () => {
  instructionInput.value = chip.textContent.trim();
  instructionInput.focus();
}));

$('#versionBar').addEventListener('click', (event) => {
  const pill = event.target.closest('[data-vjob]');
  if (!pill || !pill.dataset.vjob || pill.dataset.vjob === currentJobId) return;
  setRevisionError('');
  poll(pill.dataset.vjob);
});

instructionInput.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    submitRevision();
  }
});

reviseButton.addEventListener('click', submitRevision);

button.addEventListener('click', async () => {
  const text = question.value.trim();
  if (text.length < 2) { $('#detail').textContent = '请至少输入 2 个字符的研究问题。'; return; }
  if (isRunning) return;
  setRevisionError('');
  setRunningUI('initial');
  download.classList.add('hidden');
  $('#resultEmpty').classList.remove('hidden');
  $('#resultBody').classList.add('hidden');
  convState = null;
  currentConvId = null;
  currentJobId = null;
  lastEvents = [];
  render({ percent: 1, stage: '任务已创建', detail: '正在提交研究问题', events: [] });
  try {
    const res = await fetch('/api/reports', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: text }),
    });
    if (!res.ok) throw new Error('任务创建失败');
    const data = await res.json();
    currentJobId = data.job_id;
    currentConvId = data.conversation_id || null;
    poll(currentJobId);
  } catch (err) {
    clearRunning();
    button.textContent = '重新生成';
    $('#detail').textContent = `请求失败：${err.message}`;
  }
});

async function submitRevision() {
  if (isRunning) return;
  const instruction = instructionInput.value.trim();
  if (instruction.length < 2) {
    setRevisionError('请至少输入 2 个字的修改要求，例如「把结论章压缩到 800 字以内」');
    instructionInput.focus();
    return;
  }
  const base = baseTurn();
  if (!currentConvId || !base) {
    setRevisionError('当前还没有可修改的研报，请先生成一份研报');
    return;
  }
  setRevisionError('');
  setRunningUI('revision');
  try {
    const res = await fetch(`/api/conversations/${currentConvId}/messages`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ instruction }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || '提交修改失败');
    instructionInput.value = '';
    currentJobId = data.job_id;
    await loadConversation(currentConvId);
    poll(data.job_id);
  } catch (err) {
    clearRunning();
    setRevisionError(`提交修改失败：${err.message}`);
  }
}

$('#refreshHistory').addEventListener('click', loadMeta);
loadMeta();
