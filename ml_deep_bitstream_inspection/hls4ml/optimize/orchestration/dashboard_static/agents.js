'use strict';

const conversationState = {
  role: 'build',
  filter: 'messages',
  build: { cursor: 0, events: [], draft: '', pending: null },
  gpu: { cursor: 0, events: [], draft: '', pending: null },
  loading: false,
  sending: false
};

function matchesConversationFilter(record) {
  const kind = record.type || record.kind;
  if (conversationState.filter === 'all') {
    return true;
  }
  const isMessage = ['user_message', 'agent_message', 'message', 'result'].includes(kind);
  if (conversationState.filter === 'messages') {
    return isMessage;
  }
  return isMessage && kind !== 'user_message' &&
    (['build', 'gpu'].includes(record.sender) ||
      (!record.sender && ['agent_message', 'result'].includes(kind)));
}

function conversationEvent(record) {
  // Render public events only. Never dump arbitrary event objects or private
  // reasoning, even if a future producer adds fields to its API response.
  const kind = record.type || record.kind;
  const messages = ['user_message', 'agent_message', 'message', 'result', 'status'];
  const tools = ['tool', 'command', 'command_execution', 'tool_result'];
  if (!messages.includes(kind) && !tools.includes(kind)) {
    return null;
  }
  const div = element('div', null, 'conversation-event');
  const sender = record.sender || (kind === 'user_message' ? 'user' : conversationState.role + ' agent');
  div.append(element('div', `${sender} · ${date(record.at || record.timestamp)}`, 'muted'));
  if (tools.includes(kind)) {
    const details = element('details');
    details.append(element('summary', record.command || record.name || 'Tool activity'));
    details.append(element('pre', record.output || record.text || 'No public output recorded.'));
    div.append(details);
  } else {
    div.append(element('p', record.text || record.message || ''));
  }
  return div;
}

function renderConversation() {
  const holder = $('#conversation');
  const nearBottom = holder.scrollTop + holder.clientHeight >= holder.scrollHeight - 60;
  holder.replaceChildren();
  const cached = conversationState[conversationState.role];
  for (const record of cached.events) {
    if (!matchesConversationFilter(record)) {
      continue;
    }
    const node = conversationEvent(record);
    if (node) {
      holder.append(node);
    }
  }
  if (!holder.children.length) {
    holder.append(element('p', 'No activity matches this filter yet.', 'muted'));
  }
  if (nearBottom) {
    holder.scrollTop = holder.scrollHeight;
  }
}

function conversationStatus(value) {
  if (typeof value === 'string') {
    return value;
  }
  if (!value || typeof value !== 'object') {
    return 'No agent status recorded.';
  }
  const parts = [value.status || value.phase || 'unknown'];
  for (const field of ['host', 'reason', 'message', 'error']) {
    if (typeof value[field] === 'string') {
      parts.push(value[field]);
    }
  }
  const at = value.heartbeat || value.at || value.updated_at;
  if (typeof at === 'number') {
    parts.push('updated ' + age(at));
  }
  if (value.current_message) {
    parts.push('message ' + value.current_message);
  }
  if (typeof value.last_progress_at === 'number') {
    parts.push('last progress ' + age(value.last_progress_at));
  }
  if (typeof value.deadline === 'number') {
    parts.push('deadline ' + date(value.deadline));
  }
  return parts.join(' · ');
}

async function loadConversation() {
  if (conversationState.loading || !$('#agents-panel').open || !state.data) {
    return;
  }
  conversationState.loading = true;
  const role = conversationState.role;
  const cached = conversationState[role];
  try {
    const page = await api(`/api/agent/conversation?role=${role}&after=${cached.cursor}`);
    if (page.reset) {
      cached.events = [];
    }
    cached.events.push(...(page.events || []));
    cached.events = cached.events.slice(-300);
    cached.cursor = page.cursor;
    cached.status = page.status;
    if (role === conversationState.role) {
      $('#conversation-status').textContent = conversationStatus(page.status);
      renderConversation();
    }
  } catch (error) {
    if (role === conversationState.role) {
      $('#conversation-status').textContent = error.message;
    }
  } finally {
    conversationState.loading = false;
  }
}

function updateMessagingControls() {
  if (!state.data) {
    return;
  }
  $('#agents-panel').hidden = !state.data.agent_messaging;
  const select = $('#message-campaign');
  const previous = select.value;
  select.replaceChildren();
  const general = element('option', 'General instruction');
  general.value = '';
  select.append(general);
  for (const row of state.data.rows.filter(row => row.kind === 'campaign')) {
    const option = element('option', row.name);
    option.value = row.id;
    select.append(option);
  }
  if ([...select.options].some(option => option.value === previous)) {
    select.value = previous;
  }
  const disabled = !state.data.controls || conversationState.sending;
  $('#message-send').disabled = disabled;
  $('#message-text').disabled = disabled;
  $('#message-campaign').disabled = disabled;
  if (!state.data.controls) {
    $('#message-status').textContent = 'Observation mode: messages cannot be submitted.';
  }
  loadConversation();
}

$('#agents-panel').addEventListener('toggle', loadConversation);
$('#conversation-more').addEventListener('click', loadConversation);
$('#conversation-filter').addEventListener('change', event => {
  conversationState.filter = event.target.value;
  renderConversation();
});
window.addEventListener('dashboard-refresh', updateMessagingControls);
$('#agent-roles').addEventListener('click', event => {
  const role = event.target.dataset.role;
  if (!role || conversationState.sending) {
    return;
  }
  conversationState[conversationState.role].draft = $('#message-text').value;
  conversationState.role = role;
  $('#message-text').value = conversationState[role].draft;
  $('#message-status').textContent = '';
  for (const tab of $('#agent-roles').children) {
    tab.classList.toggle('selected', tab.dataset.role === role);
  }
  renderConversation();
  $('#conversation-status').textContent = conversationStatus(conversationState[role].status);
  loadConversation();
});

$('#message-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (conversationState.sending || !state.data?.controls) {
    return;
  }
  const role = conversationState.role;
  const cached = conversationState[role];
  const text = $('#message-text').value.trim();
  const campaignId = $('#message-campaign').value || null;
  if (!text) {
    return;
  }
  // Reuse the same request ID after an ambiguous network error. Retrying the
  // button must not queue duplicate work when the first receipt was lost.
  if (!cached.pending || cached.pending.text !== text || cached.pending.campaign_id !== campaignId) {
    cached.pending = {
      role,
      text,
      campaign_id: campaignId,
      request_id: crypto.randomUUID()
    };
  }
  conversationState.sending = true;
  updateMessagingControls();
  $('#message-status').textContent = 'Submitting to the agent queue…';
  try {
    const result = await api('/api/agent/message', cached.pending);
    $('#message-status').textContent = `${result.status || 'queued'} · ${result.id}. This is a queue receipt, not confirmation of execution.`;
    cached.pending = null;
    cached.draft = '';
    $('#message-text').value = '';
    await loadConversation();
  } catch (error) {
    $('#message-status').textContent = error.message + ' The draft is retained; retrying uses the same request ID.';
  } finally {
    conversationState.sending = false;
    updateMessagingControls();
  }
});
