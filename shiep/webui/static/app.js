import {$, api, choicesFor, hasInquiry, planLocked, notice, running, state} from './common.js';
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
  if (planLocked()) return;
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

function update(config, {action, label, previous, tables} = {}) {
  const before = state.config?.inquiry;
  const serverChanged = state.config?.origin !== config.origin;
  if (serverChanged) {
    state.catalogs.clear();
    notice('catalog-status');
  }
  const {account, projectId, semesterId} = config.inquiry;
  let preferred = state.account?.label;
  if (action === 'account' && (previous === preferred || (!previous && tables.length))) {
    preferred = label.trim();
  }
  state.config = config;
  state.account = config.accounts.find(a => a.label === preferred)
    ?? config.accounts.find(a => a.tables.length) ?? config.accounts[0] ?? null;
  if (action === 'plan') state.edits.clear();
  if (action === 'account' || action === 'remove') {
    state.catalogs.delete(action === 'account' ? previous : label);
    notice('catalog-status');
  }
  if (serverChanged || !before || before.account !== account || before.projectId !== projectId || before.semesterId !== semesterId ||
      (action === 'account' && account === previous)) {
    state.counts = {};
    $('available').checked = false;
    notice('catalog-status');
  }
  const enabled = hasInquiry();
  $('check').hidden = $('check-all').hidden = $('seat-filter').hidden = !enabled;
  $('setup-seats').hidden = $('setup-check').hidden = enabled;
  $('environment').textContent = new URL(config.origin).host;
  $('environment').title = config.origin;
  settings.render(action, serverChanged);
  catalog.render();
  sync();
}

async function save(data) {
  if (state.edits.size && !['plan', 'inquiry', 'network'].includes(data.action)) {
    throw new Error('Save or discard changes to your plan before editing accounts.');
  }
  const config = await api('config', data);
  update(config, data);
}

function savePlan() {
  return save({action: 'plan', edits: [...state.edits.values()]});
}

function replaceCounts(counts, resetPage = false) {
  state.counts = counts;
  catalog.redraw(resetPage);
  board.refreshCounts();
}

async function checkCounts() {
  let counts = {};
  try {
    counts = await api('check', {});
  } finally {
    // A failed lookup leaves seats unknown across all accounts.
    notice('catalog-status');
    replaceCounts(counts);
  }
}

const settings = initSettings({task, save, savePlan});
const catalog = initCatalog({
  task, savePlan, checkCounts, replaceCounts, suggestTerm: settings.suggestTerm, edited: sync,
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
  task, savePlan, checkCounts,
  changed(ended) {
    if (!state.config) {
      // A broken TOML file must not prevent stopping a running selection.
      $('run-page').hidden = !state.run;
      return;
    }
    sync();
    if (ended && hasInquiry()) {
      for (const course of state.run?.courses ?? []) {
        if (course.attempts) for (const choice of choicesFor(course)) delete state.counts[choice.id];
      }
      catalog.redraw(false);
      notice('catalog-status', 'Run complete. Choose “Refresh seats” to get current counts.');
    }
  },
});

function route() {
  const section = location.hash.slice(1);
  const page = ['settings', 'run', 'courses'].includes(section) ? section :
    state.config.accounts.length ? 'courses' : 'settings';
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
  currentOnly = false;
  $('group-hint').hidden = !state.grouping || page === 'courses';
  window.scrollTo(0, 0);
  if (state.grouping && page === 'courses') $('selected').querySelector('.choice-picker input').focus();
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
  if (!state.edits.size && !$('selected').querySelector('.choice-picker :checked')) return;
  event.preventDefault();
  event.returnValue = true;
});

try {
  update(await api('config'));
  window.addEventListener('hashchange', route);
  route();
} catch (error) {
  notice('fatal', 'Could not load the page. ' + error.message, 'error');
}
board.connect();
