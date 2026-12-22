import {$, api, button, el, meta, notice, running, splitIds, state} from './common.js';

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
  network.elements.proxy.placeholder = config.hasProxy ? '已配置，留空保留原地址' : 'socks5://127.0.0.1:1080';
  $('proxy-hint').textContent = config.demo
    ? '演示模式只暂存设置，模拟教务始终直连。'
    : '填写运行脚本的机器能访问的 SOCKS5 或 HTTP 代理地址。';
  showProxy();
}

function appendTable(table) {
  const row = el('div');
  const pid = el('input'), name = el('input');
  pid.placeholder = '课表 ID';
  pid.setAttribute('aria-label', '课表 ID');
  pid.required = true;
  pid.value = table?.profileId ?? '';
  name.placeholder = '名称（可选）';
  name.setAttribute('aria-label', '课表名称');
  name.value = table?.name ?? '';
  row.append(pid, name, button('移除', '移除这张课表', () => row.remove()));
  $('tables').append(row);
  return pid;
}

function openEditor(account, isInquiry) {
  editing = account;
  inquiry = isInquiry;
  form.reset();
  notice('edit-status');
  $('editor-title').textContent = (editing ? '编辑' : '添加') + (inquiry ? '查询账号' : '选课账号');
  form.elements.label.value = account?.label ?? (inquiry ? '查询账号' : '');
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
    form.elements[key].placeholder = account?.configured ? '已配置，留空保留' : 'Cookie 值';
  }
  $('cookie-hint').textContent = state.config.demo
    ? '演示环境只接受模拟账号，请勿填写真实 Cookie。'
    : '仅填写对应的 Cookie 值。凭据写入服务器上的 config.toml，不回显。';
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
      descriptions.length ? '课表　' + descriptions.join('　/　') : '未设置课表'));
    const result = checks.get(label);
    const status = el('span', 'note', result?.message ?? (user.configured ? '尚未验证' : '缺少 Cookie'));
    if (result) status.dataset.level = result.status === 'valid' ? 'success' : 'error';
    actions.append(
      button('验证', '验证' + user.label, () => validate({label})),
      button('编辑', '编辑' + user.label, () => editAccount(user.label, isInquiry)),
    );
    row.append(info, status, actions);
    return row;
  }

  function validate(payload) {
    task('validation', '正在验证登录状态…', async () => {
      const results = await api('validate', payload);
      for (const result of results) checks.set(result.label, result);
      renderAccounts();
      const valid = results.filter(r => r.status === 'valid').length;
      notice('validation', meta('验证完成', valid + ' / ' + results.length + ' 通过'));
    });
  }

  function sync() {
    const locked = state.busy || running();
    for (const node of document.querySelectorAll('#settings-page button, #editor button:not([data-close])')) {
      node.disabled = locked;
    }
    $('validate-all').disabled = locked || (!state.config.accounts.length && !state.config.inquiry);
    $('save-pending').hidden = !state.edits.size || running();
    $('config-hint').textContent = running() ? '选课运行结束后即可修改设置。'
      : state.edits.size ? '修改账号前，请先保存待选课程。'
      : state.config.demo ? '本地演示用临时配置，服务重启后还原。请勿填写真实凭据。'
      : '设置和待选课程保存到服务器上的 config.toml，命令行会读取同一份配置。';
  }

  function writeAccount(data) {
    task('edit-status', '正在保存…', async () => {
      await save(data);
      dialog.close();
      notice('validation', data.action.startsWith('remove') ? '已删除账号' : '已保存账号');
    });
  }

  function savePending() {
    return task('validation', '正在保存…', async () => {
      await savePlan();
      notice('validation', '已保存待选课程');
    });
  }

  async function editAccount(label, isInquiry) {
    if (state.edits.size) {
      if (!confirm('修改账号前需要保存所有账号的待选修改。保存并继续？')) return;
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
    if (confirm('删除“' + editing.label + '”的账号配置' + (inquiry ? '？' : '及全部待选课程？'))) {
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
      if (!confirm('移除或更改课表 ID 会同时移除 ' + count + ' 门待选课程。继续保存？')) return;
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
    task('settings-status', '正在保存…', async () => {
      await save({action: 'network', ...data});
      notice('settings-status', state.config.demo ? '已暂存设置'
        : data.useProxy ? '已保存，后续教务请求将使用代理' : '已保存，后续教务请求将直连');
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
