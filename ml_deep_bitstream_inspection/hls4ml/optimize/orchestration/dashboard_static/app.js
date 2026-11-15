'use strict';
const $ = (selector) => document.querySelector(selector);
const state = { category: 'builds', filter: 'active', selected: null, tab: 'Overview', data: null, detail: null, log: null, cursor: null, action: null };
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}
function date(value) { return value ? new Date(value * 1000).toLocaleString() : 'Not recorded'; }
function age(value) {
  if (!value) return 'No timestamp';
  const seconds = Math.max(0, Date.now() / 1000 - value);
  if (seconds < 60) return `${Math.floor(seconds)} s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return new Date(value * 1000).toLocaleDateString();
}
function badge(value) {
  let style = '';
  if (/passed|accepted|complete|finished/.test(value)) style = 'good';
  if (/running|working|ready|synth|route|building/.test(value)) style = 'live';
  if (/provisional|pending|waiting|stale|paused|unknown|unconfirmed/.test(value)) style = 'warn';
  if (/failed|attention|blocked|quarantine/.test(value)) style = 'bad';
  return element('span', value.replaceAll('_', ' '), `badge ${style}`);
}
function link(file, text) {
  const a = element('a', text || file.name);
  a.href = `/file/${file.id}`;
  a.target = '_blank';
  a.rel = 'noopener';
  return a;
}
function button(text, callback, disabled = false) {
  const b = element('button', text);
  b.type = 'button';
  b.disabled = disabled;
  b.addEventListener('click', callback);
  return b;
}
async function api(path, body) {
  const options = body ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': state.data?.csrf || '' }, body: JSON.stringify(body) } : {};
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    if (response.status === 401) { $('#login').hidden = false; $('#app').hidden = true; }
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  return data;
}
function summary() {
  const data = state.data;
  const holder = $('#summary');
  holder.replaceChildren();
  const liveWorkers = data.workers.filter(w => !w.expired && w.status !== 'stopped');
  const worker = liveWorkers.at(-1) || data.workers.at(-1);
  const cards = [
    ['BUILD SIDE', `${data.build_confirmed || 0} jobs confirmed running`, `Shared capacity ${data.max_builds || 6}. ${Math.max(0, (data.build_observations || 0) - (data.build_confirmed || 0))} recorded stages have unconfirmed runners.`],
    ['BENCHMARK WORKER', worker ? `${worker.expired ? 'Booking expired' : worker.stale ? 'Heartbeat stale' : worker.status} · ${worker.stage || (worker.task ? worker.task.split('/').at(-1) : 'No active task')}` : 'No worker registered', worker ? `Cleanup ${date(worker.cleanup_at)} · deadline ${date(worker.deadline)} · heartbeat ${age(worker.heartbeat)}` : 'Book the GPU host, then run bench start.'],
    ['AGENT ACTIVITY', `${data.agents.length} agents working`, data.agents.length ? data.agents.at(-1).latest || data.agents.at(-1).name : 'No live local agent confirmed. Historical activity remains available.']
  ];
  for (const [label, value, note] of cards) {
    const card = element('div', null, 'card');
    card.append(element('span', label, 'eyebrow'), element('strong', value), element('small', note.slice(0, 260)));
    holder.append(card);
  }
  $('#warnings').replaceChildren();
  if (data.warnings.length) {
    const d = element('details', null, 'notice warning');
    d.append(element('summary', `${data.warnings.length} metadata warnings · some evidence may be stale`), element('pre', data.warnings.join('\n')));
    $('#warnings').append(d);
  }
}
function rows() {
  const query = $('#search').value.toLowerCase();
  const visible = state.data.rows.filter(r => r.category === state.category && (state.filter === 'all' || r.history === (state.filter === 'history')) && `${r.name} ${r.root} ${r.status} ${r.reason}`.toLowerCase().includes(query));
  $('#count').textContent = `${visible.length} entries`;
  $('#rows').replaceChildren();
  for (const row of visible) {
    const b = button('', () => select(row.id));
    b.className = 'row' + (row.id === state.selected ? ' selected' : '');
    const top = element('div', null, 'row-top');
    top.append(badge(row.device_failure ? 'device task failed' : row.paused ? 'paused' : row.status), element('span', age(row.modified), 'muted'));
    b.append(top, element('div', row.name, 'row-name'), element('div', row.reason || row.kind, 'row-sub'));
    if (row.agent_activity) b.append(element('div', 'Agent working · ' + row.agent_activity.slice(0, 150), 'row-sub'));
    $('#rows').append(b);
  }
  if (!visible.length) $('#rows').append(element('p', state.data.indexing ? 'Indexing shared evidence…' : 'No matching entries. Try History or All.', 'empty'));
}
async function select(id) {
  state.selected = id;
  state.log = null;
  state.cursor = null;
  rows();
  $('#detail').replaceChildren(element('p', 'Loading evidence…', 'empty'));
  try {
    const detail = await api(`/api/detail?id=${id}`);
    if (state.selected !== id) return;
    state.detail = detail;
    renderDetail();
  } catch (error) { $('#detail').replaceChildren(element('p', error.message, 'empty')); }
}
function renderDetail() {
  const row = state.detail.row;
  const holder = $('#detail');
  holder.replaceChildren();
  const head = element('div', null, 'detail-head');
  head.append(badge(row.device_failure ? 'device task failed' : row.paused ? 'paused' : row.status), element('h2', row.name), element('div', row.root, 'path'));
  const nav = element('nav', null, 'tabs');
  for (const tab of ['Overview', 'Attempts', 'Agent activity', 'Results']) {
    const b = button(tab, () => { state.tab = tab; state.log = null; renderDetail(); });
    b.className = tab === state.tab ? 'selected' : '';
    nav.append(b);
  }
  const content = element('div', null, 'detail-content');
  holder.append(head, nav, content);
  if (state.tab === 'Overview') overview(content);
  if (state.tab === 'Attempts') attempts(content);
  if (state.tab === 'Agent activity') activity(content);
  if (state.tab === 'Results') results(content);
}
function overview(holder) {
  const row = state.detail.row;
  holder.append(element('div', row.reason || 'No blocker reported by this controller.', row.device_failure ? 'notice error' : 'notice'));
  if (state.detail.progress?.length) {
    const d = element('details');
    d.open = true;
    d.append(element('summary', 'Current benchmark evidence (snapshot when selected)'), element('pre', state.detail.progress.join('\n')));
    holder.append(d);
  }
  const facts = [['Controller state', row.status], ['Worker stage', row.stage || 'No active worker stage recorded'], ['Agent', row.agent_activity || 'No active local agent confirmed'], ['Corrective attempts', row.used === null ? 'Not recorded' : `${row.used} used / ${row.limit ?? '?'} total`], ['Scientific admission', row.admission], ['Sessions passed', `${row.completed}${row.total !== null ? ' / ' + row.total : ''}`], ['Evidence updated', date(row.modified)], ['Control scope', row.control_kind === 'build' ? 'Whole build controller (all jobs in this group)' : 'This experiment']];
  const dl = element('dl');
  for (const [name, value] of facts) dl.append(element('dt', name), element('dd', value));
  holder.append(dl);
  if (row.error) {
    const d = element('details');
    d.append(element('summary', 'Last recorded failure (may belong to an earlier attempt)'), element('pre', row.error));
    holder.append(d);
  }
  if (row.parent) holder.append(button('Open parent campaign', () => select(row.parent)));
  if (row.control_kind && !row.history) {
    const actions = element('div', null, 'actions');
    const disabled = !state.data.controls;
    actions.append(button(row.paused ? 'Resume dispatch' : 'Pause dispatch', () => action(row.paused ? 'resume' : 'pause'), disabled));
    if (row.control_kind === 'campaign') {
      actions.append(button('Authorize retry', () => action('retry'), disabled || Boolean(row.retry_problem)));
      actions.append(button('Increase retry limit', () => action('limit'), disabled));
    }
    holder.append(actions, element('p', disabled ? 'Observation mode. Controls are disabled.' : 'Actions require a reason and are audited. Active work, bookings and correctness gates are preserved.', 'muted'));
    if (row.retry_problem) holder.append(element('p', 'Retry: ' + row.retry_problem, 'muted'));
  } else holder.append(element('p', 'Read-only evidence. No supported active controller actions.', 'muted'));
}
function attempts(holder) {
  if (!state.detail.attempts.length) holder.append(element('p', 'No normalized attempts. Original evidence is available under Results.', 'muted'));
  for (const item of state.detail.attempts) {
    const div = element('div', null, 'attempt');
    div.append(element('strong', item.name), badge(item.status));
    if (item.started) div.append(element('p', date(item.started), 'muted'));
    if (item.safe !== undefined) div.append(element('p', 'Safe cleanup: ' + String(item.safe), 'muted'));
    if (item.error) div.append(element('p', item.error));
    if (item.evidence) div.append(link(item.evidence, 'Open evidence'));
    holder.append(div);
  }
}
function activity(holder) {
  const agents = state.detail.row.agents;
  if (!agents.length) { holder.append(element('p', 'No recorded agent session for this entry. Build and task logs are under Results.', 'muted')); return; }
  holder.append(element('p', 'Public progress messages, commands and outputs. View-only; private reasoning is not displayed.', 'muted'));
  const toolbar = element('div', null, 'agent-toolbar');
  const selectAgent = element('select');
  selectAgent.setAttribute('aria-label', 'Agent session');
  for (const agent of [...agents].reverse()) {
    const option = element('option', `${agent.status} · ${agent.name}`);
    option.value = agent.id;
    selectAgent.append(option);
  }
  const prompt = element('div');
  const feed = element('div', null, 'activity');
  const note = element('p', '', 'muted');
  const more = button('Load next page', () => loadLog());
  const beginning = button('From beginning', () => { state.cursor = 0; feed.replaceChildren(); loadLog(); });
  const tail = button('Latest / follow', () => { state.cursor = null; feed.replaceChildren(); loadLog(); });
  toolbar.append(selectAgent, beginning, tail, more);
  holder.append(toolbar, prompt, note, feed);
  async function change() {
    const agent = agents.find(a => a.id === selectAgent.value);
    prompt.replaceChildren();
    if (agent.prompt) prompt.append(link(agent.prompt, 'Original instructions'));
    if (Object.keys(agent.decision).length) {
      const d = element('details');
      d.append(element('summary', 'Recorded decision'), element('pre', JSON.stringify(agent.decision, null, 2)));
      prompt.append(d);
    }
    feed.replaceChildren();
    state.log = agent.log?.id;
    state.cursor = null;
    state.logFeed = feed;
    state.logNote = note;
    if (state.log) await loadLog();
    else note.textContent = 'Log not available.';
  }
  selectAgent.addEventListener('change', change);
  change();
}
async function loadLog() {
  if (!state.log) return;
  const id = state.log;
  try {
    const page = await api(`/api/log?id=${id}${state.cursor === null ? '' : '&cursor=' + state.cursor}`);
    if (state.log !== id || !state.logFeed?.isConnected) return;
    if (page.reset) state.logFeed.replaceChildren();
    state.cursor = page.cursor;
    state.logNote.textContent = `${page.cursor.toLocaleString()} / ${page.total.toLocaleString()} bytes read · updated ${age(page.updated)} · ${page.truncated ? 'bounded page' : 'from beginning'}`;
    for (const event of page.events) {
      const div = element('div', null, 'agent-event');
      if (event.type === 'command') {
        const d = element('details');
        d.append(element('summary', event.text + (event.exit_code !== null && event.exit_code !== undefined ? ` [exit ${event.exit_code}]` : '')), element('pre', event.output || '(No output recorded)'));
        div.append(d);
      } else div.append(element('p', event.text));
      state.logFeed.append(div);
    }
    while (state.logFeed.children.length > 300) state.logFeed.firstChild.remove();
  } catch (error) { if (state.logNote) state.logNote.textContent = error.message; }
}
function results(holder) {
  const artifacts = state.detail.artifacts;
  holder.append(element('div', `Admission: ${state.detail.row.admission}. Existing reports retain their original measurement scope and qualifications.`, 'notice'));
  if (state.detail.statistics?.length) {
    holder.append(element('h3', 'Recorded statistics'));
    const scroll = element('div', null, 'table-scroll');
    const table = element('table');
    const header = element('tr');
    const columns = ['variant', 'input', 'round', 'metric', 'count', 'median', 'p95', 'unit'];
    for (const name of columns) header.append(element('th', name));
    table.append(header);
    for (const record of state.detail.statistics) {
      const tr = element('tr');
      for (const name of columns) tr.append(element('td', record[name] ?? '—'));
      table.append(tr);
    }
    scroll.append(table);
    holder.append(scroll, element('p', 'Up to 200 source statistics rows. Rounds, units and counts are retained; no new aggregation is performed.', 'muted'));
  }
  const pdfs = artifacts.filter(a => a.name.endsWith('.pdf'));
  if (pdfs.length) {
    holder.append(element('h3', 'Reports'));
    const selectPdf = element('select');
    selectPdf.setAttribute('aria-label', 'Report PDF');
    for (const pdf of pdfs) { const option = element('option', pdf.name); option.value = pdf.id; selectPdf.append(option); }
    const frame = element('iframe');
    frame.title = 'Report PDF';
    frame.src = `/file/${pdfs[0].id}`;
    selectPdf.addEventListener('change', () => { frame.src = `/file/${selectPdf.value}`; });
    holder.append(selectPdf, element('p', 'Use the PDF viewer to download or open the original report.', 'muted'), frame);
    for (const pdf of pdfs) { const p = element('p'); p.append(link(pdf)); holder.append(p); }
  }
  const figures = artifacts.filter(a => /\.(png|jpg|jpeg|webp)$/i.test(a.name));
  if (figures.length) {
    holder.append(element('h3', 'Figures'));
    const gallery = element('div', null, 'figures');
    for (const file of figures.slice(0, 48)) {
      const fig = element('figure');
      const a = link(file, '');
      a.textContent = '';
      const img = element('img');
      img.src = `/file/${file.id}`;
      img.alt = file.name;
      img.loading = 'lazy';
      a.append(img);
      fig.append(a, element('figcaption', file.name));
      gallery.append(fig);
    }
    holder.append(gallery);
  }
  holder.append(element('h3', 'Data, logs and original evidence'));
  const search = element('input');
  search.type = 'search';
  search.placeholder = 'Filter files (statistics, verification, log…)';
  search.setAttribute('aria-label', 'Filter evidence');
  const list = element('ul', null, 'file-list');
  function files() {
    list.replaceChildren();
    for (const file of artifacts.filter(a => a.path.toLowerCase().includes(search.value.toLowerCase()))) {
      const li = element('li');
      if (file.kind === 'agent_log') continue;
      li.append(link(file), element('div', file.path, 'path'));
      list.append(li);
    }
  }
  search.addEventListener('input', files);
  holder.append(search, list, element('p', `${artifacts.length} catalogued files (bounded to ${state.detail.artifact_limit}). Generated work trees are not recursively indexed.`, 'muted'));
  files();
}
function action(name) {
  state.action = name;
  $('#action-title').textContent = { pause: 'Pause dispatch', resume: 'Resume dispatch', retry: 'Authorize a retry', limit: 'Increase total retry limit' }[name];
  $('#action-explanation').textContent = { pause: 'Stops new dispatch for this controller. Running work continues.', resume: 'Allows the existing controller to dispatch eligible work. All validation and ownership checks still apply.', retry: 'Returns a safely stopped failed campaign to its existing repair workflow. It does not mark any validation as passed.', limit: 'Raises the total allowed corrective attempts. Already-used attempts and failed evidence are preserved. This does not itself retry the campaign.' }[name];
  $('#limit-label').hidden = name !== 'limit';
  $('#new-limit').value = (state.detail.row.limit || 0) + 1;
  $('#reason').value = '';
  $('#action-error').textContent = '';
  $('#action-dialog').showModal();
}
$('#action-form').addEventListener('submit', async event => {
  event.preventDefault();
  const submit = event.submitter;
  submit.disabled = true;
  try {
    await api('/api/action', { id: state.selected, action: state.action, value: Number($('#new-limit').value), reason: $('#reason').value, version: state.detail.row.version, request_id: crypto.randomUUID() });
    $('#action-dialog').close();
    await refresh();
    await select(state.selected);
  } catch (error) { $('#action-error').textContent = error.message; }
  finally { submit.disabled = false; }
});
$('#cancel-action').addEventListener('click', () => $('#action-dialog').close());
$('#categories').addEventListener('click', event => {
  if (!event.target.dataset.category) return;
  state.category = event.target.dataset.category;
  for (const b of $('#categories').children) b.classList.toggle('selected', b === event.target);
  rows();
});
$('#filters').addEventListener('click', event => {
  if (!event.target.dataset.filter) return;
  state.filter = event.target.dataset.filter;
  for (const b of $('#filters').children) b.classList.toggle('selected', b === event.target);
  rows();
});
$('#search').addEventListener('input', rows);
async function refresh() {
  try {
    state.data = await api('/api/overview');
    $('#login').hidden = true;
    $('#app').hidden = false;
    const stale = state.data.updated_at && Date.now() / 1000 - state.data.updated_at > 30;
    $('#connection').textContent = state.data.indexing ? 'Indexing…' : `${stale ? 'Stale snapshot' : 'Connected'} · ${age(state.data.updated_at)} · ${state.data.controls ? 'controls enabled' : 'read-only'}`;
    summary();
    rows();
    window.dispatchEvent(new Event('dashboard-refresh'));
    if (state.selected && state.tab === 'Overview' && !$('#action-dialog').open) {
      const row = state.data.rows.find(r => r.id === state.selected);
      if (row && state.detail) { state.detail.row = row; renderDetail(); }
    }
    if (state.log && state.tab === 'Agent activity') await loadLog();
  } catch (error) { $('#connection').textContent = 'Disconnected · ' + error.message; }
}
async function login(token) {
  try { await api('/api/login', { token }); $('#login-error').textContent = ''; await refresh(); }
  catch (error) { $('#login').hidden = false; $('#login-error').textContent = error.message; }
}
$('#login-form').addEventListener('submit', event => { event.preventDefault(); login($('#token').value); });
const token = new URLSearchParams(location.hash.slice(1)).get('token');
if (token) { history.replaceState(null, '', location.pathname); login(token); }
else refresh();
setInterval(refresh, 5000);
