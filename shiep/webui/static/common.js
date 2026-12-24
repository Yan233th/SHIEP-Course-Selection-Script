export const $ = id => document.getElementById(id);
export function el(tag, className = '', text = '') {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

export function button(text, title, click) {
  const node = el('button', 'link', text);
  node.type = 'button';
  node.title = title;
  node.setAttribute('aria-label', title);
  node.onclick = click;
  return node;
}

export function notice(id, text = '', level = '') {
  $(id).textContent = text;
  $(id).dataset.level = level;
}

export const meta = (...parts) => parts.filter(v => v != null && v !== '').join(' · ');
export const countLabel = (n, noun, space = ' ') => n + space + noun + (Number(n) === 1 ? '' : 's');
export const creditLabel = n => n == null ? '' : countLabel(n, 'credit', '\u00a0');
export const tableName = table => table.name || table.profileId;
export const splitIds = text => [...new Set(text.trim().split(/[\s,，]+/).filter(Boolean))];

export const state = {
  config: null, account: null,
  catalogs: new Map(), counts: {}, edits: new Map(),
  run: null, connected: false, busy: false, grouping: false,
};

export const running = () => ['running', 'stopping'].includes(state.run?.state);
export const planLocked = () => state.busy || running() || state.grouping;
export const hasInquiry = () => !!(state.config.inquiry.account && state.config.inquiry.semesterId);
// Saving settings replaces the config objects while drafts stay in this tab.
export const tableKey = (table, account = state.account) => JSON.stringify([account.label, table.profileId]);
export const ids = (table, account) => state.edits.get(tableKey(table, account))?.course_ids ?? table.course_ids;
export const choicesFor = item => item.choices ?? [item];
export const activeChoice = item => item.choices?.find(c => c.id === item.id) ?? item.choices?.[0] ?? item;

export function coursesFor(account) {
  return account.tables.flatMap(table => ids(table, account).map(entry => {
    const profileId = table.profileId;
    const rows = state.catalogs.get(account.label)?.get(profileId);
    const lesson = id => ({id, ...(rows?.get(id) ?? table.details[id])});
    const course = Array.isArray(entry) ? {choices: entry.map(lesson)} : lesson(entry);
    return {label: account.label, profileId, table: tableName(table), ...course};
  }));
}

export function capacity(course) {
  const {enrolled = null, limit = null} = state.counts[course.id] ?? {};
  const left = enrolled == null || limit == null ? null : Math.max(0, limit - enrolled);
  const count = enrolled == null ? (limit == null ? '' : 'Capacity ' + limit)
    : enrolled + (limit == null ? '' : ' of ' + limit) + ' enrolled';
  return {
    left, enrolled, limit, count,
    text: !hasInquiry() ? '' : left === null ? 'Unknown' : left ? left + ' left' : 'Full',
  };
}

export async function api(path, data) {
  const opts = data === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({revision: state.config?.revision, ...data}),
  };
  const response = await fetch('/api/' + path, opts);
  if (!response.ok) {
    const message = await response.text();
    throw new Error(response.status === 500 ? 'Server error. Check the terminal.' : message || 'Request failed');
  }
  return response.json();
}
