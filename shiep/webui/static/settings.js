import {$, api, button, countLabel, el, meta, notice, planLocked, running, state} from './common.js';

const form = $('editor'), dialog = $('account-dialog');
const inquiry = $('inquiry'), enrollment = $('enrollment'), network = $('network');
const checks = new Map();
const cookieNames = ['JSESSIONID', 'SERVERNAME'];
const cookieTabs = $('cookie-tabs').children;
const paste = $('cookie-header');
let editing;

function syncCookies(error = '') {
  const count = cookieNames.filter(key => form.elements[key].value.trim()).length;
  const complete = count === cookieNames.length;
  if (error && (count || editing?.configured)) paste.placeholder = 'Cookies unchanged. Paste again.';
  else if (complete) paste.placeholder = 'Both cookies detected. Paste to replace.';
  else if (count) paste.placeholder = 'Paste both cookies to replace.';
  else if (editing?.configured) paste.placeholder = 'Cookies saved. Paste to replace.';
  else paste.placeholder = 'Cookie header or rows from DevTools';
  notice('cookie-status', count ? countLabel(count, 'cookie') : '', complete && !error ? 'success' : '');
  notice('cookie-error', error, 'error');
}

function selectCookieTab(selected) {
  for (const tab of cookieTabs) {
    const active = tab === selected;
    tab.ariaSelected = String(active);
    tab.tabIndex = active ? 0 : -1;
    $(tab.getAttribute('aria-controls')).inert = !active;
  }
}

