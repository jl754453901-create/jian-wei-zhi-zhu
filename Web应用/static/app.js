const $ = (id) => document.querySelector(id);
const question = $('#question');
const button = $('#runButton');
const download = $('#download');
const stepNodes = [...document.querySelectorAll('#steps li')];
let currentJobId = null;
let lastEvents = [];

function jobLabel(job) {
  if (job.label) return job.label;
  return (job.created_at || '').slice(11, 16);  // 旧任务没有序号时退回创建时刻
}

function render(job) {
  const value = job.percent ?? 0;
  $('#stage').textContent = job.stage || '等待任务';
  $('#percent').textContent = `${value}%`;
  $('#detail').textContent = job.detail || '';
  $('#progressBar').style.width = `${value}%`;
  const label = jobLabel(job);
  const tag = $('#jobTag');
  tag.textContent = job.id ? (label ? `任务 ${label}` : '任务执行中') : '准备中';
  tag.title = job.created_at ? `创建于 ${job.created_at}` : '';
  stepNodes.forEach((node) => {
    const threshold = Number(node.dataset.min);
    node.classList.toggle('done', value >= threshold + 12);
    node.classList.toggle('active', value >= threshold && value < threshold + 12);
    const time = (job.events || []).find((e) => e.percent >= threshold && e.percent < threshold + 12);
    node.querySelector('em').textContent = time ? time.time : '';
  });
  const events = job.events || [];
  $('#logCount').textContent = events.length;
  $('#log').innerHTML = events.map((e) =>
    `<li><b>${e.time}</b> ${e.percent}% · ${e.stage} — ${e.detail}</li>`).join('');
  if (events.length !== lastEvents.length) {
    $('#log').scrollTop = $('#log').scrollHeight;
    lastEvents = events;
  }
  if (job.正文) showResult(job);
  if (job.pdf_path) {
    download.href = `/api/reports/${job.id}/pdf`;
    download.classList.remove('hidden');
  }
}

function showResult(job) {
  $('#resultEmpty').classList.add('hidden');
  $('#resultBody').classList.remove('hidden');
  $('#resultTitle').textContent = job.交付类型 ? `研报正文（${job.交付类型}）` : '研报正文';
  const note = $('#resultNote');
  if (job.降级) {
    note.classList.remove('hidden');
    note.textContent = '本次为数据成稿：模型正文未生成，正文由图谱检索与确定性计算结果直接排布，数字均可回溯。';
  } else {
    note.classList.add('hidden');
    note.textContent = '';
  }
  $('#resultText').innerHTML = renderMarkdown(job.正文 || '');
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

async function poll(jobId) {
  try {
    const response = await fetch(`/api/reports/${jobId}`);
    if (!response.ok) throw new Error('无法获取任务状态');
    const job = await response.json();
    render(job);
    if (job.status === 'completed') {
      button.disabled = false;
      button.textContent = '生成研报 PDF';
      loadHistory();
      return;
    }
    window.setTimeout(() => poll(jobId), 900);
  } catch (err) {
    button.disabled = false;
    button.textContent = '重新生成';
    $('#detail').textContent = `状态查询异常：${err.message}`;
  }
}

async function loadHistory() {
  try {
    const res = await fetch('/api/reports');
    const rows = await res.json();
    const list = $('#history');
    list.innerHTML = rows.length ? rows.map((r) =>
      `<li data-id="${r.id}"><b>${r.label ? r.label + ' ' : ''}${r.question.slice(0, 36)}</b><span>${r.percent}% · ${r.stage}</span></li>`).join('')
      : '<li class="muted">暂无任务</li>';
    list.querySelectorAll('li[data-id]').forEach((li) => li.addEventListener('click', () => {
      currentJobId = li.dataset.id;
      poll(currentJobId);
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

document.querySelectorAll('.chip').forEach((chip) => chip.addEventListener('click', () => {
  question.value = chip.textContent.trim();
  question.focus();
}));

button.addEventListener('click', async () => {
  const text = question.value.trim();
  if (text.length < 2) { $('#detail').textContent = '请至少输入 2 个字符的研究问题。'; return; }
  button.disabled = true;
  button.textContent = '正在执行…';
  download.classList.add('hidden');
  $('#resultEmpty').classList.remove('hidden');
  $('#resultBody').classList.add('hidden');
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
    poll(currentJobId);
  } catch (err) {
    button.disabled = false;
    button.textContent = '重新生成';
    $('#detail').textContent = `请求失败：${err.message}`;
  }
});

$('#refreshHistory').addEventListener('click', loadMeta);
loadMeta();
