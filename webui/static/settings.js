import {$, api, button, countLabel, el, meta, notice, running, splitIds, state} from './common.js';

const form = $('editor'), dialog = $('account-dialog'), network = $('network');
const checks = new Map();
let editing, inquiry;

function showProxy() {
  const {useProxy, proxy} = network.elements;
  $('proxy-field').hidden = proxy.disabled = !useProxy.checked;
  proxy.required = useProxy.checked && !state.config.hasProxy;
}

function fillNetwork() {
  const config = state.config;
  network.elements.projectId.value = config.projectId;
  network.elements.semesterId.value = config.semesterId;
  network.elements.useProxy.checked = config.useProxy;
  network.elements.proxy.value = '';
  network.elements.proxy.placeholder = config.hasProxy ? 'Leave blank to keep' : 'socks5://127.0.0.1:1080';
  $('proxy-hint').textContent = config.demo
    ? 'Demo requests always stay local. Proxy settings reset on restart.'
    : 'Enter a SOCKS5 or HTTP proxy address the server can reach.';
  showProxy();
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

function openEditor(account, isInquiry) {
  editing = account;
  inquiry = isInquiry;
  form.reset();
  notice('edit-status');
  $('editor-title').textContent = (editing ? 'Edit ' : 'Add ') + (inquiry ? 'inquiry account' : 'account');
  form.elements.label.value = account?.label ?? (inquiry ? 'Inquiry account' : '');
  $('delete-account').hidden = !editing;
  $('editor-tables').hidden = inquiry;
  $('inquiry-profiles').hidden = !inquiry;
  form.elements.profiles.value = account?.profiles?.join(' ') ?? '';
  $('tables').replaceChildren();
  if (!inquiry) {
    for (const table of account?.tables ?? []) appendTable(table);
    if (!$('tables').childElementCount) appendTable();
  }
  for (const key of ['JSESSIONID', 'SERVERNAME']) {
    form.elements[key].placeholder = account?.configured ? 'Leave blank to keep' : 'Cookie value';
  }
  $('cookie-hint').textContent = state.config.demo
    ? 'Use demo accounts only. Never enter real cookies here.'
    : 'Enter only the cookie values. The server saves them in config.toml and keeps them hidden here.';
  dialog.showModal();
}

export function initSettings({task, save, savePlan}) {
  function renderAccounts() {
    const {accounts, inquiry} = state.config;
    $('accounts').replaceChildren(...accounts.map(user => accountRow(user, false)));
    $('inquiry').replaceChildren(...(inquiry ? [accountRow(inquiry, true)] : []));
    $('add-inquiry').hidden = $('no-inquiry').hidden = !!inquiry;
    $('no-accounts').hidden = !!accounts.length;
  }

  function accountRow(user, isInquiry) {
    const label = isInquiry ? null : user.label;
    const descriptions = isInquiry ? user.profiles : user.tables.map(t =>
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
      button('Edit', 'Edit ' + user.label, () => editAccount(user.label, isInquiry)),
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
    const locked = state.busy || running();
    for (const node of document.querySelectorAll('#settings-page button, #editor button:not([data-close])')) {
      node.disabled = locked;
    }
    $('validate-all').disabled = locked || (!state.config.accounts.length && !state.config.inquiry);
    $('save-pending').hidden = !state.edits.size || running();
    $('config-hint').textContent = running() ? 'You can edit settings when the run ends.'
      : state.edits.size ? 'Save your plan before editing accounts.'
      : state.config.demo ? 'Demo settings reset on restart. Never enter real credentials here.'
      : 'The web UI and CLI share the same plan and settings in config.toml on the server.';
  }

  function writeAccount(data) {
    task('edit-status', 'Saving…', async () => {
      await save(data);
      dialog.close();
      notice('validation', data.action.startsWith('remove') ? 'Account deleted' : 'Account saved');
    });
  }

  function savePending() {
    return task('validation', 'Saving…', async () => {
      await savePlan();
      notice('validation', 'Plan saved');
    });
  }

  async function editAccount(label, isInquiry) {
    if (state.edits.size) {
      if (!confirm('Save plan changes for all accounts before editing this account?')) return;
      await savePending();
      if (state.edits.size) return;
    }
    const account = isInquiry ? state.config.inquiry : state.config.accounts.find(user => user.label === label);
    openEditor(account, isInquiry);
  }

  $('validate-all').onclick = () => validate({});
  $('save-pending').onclick = savePending;
  $('add-account').onclick = () => editAccount(null, false);
  $('add-inquiry').onclick = () => editAccount(null, true);
  $('add-table').onclick = () => appendTable().focus();
  $('editor-tables').onclick = event => {
    if (event.target.matches('button')) dialog.closedBy = 'closerequest';
  };
  $('delete-account').onclick = () => {
    if (confirm('Delete “' + editing.label + '”' + (inquiry ? '?' : ' and its course plan?'))) {
      writeAccount({action: inquiry ? 'remove-inquiry' : 'remove', label: editing.label});
    }
  };
  dialog.onclose = () => form.reset();
  form.onsubmit = event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    data.action = inquiry ? 'inquiry' : 'account';
    data.previous = editing?.label;
    data.profiles = splitIds(data.profiles);
    data.tables = Array.from($('tables').children, row => ({
      profileId: row.children[0].value.trim(), name: row.children[1].value.trim(),
    }));
    const lost = editing?.tables?.filter(t =>
      t.course_ids.length && !data.tables.some(row => row.profileId === t.profileId));
    if (lost?.length) {
      const count = lost.reduce((sum, t) => sum + t.course_ids.length, 0);
      if (!confirm('This will remove ' + countLabel(count, 'course') + ' from the plan. Save changes?')) return;
      data.confirmRemoval = true;
    }
    writeAccount(data);
  };

  network.elements.useProxy.onchange = showProxy;
  network.oninput = () => notice('settings-status');
  network.onsubmit = event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(network));
    data.useProxy = network.elements.useProxy.checked;
    task('settings-status', 'Saving…', async () => {
      await save({action: 'network', ...data});
      notice('settings-status', state.config.demo ? 'Demo settings saved'
        : data.useProxy ? 'Saved. Requests will use the proxy.' : 'Saved. Requests will connect directly.');
    });
  };

  return {
    sync,
    render(action) {
      if (!action || action === 'network') fillNetwork();
      if (action !== 'plan') {
        checks.clear();
        notice('validation');
        renderAccounts();
      }
      sync();
    },
  };
}
