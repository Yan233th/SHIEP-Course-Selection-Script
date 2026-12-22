import {$, api, notice, running, state} from './common.js';
import {initCatalog} from './catalog.js';
import {initSettings} from './settings.js';
import {initBoard} from './board.js';

let currentOnly = false;
const cancelButtons = document.querySelectorAll('[data-close]');

function sync() {
  catalog.sync();
  settings.sync();
  board.sync();
  for (const button of cancelButtons) button.disabled = state.busy;
}

async function task(status, title, work) {
  if (state.busy || running()) return;
  state.busy = true;
  sync();
  notice(status, title);
  try {
    await work();
  } catch (error) {
    notice(status, error.message, 'error');
  } finally {
    state.busy = false;
    sync();
  }
}

function update(config, action, preferred) {
  const sameTerm = action === 'network' && config.projectId === state.config.projectId &&
    config.semesterId === state.config.semesterId;
  state.config = config;
  state.account = config.accounts.find(a => a.label === preferred) ?? config.accounts[0] ?? null;
  state.inquiry = !!config.inquiry && (!state.account || state.inquiry);
  if (action === 'plan') state.edits.clear();
  if (action !== 'plan' && !sameTerm) {
    state.catalogs.clear();
    state.counts.clear();
    notice('catalog-status');
  }
  $('environment').textContent = config.demo ? '本地模拟教务' :
    '学校教务' + (config.semesterId ? ' · 学期 ' + config.semesterId : '');
  settings.render(action);
  catalog.render();
  sync();
}

async function save(data) {
  if (state.edits.size && !['plan', 'network'].includes(data.action)) {
    throw new Error('修改账号前，请先保存或撤销待选修改。');
  }
  const config = await api('config', data);
  update(config, data.action, data.action === 'account' ? data.label.trim() : state.account?.label);
}

function savePlan() {
  return save({action: 'plan', edits: [...state.edits.values()]});
}

const settings = initSettings({task, save, savePlan});
const catalog = initCatalog({
  task, savePlan, edited: sync,
  discard() {
    state.edits.clear();
    catalog.redraw(false);
    sync();
  },
  review() {
    currentOnly = true;
    location.hash = 'run';
  },
});
const board = initBoard({
  task, savePlan, refreshCounts: () => catalog.redraw(false),
  changed(ended) {
    if (!state.config) {
      // A broken TOML file must not prevent stopping a running selection.
      $('run-page').hidden = !state.run;
      return;
    }
    sync();
    if (ended) {
      for (const course of state.run?.courses ?? []) {
        state.counts.set(course.id, {enrolled: null, limit: null});
      }
      catalog.redraw(false);
      notice('catalog-status', '选课已结束，点击「刷新余量」查看最新人数。');
    }
    catalog.loadDemo();
  },
});

function route() {
  const section = location.hash.slice(1);
  const page = ['settings', 'run', 'courses'].includes(section) ? section :
    state.config.accounts.length || state.config.inquiry ? 'courses' : 'settings';
  for (const link of document.querySelectorAll('nav a')) {
    const name = link.hash.slice(1);
    $(name + '-page').hidden = name !== page;
    if (name === page) {
      document.title = link.textContent;
      link.setAttribute('aria-current', 'page');
    } else link.removeAttribute('aria-current');
  }
  if (page === 'run') {
    if (currentOnly && !running()) board.showPreview(new Set([state.account?.label]));
    else board.visit();
  } else board.closeDetail();
  if (page === 'courses') catalog.loadDemo();
  currentOnly = false;
  window.scrollTo(0, 0);
}

// Percentage radii resolve against each axis separately. Use one length for both.
const corners = new ResizeObserver(entries => {
  for (const {target, borderBoxSize: [box]} of entries) {
    target.style.setProperty('--short-side', Math.min(box.inlineSize, box.blockSize) + 'px');
  }
});
for (const node of document.querySelectorAll('dialog, textarea')) {
  corners.observe(node, {box: 'border-box'});
}
document.addEventListener('beforetoggle', ({target, newState}) => {
  if (!target.hasAttribute('popover')) return;
  if (newState === 'open') corners.observe(target, {box: 'border-box'});
  else corners.unobserve(target);
}, true);

for (const button of cancelButtons) {
  const dialog = button.closest('dialog');
  button.onclick = () => dialog.close();
  dialog.onbeforetoggle = event => {
    if (event.newState === 'open') dialog.closedBy = 'any';
  };
  dialog.oninput = () => { dialog.closedBy = 'closerequest'; };
  dialog.oncancel = event => {
    if (state.busy) event.preventDefault();
  };
}
window.addEventListener('beforeunload', event => {
  if (!state.edits.size) return;
  event.preventDefault();
  event.returnValue = true;
});

try {
  update(await api('config'));
  window.addEventListener('hashchange', route);
  route();
} catch (error) {
  notice('fatal', '无法初始化页面。' + error.message, 'error');
}
board.connect();
