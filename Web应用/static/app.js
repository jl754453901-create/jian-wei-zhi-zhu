/* 见微知著 · 多轮研报工作台（原生 JS，无构建） */
const $ = (s) => document.querySelector(s);
const state = {
  conversations: [],
  cid: null,          // 当前会话 id
  thread: null,       // 当前会话详情（含 turns）
  jobCache: {},       // job_id -> /api/reports/{id} 返回
  pollTimer: null,
  pollJobId: null,
  sending: false,
};

const REVISION_CHIPS = [
  '把结论章压缩到 800 字以内',
  '增加一节关于现金流质量的对比',
  '语气更严谨一些，删掉软化词',
  '给每一章补一句核心结论的小结',
];

/* ---------------- 基础工具 ---------------- */
function esc(text) {
  return String(text ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function inlineMd(text) {
  return esc(text)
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

async function api(path, { method = 'GET', body } = {}) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  const res = await fetch(path, init);
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (_) { data = null; }
  if (!res.ok) {
    const detail = data && data.detail ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)) : `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data;
}

let toastTimer = null;
function toast(message, ok = true) {
  const el = $('#toast');
  el.textContent = message;
  el.className = 'toast show' + (ok ? '' : ' err');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = 'toast'; }, 3200);
}

const fmtTime = (value) => String(value || '').replace('T', ' ').slice(5, 16);

/* ---------------- 侧栏：会话列表 + 数据底座 + 健康检查 ---------------- */
async function loadHealth() {
  try {
    const health = await api('/api/health');
    $('#health').classList.add('ok');
    $('#healthText').textContent = `服务正常 · ${health.model_report || 'model'}`;
  } catch (_) {
    $('#health').classList.add('bad');
    $('#healthText').textContent = '服务不可用';
  }
  try {
    const c = await api('/api/catalog');
    const values = [c['公司数'], c['指标数'], (c['年份'] || []).length];
    document.querySelectorAll('#metrics b').forEach((b, i) => { b.textContent = values[i] ?? '—'; });
  } catch (_) {
    document.querySelectorAll('#metrics b').forEach((b) => { b.textContent = '—'; });
  }
}

async function loadConversations() {
  try {
    state.conversations = await api('/api/conversations');
  } catch (_) {
    state.conversations = [];
  }
  renderConvList();
}

function renderConvList() {
  const list = $('#convList');
  if (!state.conversations.length) {
    list.innerHTML = '<li class="muted" style="padding:6px 8px;font-size:12px">还没有会话，点上面「新的研究」开始</li>';
    return;
  }
  list.innerHTML = state.conversations.map((c) => {
    const latest = c.latest || {};
    const running = latest.status === 'running';
    const tail = running ? `v${latest.version || ''} ${latest.stage || '执行中'}` : `v${c.current_version || 1} · ${c.turn_count} 轮`;
    return `<li><button type="button" class="conv-item ${c.conversation_id === state.cid ? 'active' : ''}" data-cid="${esc(c.conversation_id)}">
      <b>${esc(c.title)}</b><span>${running ? '⏳ ' : ''}${esc(tail)} · ${esc(fmtTime(c.updated_at))}</span></button></li>`;
  }).join('');
}

/* ---------------- 当前会话渲染 ---------------- */
function renderHeader() {
  const conv = state.thread;
  $('#convTitle').textContent = conv ? conv.title : '新的研究';
  $('#convMeta').textContent = conv ? `当前 v${conv.current_version || 1} · 共 ${conv.turns.length} 轮` : '';
  const pdf = $('#latestPdf');
  if (conv) {
    const done = [...conv.turns].reverse().find((t) => t.pdf_path);
    if (done) {
      pdf.href = `/api/reports/${done.job_id}/pdf`;
      pdf.textContent = `下载 ${done.version} PDF ↓`;
      pdf.classList.remove('hidden');
    } else {
      pdf.classList.add('hidden');
    }
  } else {
    pdf.classList.add('hidden');
  }
}

function welcomeHtml() {
  return `<div class="welcome">
    <p class="eyebrow">NEO4J · SEVEN-LAYER AGENT · MULTI-TURN CONTEXT</p>
    <h2>从年报数据，到可迭代的研究报告</h2>
    <p class="lead">每一层都真实执行、每一步都留痕。先给一个研究需求，得到 v1 研报；之后每次补充要求，都会在上一版研报与原始证据包的基础上修订出新版本。</p>
    <div class="examples">
      <button type="button" class="chip" data-fill="比较美的集团、格力电器、海尔智家 2024 年的净利率">比较美的、格力、海尔 2024 年净利率</button>
      <button type="button" class="chip" data-fill="哪家公司 2025 年营业收入增长最快？这种差异反映了什么经营特征？">哪家 2025 年营收增长最快</button>
      <button type="button" class="chip" data-fill="哪家公司现金流质量最好">哪家现金流质量最好</button>
    </div>
    <div class="steps">
      <div><b>① 七层链路出初稿</b><small>图谱检索 → 工具计算 → 证据包 → 大模型撰写</small></div>
      <div><b>② 继续提修改要求</b><small>「把结论章压缩到 800 字」「加一节现金流质量对比」</small></div>
      <div><b>③ 版本迭代可回溯</b><small>每版独立留存 PDF，历史修改要求自动带入上下文</small></div>
    </div>
  </div>`;
}

function userBubble(turn) {
  const time = esc(fmtTime(turn.created_at));
  if (turn.kind === 'initial') {
    return `<div class="msg msg-user">
      <div class="who">研究需求 · ${time}${turn.version && turn.version !== 'v1' ? ' · 首轮' : ''}</div>
      <div class="bubble-user">${esc(turn.instruction)}</div>
    </div>`;
  }
  const based = turn.based_on_version ? `基于 ${turn.based_on_version}` : '';
  return `<div class="msg msg-user revision">
    <div class="who">修改要求 · ${time}${based ? ' · ' + esc(based) : ''}</div>
    <div class="bubble-user"><span class="turn-tag">${esc(turn.version)} 修订</span>${esc(turn.instruction)}</div>
  </div>`;
}

function assistantHead(turn, extra = '') {
  const isRevision = turn.kind === 'revision';
  const label = isRevision ? `${turn.version} 修订版` : `${turn.version} 初稿`;
  return `<div class="head">
    <span class="version-badge${isRevision ? ' revision' : ''}">${esc(label)}</span>
    ${extra}
  </div>`;
}

function assistantCard(turn) {
  const job = state.jobCache[turn.job_id];
  const running = turn.status === 'running' || turn.status === 'pending';

  if (running) {
    const percent = job?.percent ?? turn.percent ?? 0;
    return `<div class="msg"><div class="card-report" data-job="${esc(turn.job_id)}">
      ${assistantHead(turn)}
      <div class="running">
        <div class="stage-line"><b data-role="stage">${esc(turn.stage || job?.stage || '正在启动')}</b><span data-role="percent">${percent}%</span></div>
        <div class="bar"><i data-role="bar" style="width:${percent}%"></i></div>
        <div class="detail" data-role="detail">${esc(turn.detail || '正在等待执行')}</div>
        <details><summary>执行日志（<span data-role="count">${(job?.events || []).length}</span> 条）</summary>
          <ol data-role="events">${(job?.events || []).map((e) => `<li><b>${esc(e.time)}</b> ${e.percent}% · ${esc(e.stage)} — ${esc(e.detail)}</li>`).join('')}</ol>
        </details>
      </div>
    </div></div>`;
  }

  if (turn.status === 'failed') {
    return `<div class="msg"><div class="card-report" data-job="${esc(turn.job_id)}">
      ${assistantHead(turn, '<span class="pill err">修改未生效</span>')}
      <div class="failed">${esc(turn.detail || '本次修改未成功，仍保留上一版研报。')}</div>
    </div></div>`;
  }

  if (!job) {
    return `<div class="msg"><div class="card-report" data-job="${esc(turn.job_id)}">
      ${assistantHead(turn, '<span class="pill err">内容不可读</span>')}
      <div class="failed">这一版正文暂时无法读取（产物可能已被清理）。</div>
    </div></div>`;
  }

  const body = job.正文 || '';
  const stats = [];
  if (job.生成模式 === 'revision') {
    const r = job.修订 || {};
    stats.push(`<span class="stat">${r.上一版汉字数 ? r.上一版汉字数 + ' → ' : ''}${r.本版汉字数 || '—'} 汉字</span>`);
  } else {
    stats.push(`<span class="stat">${body.replace(/[^\u4e00-\u9fff]/g, '').length.toLocaleString()} 汉字</span>`);
    if (job.降级) stats.push('<span class="pill warn">数据成稿</span>');
  }
  const fact = job.事实校验 || {};
  const warnings = (fact['警告'] || []).length;
  if (fact['通过'] === true) stats.push('<span class="pill ok">数字均可回溯</span>');
  else if (warnings) stats.push(`<span class="pill warn" title="报告中有数字未在证据包直接出现">事实校验提示 ${warnings}</span>`);
  const pdf = job.pdf_path
    ? `<a class="btn ghost small" href="/api/reports/${encodeURIComponent(turn.job_id)}/pdf" target="_blank" rel="noopener">下载 PDF ↓</a>`
    : '<span class="pill warn">PDF 未导出</span>';

  return `<div class="msg"><div class="card-report" data-job="${esc(turn.job_id)}">
    ${assistantHead(turn, `<b class="title">研报正文</b>${stats.join('')}<span class="spacer"></span>${pdf}`)}
    <div class="body"><div class="md">${renderMarkdown(body)}</div></div>
  </div></div>`;
}

function renderThread() {
  const box = $('#thread');
  const conv = state.thread;
  if (!conv) {
    box.innerHTML = welcomeHtml();
  } else {
    box.innerHTML = conv.turns.map((t) => userBubble(t) + assistantCard(t)).join('');
  }
  syncComposer();
}

function syncComposer() {
  const input = $('#input'), send = $('#send'), hint = $('#hint'), sugg = $('#suggest');
  const conv = state.thread;
  const turns = conv ? conv.turns : [];
  const last = turns[turns.length - 1];
  const running = !!last && (last.status === 'running' || last.status === 'pending');
  const busy = state.sending || running;

  input.disabled = busy;
  send.disabled = busy;
  hint.classList.toggle('busy', running);

  if (!conv) {
    input.placeholder = '描述你的研究需求，例如：比较美的集团、格力电器、海尔智家 2024 年的净利率';
    send.textContent = state.sending ? '正在提交…' : '生成研报';
    hint.textContent = '首轮将真实执行七层分析链路（Neo4j 检索 → 工具计算 → 大模型撰写）；生成后可继续提修改要求，系统会在上一版研报与证据包的基础上迭代出新版本。';
    sugg.innerHTML = '';
    return;
  }
  if (running) {
    send.textContent = '生成中…';
    hint.textContent = `${last.version} 正在生成，完成后可继续提修改要求。`;
    sugg.innerHTML = '';
    return;
  }
  send.textContent = state.sending ? '正在提交…' : '提交修改';
  input.placeholder = `继续提修改要求：系统将在 v${conv.current_version || 1} 的基础上修改，并保留历史版本…`;
  hint.textContent = `当前 v${conv.current_version || 1} · 每次修改都会带上「上一版正文 + 原始证据包 + 历史修改要求」重新修订，生成新版本并保留旧版。`;
  sugg.innerHTML = REVISION_CHIPS.map((c) => `<button type="button" class="chip" data-fill="${esc(c)}">${esc(c)}</button>`).join('');
}

/* ---------------- 轮询 ---------------- */
function stopPolling() {
  state.pollJobId = null;
  if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
}

function updateRunningCard(job) {
  const card = document.querySelector(`.card-report[data-job="${job.id}"]`);
  if (!card) return;
  const q = (role) => card.querySelector(`[data-role="${role}"]`);
  if (q('stage')) q('stage').textContent = job.stage || '执行中';
  if (q('percent')) q('percent').textContent = `${job.percent ?? 0}%`;
  if (q('bar')) q('bar').style.width = `${job.percent ?? 0}%`;
  if (q('detail')) q('detail').textContent = job.detail || '';
  const events = job.events || [];
  if (q('count')) q('count').textContent = events.length;
  const ol = q('events');
  if (ol && ol.children.length !== events.length) {
    ol.innerHTML = events.map((e) => `<li><b>${esc(e.time)}</b> ${e.percent}% · ${esc(e.stage)} — ${esc(e.detail)}</li>`).join('');
    ol.scrollTop = ol.scrollHeight;
  }
}

function pollJob(jobId) {
  stopPolling();
  state.pollJobId = jobId;
  const tick = async () => {
    if (state.pollJobId !== jobId) return;
    let job;
    try {
      job = await api(`/api/reports/${jobId}`);
    } catch (_) {
      state.pollTimer = setTimeout(tick, 2000);
      return;
    }
    if (job.status === 'completed') {
      state.pollJobId = null;
      state.jobCache[jobId] = job;
      if (state.cid) await openConversation(state.cid, { stay: true, scroll: 'bottom' });
      loadConversations();
      return;
    }
    updateRunningCard(job);
    state.pollTimer = setTimeout(tick, 900);
  };
  tick();
}

/* ---------------- 打开 / 新建会话 ---------------- */
function scrollThread(pos = 'bottom') {
  const box = $('#thread');
  if (pos === 'bottom') box.scrollTop = box.scrollHeight;
}

async function openConversation(cid, { stay = false, scroll = 'bottom' } = {}) {
  stopPolling();
  state.cid = cid;
  try { localStorage.setItem('jwzz_cid', cid); } catch (_) {}
  let conv;
  try {
    conv = await api(`/api/conversations/${cid}`);
  } catch (err) {
    if (!stay) { toast(err.message || '会话不存在', false); }
    state.cid = null;
    state.thread = null;
    try { localStorage.removeItem('jwzz_cid'); } catch (_) {}
    renderHeader(); renderThread(); renderConvList();
    return;
  }
  state.thread = conv;
  // 已完成轮次需要正文：按需拉取并缓存
  const missing = conv.turns.filter((t) => (t.status === 'completed' || t.status === 'failed') && !state.jobCache[t.job_id]);
  await Promise.all(missing.map(async (t) => {
    try { state.jobCache[t.job_id] = await api(`/api/reports/${t.job_id}`); } catch (_) {}
  }));
  renderHeader();
  renderThread();
  renderConvList();
  if (scroll) scrollThread(scroll);
  const last = conv.turns[conv.turns.length - 1];
  if (last && (last.status === 'running' || last.status === 'pending')) pollJob(last.job_id);
}

function newConversation() {
  stopPolling();
  state.cid = null;
  state.thread = null;
  try { localStorage.removeItem('jwzz_cid'); } catch (_) {}
  renderHeader();
  renderThread();
  renderConvList();
  $('#input').focus();
}

/* ---------------- 提交 ---------------- */
async function submitComposer(event) {
  event.preventDefault();
  const input = $('#input');
  const text = input.value.trim();
  if (text.length < 2) { toast('请至少输入 2 个字符', false); return; }
  if (state.sending) return;
  const conv = state.thread;
  const last = conv ? conv.turns[conv.turns.length - 1] : null;
  if (last && (last.status === 'running' || last.status === 'pending')) {
    toast('上一版还在生成中，请稍候', false);
    return;
  }
  state.sending = true;
  syncComposer();
  try {
    let res;
    if (conv) {
      res = await api(`/api/conversations/${conv.conversation_id}/messages`, { method: 'POST', body: { instruction: text } });
      toast(`已提交修改要求，正在基于 v${res.based_on ? String(res.based_on).replace('v', '') : ''} 生成 ${res.version}`);
    } else {
      res = await api('/api/reports', { method: 'POST', body: { question: text } });
      toast('已创建研究会话，七层链路开始执行');
    }
    input.value = '';
    state.sending = false;
    await openConversation(res.conversation_id, { stay: true, scroll: 'bottom' });
  } catch (err) {
    toast(err.message || '提交失败', false);
  } finally {
    state.sending = false;
    syncComposer();
  }
}

/* ---------------- 事件绑定 ---------------- */
document.addEventListener('click', (event) => {
  const fill = event.target.closest('[data-fill]');
  if (fill) {
    const input = $('#input');
    input.value = fill.dataset.fill;
    input.focus();
    input.selectionStart = input.value.length;
    return;
  }
  const convBtn = event.target.closest('.conv-item');
  if (convBtn) { openConversation(convBtn.dataset.cid); return; }
});

$('#newChat').addEventListener('click', newConversation);
$('#composer').addEventListener('submit', submitComposer);
$('#input').addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    submitComposer(event);
  }
});

/* ---------------- 启动 ---------------- */
(async function boot() {
  loadHealth();
  await loadConversations();
  let saved = null;
  try { saved = localStorage.getItem('jwzz_cid'); } catch (_) {}
  const deepLink = new URLSearchParams(location.search).get('cid');
  if (deepLink) saved = deepLink;   // 支持 ?cid=xxx 直达某个会话
  if (saved) {
    await openConversation(saved);
  } else {
    renderHeader();
    renderThread();
  }
})();