function fillCookies(text) {
  const values = new Map();
  // Request headers use name=value pairs. DevTools tables start with name and value columns.
  for (const row of text.split(/[;\r\n]/)) {
    const pair = row.trimStart().replace(/^cookie:\s*/i, '');
    const pos = pair.search(/[=\t]/);
    if (pos < 0) continue;
    const key = pair.slice(0, pos).trim();
    if (!cookieNames.includes(key)) continue;
    const value = (pair[pos] === '\t' ? pair.split('\t', 2)[1] : pair.slice(pos + 1)).trim();
    if (values.has(key) || !/^[\x21-\x7e]+$/.test(value) || /[",]/.test(value)) {
      return syncCookies('Check for invalid or duplicate cookie values.');
    }
    values.set(key, value);
  }
  if (values.size !== cookieNames.length) {
    return syncCookies('Include both JSESSIONID and SERVERNAME.');
  }
  for (const [key, value] of values) form.elements[key].value = value;
  syncCookies();
  if (!form.elements.label.value.trim()) form.elements.label.focus();
}

function fillInquiry(reset) {
  const {accounts, inquiry: saved} = state.config;
  const {account, projectId, semesterId} = inquiry.elements;
  const selected = account.value;
  account.replaceChildren(new Option('Off', ''), ...accounts.map(u => new Option(u.label, u.label)));
  if (saved.account && !accounts.some(u => u.label === saved.account)) {
    account.add(new Option(saved.account + ' (not found)', saved.account));
  }
  account.value = reset || (selected && !accounts.some(u => u.label === selected)) ? saved.account : selected;
  if (reset) {
    projectId.value = saved.projectId;
    semesterId.value = saved.semesterId;
  }
  semesterId.required = !!account.value;
  notice('inquiry-status');
}

function appendTable(table) {
  const row = el('div');
  const pid = el('input'), name = el('input');
  pid.placeholder = 'ID *';
  pid.setAttribute('aria-label', 'Table ID');
  pid.required = true;
  pid.value = table?.profileId ?? '';
  name.placeholder = 'Name';
  name.setAttribute('aria-label', 'Table name (optional)');
  name.value = table?.name ?? '';
  row.append(pid, name, button('Remove', 'Remove this table', () => row.remove()));
  $('tables').append(row);
  return pid;
}

function openEditor(account) {
  editing = account;
  form.reset();
  notice('edit-status');
  $('editor-title').textContent = editing ? 'Edit account' : 'Add account';
  form.elements.label.value = account?.label ?? '';
  $('delete-account').hidden = !editing;
  $('tables').replaceChildren();
  for (const table of account?.tables ?? []) appendTable(table);
  for (const key of cookieNames) {
    form.elements[key].placeholder = account?.configured ? 'Leave blank to keep' : '';
  }
  $('cookie-host').textContent = new URL(state.config.origin).host;
  selectCookieTab($('paste-tab'));
  syncCookies();
  dialog.showModal();
}

export function initSettings({task, save, savePlan}) {
  let beforeSuggestion;

  function suggestTerm(term) {
    const {projectId, semesterId} = inquiry.elements;
    const use = $('use-term');
    use.hidden = true;
    if (beforeSuggestion) {
      projectId.value = beforeSuggestion.projectId;
      semesterId.value = beforeSuggestion.semesterId;
      beforeSuggestion = null;
      notice('inquiry-status');
    }
    if (!term || (semesterId.value === term.semesterId && projectId.value === term.projectId)) return;
    function apply() {
      projectId.value = term.projectId;
      semesterId.value = term.semesterId;
      use.hidden = true;
      notice('inquiry-status', 'Detected from the catalog. Save to use these IDs.');
    }
    if (!semesterId.value && (!projectId.value || projectId.value === term.projectId)) {
      beforeSuggestion = {projectId: projectId.value, semesterId: semesterId.value};
      apply();
    } else {
      use.textContent = 'Use detected project ' + term.projectId + ' and semester ' + term.semesterId;
      use.onclick = apply;
      use.hidden = false;
    }
  }

  function renderAccounts() {
    const {accounts} = state.config;
    $('accounts').replaceChildren(...accounts.map(accountRow));
    $('no-accounts').hidden = !!accounts.length;
  }

  function accountRow(user) {
    const {label} = user;
    const descriptions = user.tables.map(t =>
      t.name ? t.name + ' (' + t.profileId + ')' : t.profileId);
    const row = el('div', 'account-row');
    const info = el('div'), actions = el('div', 'buttons');
    info.append(el('strong', '', user.label), el('p', 'meta',
      descriptions.length ? meta(...descriptions) : 'No tables'));
    const result = checks.get(label);
    const status = el('span', 'note', result?.message ?? (user.configured ? 'Not verified' : 'Missing cookies'));
    if (result) status.dataset.level = result.status === 'valid' ? 'success' : 'error';
    actions.append(
      button('Verify', 'Verify ' + user.label, () => validate({label})),
      button('Edit', 'Edit ' + user.label, () => editAccount(user.label)),
    );
    row.append(info, status, actions);
    return row;
  }

  function validate(payload) {
    task('validation', 'Verifying sessions…', async () => {
      const results = await api('validate', payload);
      for (const result of results) checks.set(result.label, result);
      renderAccounts();
      const valid = results.filter(r => r.status === 'valid').length;
      const total = countLabel(results.length, 'account');
      notice('validation', (valid === results.length ? total : valid + ' of ' + total) + ' verified');
    });
  }

  function sync() {
    const locked = planLocked();
    for (const node of document.querySelectorAll('#settings-page button, #editor button:not([data-close])')) {
      node.disabled = locked;
    }
    for (const node of form.querySelectorAll('input, textarea')) node.disabled = locked;
    $('validate-all').disabled = locked || !state.config.accounts.length;
    $('settings-note').hidden = state.grouping;
    $('save-pending').hidden = !state.edits.size || running();
    $('config-hint').textContent = running() ? 'You can edit settings when the run ends.'
      : state.edits.size ? 'Save your plan before editing accounts.'
      : 'The web UI and CLI share the same plan and settings in config.toml on the server.';
  }

  function writeAccount(data) {
    task('edit-status', 'Saving…', async () => {
      await save(data);
      dialog.close();
      notice('validation', data.action === 'remove' ? 'Account deleted' : 'Account saved');
    });
  }

  function savePending() {
    return task('validation', 'Saving…', async () => {
      await savePlan();
      notice('validation', 'Plan saved');
    });
  }

  async function editAccount(label) {
    if (state.edits.size) {
      if (!confirm('Save plan changes for all accounts before editing this account?')) return;
      await savePending();
      if (state.edits.size) return;
    }
    openEditor(state.config.accounts.find(user => user.label === label));
  }

  $('validate-all').onclick = () => validate({});
  $('save-pending').onclick = savePending;
  $('add-account').onclick = () => editAccount();
  for (const tab of cookieTabs) tab.onclick = () => selectCookieTab(tab);
  $('cookie-tabs').onkeydown = event => {
    let tab;
    if (event.key === 'Home') tab = cookieTabs[0];
    else if (event.key === 'End') tab = cookieTabs[1];
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      tab = event.target === cookieTabs[0] ? cookieTabs[1] : cookieTabs[0];
    } else return;
    event.preventDefault();
    selectCookieTab(tab);
    tab.focus();
  };
  $('cookies').oninput = event => {
    notice('edit-status');
    if (event.target !== paste) return syncCookies();
    // Only the two masked fields are submitted, even while their panel is inactive.
    const text = paste.value;
    if (!text) return;
    paste.value = '';
    fillCookies(text);
  };
  $('fetch-tables').onclick = () => task('edit-status', 'Fetching tables…', async () => {
    const tables = await api('tables', {
      previous: editing?.label,
      JSESSIONID: form.elements.JSESSIONID.value,
      SERVERNAME: form.elements.SERVERNAME.value,
    });
    const existing = new Set(Array.from($('tables').children, row => row.children[0].value.trim()));
    const added = tables.filter(t => !existing.has(t.profileId));
    for (const table of added) appendTable(table);
    notice('edit-status', added.length ? countLabel(added.length, 'table') + ' added'
      : tables.length ? 'All available tables are already listed.' : 'No tables found. You can add one by ID.');
  });
  $('add-table').onclick = () => appendTable().focus();
  $('editor-tables').onclick = event => {
    if (event.target.matches('button')) dialog.closedBy = 'closerequest';
  };
  $('delete-account').onclick = () => {
    const warning = editing.label === state.config.inquiry.account ? ' This will turn off seat counts.' : '';
    if (confirm('Delete “' + editing.label + '” and its course plan?' + warning)) {
      writeAccount({action: 'remove', label: editing.label});
    }
  };
  dialog.onclose = () => form.reset();
  form.onsubmit = event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    data.action = 'account';
    data.previous = editing?.label;
    data.tables = Array.from($('tables').children, row => ({
      profileId: row.children[0].value.trim(), name: row.children[1].value.trim(),
    }));
    const lost = editing?.tables?.filter(t =>
      t.course_ids.length && !data.tables.some(row => row.profileId === t.profileId));
    if (lost?.length) {
      const count = lost.reduce((sum, t) => sum + t.course_ids.flat().length, 0);
      if (!confirm('This will remove ' + countLabel(count, 'course') + ' from the plan. Save changes?')) return;
      data.confirmRemoval = true;
    }
    writeAccount(data);
  };

  inquiry.elements.account.onchange = () => {
    inquiry.elements.semesterId.required = !!inquiry.elements.account.value;
  };
  inquiry.oninput = event => {
    if (event.target !== inquiry.elements.account) beforeSuggestion = null;
    notice('inquiry-status');
  };
  inquiry.onsubmit = event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(inquiry));
    task('inquiry-status', 'Saving…', async () => {
      await save({action: 'inquiry', ...data});
      notice('inquiry-status', data.account ? 'Inquiry settings saved' : 'Seat counts are off');
    });
  };

  enrollment.oninput = () => notice('enrollment-status');
  enrollment.onsubmit = event => {
    event.preventDefault();
    const maxAttempts = enrollment.elements.maxAttempts.valueAsNumber;
    task('enrollment-status', 'Saving…', async () => {
      await save({action: 'enrollment', maxAttempts});
      notice('enrollment-status', 'Enrollment settings saved');
    });
  };

  network.oninput = () => notice('settings-status');
  network.onsubmit = event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(network));
    if (new URL(data.origin).origin !== new URL(state.config.origin).origin) {
      if (state.edits.size) return notice('settings-status', 'Save or discard your plan before switching servers.', 'error');
      if (state.config.hasCookies) {
        if (!confirm('Changing the server clears saved cookies for all accounts. Keep plans and continue?')) return;
        data.clearCookies = true;
      }
    }
    task('settings-status', 'Saving…', async () => {
      await save({action: 'network', ...data});
      notice('settings-status', 'Network settings saved');
    });
  };

  return {
    sync, suggestTerm,
    render(action, serverChanged) {
      if (!action || action === 'network') {
        network.elements.origin.value = state.config.origin;
        network.elements.proxy.value = state.config.proxy;
      }
      if (!action || action === 'enrollment') enrollment.elements.maxAttempts.value = state.config.maxAttempts;
      if (serverChanged || action === 'inquiry') {
        beforeSuggestion = null;
        $('use-term').hidden = true;
        fillInquiry(true);
      } else if (action === 'account' || action === 'remove') {
        fillInquiry(false);
      }
      if (!action || ['account', 'remove', 'network'].includes(action)) {
        checks.clear();
        notice('validation');
        renderAccounts();
      }
      sync();
    },
  };
}
