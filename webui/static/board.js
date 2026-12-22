import {$, api, capacity, checkCounts, coursesFor, el, meta, notice, running, state} from './common.js';

const states = {running: '运行中', stopping: '正在停止', stopped: '已停止', finished: '已结束', error: '运行异常'};
const tones = {
  queued: 'waiting', stopped: 'waiting', sending: 'sending', retry: 'retry', waiting: 'retry',
  selected: 'success', already: 'success', unknown: 'unknown',
};
const outcomes = {
  full: '名额已满', selected: '选课成功', already: '已经选过', expired: '登录失效', conflict: '选课冲突',
  unavailable: '教务系统暂不可用', limited: '请求过快', unknown: '结果待确认', closed: '选课未开放',
  rejected: '提交未通过', network: '连接失败', tls: 'TLS 连接失败', proxy: '代理连接失败',
};
const tone = status => tones[status] ?? 'failed';
const receiptTone = code => ['limited', 'unavailable'].includes(code) ? 'retry' : tone(code);
const selected = new Set();
const cells = [];
const summaries = [];
const anchored = 'popoverTargetElement' in HTMLButtonElement.prototype && CSS.supports('position-area: top');
let plans = [], preview = false, logLimit;

function attemptCount({status, attempts}) {
  if (status === 'sending') return '第 ' + attempts + ' 次尝试';
  if (attempts) return '已尝试 ' + attempts + ' 次';
  return ['queued', 'waiting'].includes(status) ? '' : '未提交';
}

function attemptOffset(item) {
  return item.attempts - item.receipts.length - Number(item.status === 'sending');
}

function detailLine(left, right, className = '') {
  const line = el('p', className ? 'detail-line ' + className : 'detail-line');
  if (left) line.append(el('span', '', left));
  if (right) line.append(el('span', 'note', right));
  return line;
}

function runResult(item) {
  const result = el('div', 'detail-result');
  const {receipts, status} = item;
  const offset = attemptOffset(item);
  // Stopping or starting another submission leaves the last result intact.
  const last = receipts.at(-1);
  const current = status === last || (status === 'retry' && ['full', 'limited', 'unavailable'].includes(last));
  if (!current) result.append(detailLine(item.message, attemptCount(item), 'current'));
  let end = receipts.length;
  while (end > 0) {
    const code = receipts[end - 1];
    let start = end - 1;
    while (start > 0 && receipts[start - 1] === code) start--;
    const range = start + 1 === end ? offset + end : (offset + start + 1) + '–' + (offset + end);
    const latest = current && end === receipts.length;
    result.append(detailLine(latest ? item.message : outcomes[code] ?? '未选中',
      '第 ' + range + ' 次', latest ? 'current' : 'note'));
    end = start;
  }
  if (offset > 0) result.append(el('p', 'note', '仅显示最近 ' + receipts.length + ' 次结果'));
  return result;
}

function seatResult(item) {
  const {left, count} = capacity(item);
  const seats = left === null ? '余量未知' : left ? '剩余 ' + left + ' 个名额' : '名额已满';
  return detailLine(seats, count, 'detail-result current');
}

function renderDetail(panel, item) {
  const info = meta(item.teacher, item.credits != null ? item.credits + ' 学分' : '', item.type);
  const title = el('strong', '', item.name || '课程 ID ' + item.id);
  const context = detailLine(meta(item.label, item.table || item.profileId),
    item.name ? '课程 ID ' + item.id : '', 'detail-context');
  panel.replaceChildren(title);
  if (info || item.no) panel.append(detailLine(info, item.no && '课程序号 ' + item.no));
  panel.append(item.status ? runResult(item) : seatResult(item), context);
}

const keepStopVisible = new ResizeObserver(entries => {
  if ($('stop').hidden) return;
  const button = $('stop').getBoundingClientRect();
  for (const {target} of entries) {
    const box = target.getBoundingClientRect();
    if (box.left < button.right && box.right > button.left &&
        box.top < button.bottom && box.bottom > button.top) {
      target.style.positionArea = 'bottom';
    }
  }
});

function courseDetail(strip, item) {
  const panel = el('div', 'course-detail');
  if (anchored) {
    panel.popover = 'auto';
    strip.popoverTargetElement = panel;
    panel.onbeforetoggle = event => {
      if (event.newState === 'open') {
        renderDetail(panel, item);
        if (running()) keepStopVisible.observe(panel);
      } else {
        keepStopVisible.unobserve(panel);
        panel.style.positionArea = '';
      }
    };
  } else {
    panel.hidden = true;
    strip.setAttribute('aria-expanded', 'false');
    strip.onclick = () => {
      panel.hidden = !panel.hidden;
      strip.setAttribute('aria-expanded', String(!panel.hidden));
      if (!panel.hidden) renderDetail(panel, item);
    };
  }
  return panel;
}

function closeDetail(nextFocus = null) {
  const panel = anchored && $('run-page').querySelector(':popover-open');
  if (panel && !panel.parentElement.contains(nextFocus)) panel.hidePopover();
}

function paint({cell, strip, dots}, item) {
  cell.dataset.tone = tone(item.status ?? 'queued');
  const result = item.status ? meta(item.message, attemptCount(item)) : capacity(item).text;
  strip.setAttribute('aria-label', meta(item.name || '课程 ID ' + item.id, item.teacher, result));
  if (!dots || (item.status === 'sending' && dots.childElementCount)) return;
  const offset = attemptOffset(item);
  dots.replaceChildren();
  if (offset > 0) dots.append('+' + offset);
  item.receipts.forEach((code, i) => {
    const dot = el('i');
    dot.dataset.tone = receiptTone(code);
    dot.title = '第 ' + (offset + i + 1) + ' 次 · ' + (outcomes[code] ?? '未选中');
    dots.append(dot);
  });
}

function updateCourse(patch, index) {
  const course = state.run.courses[index];
  Object.assign(course, patch);
  paint(cells[index], course);
  const {panel} = cells[index];
  if (anchored ? panel.matches(':popover-open') : !panel.hidden) {
    panel.querySelector('.detail-result').replaceWith(runResult(course));
  }
}

function groupBy(items, field) {
  const groups = new Map();
  for (const item of items) {
    if (!groups.has(item[field])) groups.set(item[field], []);
    groups.get(item[field]).push(item);
  }
  return groups;
}

function buildBoard(container, courses, live) {
  const elements = new Map();
  container.replaceChildren();
  const accounts = groupBy(courses, 'label');
  if (live) summaries.length = 0;
  for (const [label, items] of accounts) {
    const block = el('section', 'account-block');
    const header = el('div', 'account-head');
    if (live) header.append(el('strong', '', label));
    else {
      const box = el('input'), check = el('label', 'check');
      box.type = 'checkbox';
      box.value = label;
      box.checked = selected.has(label);
      box.onchange = () => {
        if (box.checked) selected.add(label);
        else selected.delete(label);
        updateSelection();
      };
      check.append(box, label);
      header.append(check);
    }
    const count = el('span', 'note', items.length + ' 门');
    if (live && accounts.size > 1) summaries.push({items, count});
    header.append(count);
    block.append(header);
    for (const [profile, rows] of groupBy(items, 'profileId')) {
      const row = el('section', 'table-row');
      const title = el('h3', '', rows[0].table || profile);
      title.title = '课表 ID ' + profile;
      const list = el('ul', 'course-list');
      for (const item of rows) {
        const cell = el('li', 'course-cell'), strip = el('button', 'course-strip');
        strip.append(el('strong', '', item.name || 'ID ' + item.id), el('span', 'teacher', item.teacher ?? ''));
        cell.append(strip);
        const dots = live ? el('span', 'attempts') : null;
        if (dots) {
          dots.setAttribute('aria-hidden', 'true');
          cell.append(dots);
        }
        const panel = courseDetail(strip, item);
        cell.append(panel);
        elements.set(item, {cell, strip, panel, dots});
        paint(elements.get(item), item);
        list.append(cell);
      }
      row.append(title, list);
      block.append(row);
    }
    container.append(block);
  }
  if (live) {
    cells.length = 0;
    for (const course of courses) cells.push(elements.get(course));
  }
}

function chosen() {
  return plans.filter(c => selected.has(c.label));
}

function sync() {
  const disabled = state.busy || running() || !chosen().length;
  $('start').disabled = disabled || !state.connected || !$('missing').hidden;
  $('submit-run').disabled = $('start').disabled;
  $('check-all').disabled = disabled;
  $('run-options').inert = $('preview').inert = state.busy;
  $('last-run').hidden = !state.run;
  $('stop').hidden = !running();
  $('stop').disabled = state.run?.state === 'stopping';
  $('new-run').hidden = running() || !state.config;
  $('run-link').toggleAttribute('data-running', running());
}

function updateSelection() {
  $('availability').hidden = true;
  for (const box of $('preview').querySelectorAll('input')) {
    box.checked = selected.has(box.value);
    box.closest('.account-block').toggleAttribute('data-disabled', !box.checked);
  }
  const labels = new Set(plans.map(c => c.label));
  const count = new Set(chosen().map(c => c.label)).size;
  $('plan-count').textContent = meta(count + ' 个账号', chosen().length + ' 门课');
  $('all-option').hidden = labels.size <= 1;
  $('all-accounts').checked = count === labels.size;
  $('all-accounts').indeterminate = count > 0 && count < labels.size;
  $('run-options').hidden = !plans.length;
  $('idle').hidden = !!plans.length;
  const missing = state.config.accounts.filter(a => selected.has(a.label) && !a.configured);
  $('missing').hidden = !missing.length;
  $('missing-users').textContent = missing.map(a => a.label).join('、');
  sync();
}

function updateMode() {
  $('mode-help').textContent = $('endless').checked
    ? '选课还没开放时自动等待，名额已满时继续尝试。'
    : '各课表轮流提交，名额已满时不再重试。';
}

function showPreview(scope) {
  if (running()) return showLive();
  closeDetail();
  preview = true;
  notice('run-message');
  $('live').hidden = true;
  $('prepare').hidden = false;
  plans = state.config.accounts.flatMap(coursesFor);
  selected.clear();
  for (const item of plans) {
    if (!scope || scope.has(item.label)) selected.add(item.label);
  }
  buildBoard($('preview'), plans, false);
  updateSelection();
  updateMode();
}

function report(items, node) {
  const totals = {pending: 0, success: 0, failed: 0, skipped: 0, unknown: 0, stopped: 0};
  for (const item of items) {
    if (['queued', 'sending', 'retry', 'waiting'].includes(item.status)) totals.pending++;
    else if (item.status === 'stopped') totals.stopped++;
    else if (item.status === 'unknown') totals.unknown++;
    else if (tone(item.status) === 'success') totals.success++;
    else if (!item.attempts) totals.skipped++;
    else totals.failed++;
  }
  const text = meta('已选 ' + totals.success + ' / ' + items.length,
    totals.pending ? '待处理 ' + totals.pending : '', totals.failed ? '未选中 ' + totals.failed : '',
    totals.skipped ? '未提交 ' + totals.skipped : '',
    totals.unknown ? '待确认 ' + totals.unknown : '', totals.stopped ? '已停止 ' + totals.stopped : '');
  if (node.textContent !== text) node.textContent = text;
  return totals;
}

function summary() {
  const totals = report(state.run.courses, $('progress'));
  for (const {items, count} of summaries) report(items, count);
  if (totals.unknown) {
    notice('run-message', '有 ' + totals.unknown + ' 门课的结果待确认。重新提交前，请先到教务系统核对。', 'unknown');
  }
  if ($('run-output').open) showLog();
}

function showLog() {
  const log = $('log');
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
  log.textContent = state.run?.log.join('\n') || '等待选课结果…';
  if (atEnd) log.scrollTop = log.scrollHeight;
}

function updateLegend() {
  const live = running();
  const visible = new Set();
  if (!live) {
    for (const item of state.run.courses) {
      visible.add(tone(item.status));
      if ($('show-attempts').checked) for (const code of item.receipts) visible.add(receiptTone(code));
    }
  }
  for (const node of document.querySelectorAll('.legend span')) {
    node.hidden = !live && !visible.has(node.dataset.tone);
    if (node.dataset.tone === 'waiting') node.textContent = live ? '排队' : '已停止';
    if (node.dataset.tone === 'retry') node.textContent = live ? '等待重试' : '暂时失败';
  }
}

function showLive() {
  const run = state.run;
  if (!run) return;
  if (preview) closeDetail();
  preview = false;
  $('prepare').hidden = true;
  $('live').hidden = false;
  $('run-state').textContent = states[run.state];
  updateLegend();
  $('run-time').textContent = meta(run.endless ? '持续抢课' : '普通选课',
    run.started.slice(11, 19) + (run.ended ? ' – ' + run.ended.slice(11, 19) : ' 开始'));
  notice('run-message', run.state === 'error' ? '运行异常，请核对选课结果。' : '', 'error');
  summary();
  sync();
}

function showCheck() {
  const courses = chosen();
  let available = 0, full = 0;
  $('check-results').replaceChildren(...courses.map(item => {
    const seats = capacity(item);
    if (seats.left > 0) available++;
    if (seats.left === 0) full++;
    const row = el('div', 'check-row');
    const course = el('div', 'check-course');
    course.append(el('strong', '', item.name || '课程 ID ' + item.id));
    if (item.teacher) course.append(el('span', '', item.teacher));
    row.append(course, el('span', 'note', meta(item.label, item.table, item.name && 'ID ' + item.id)),
      el('span', 'note', seats.count), el('span', '', seats.text));
    return row;
  }));
  $('check-summary').textContent = meta('有余量 ' + available, '已满 ' + full, '未知 ' + (courses.length - full - available));
  $('availability').hidden = false;
  $('availability').open = true;
}

export function initBoard({task, savePlan, changed, refreshCounts}) {
  $('run-page').addEventListener('focusin', event => closeDetail(event.target));
  $('all-accounts').onchange = event => {
    selected.clear();
    if (event.target.checked) for (const item of plans) selected.add(item.label);
    updateSelection();
  };
  $('endless').onchange = updateMode;
  $('last-run').onclick = showLive;
  $('new-run').onclick = () => showPreview(new Set(state.run.courses.map(c => c.label)));
  $('show-attempts').onchange = event => {
    $('tasks').classList.toggle('no-dots', !event.target.checked);
    updateLegend();
  };
  $('run-output').ontoggle = () => { if ($('run-output').open) showLog(); };
  $('check-all').onclick = () => task('run-message', '正在检查待选课程…', async () => {
    const courses = chosen();
    await checkCounts(courses, {label: state.config.inquiry ? null : courses[0].label});
    showCheck();
    refreshCounts();
    notice('run-message');
  });
  $('start').onclick = () => {
    const courses = chosen();
    $('confirm-title').textContent = (state.config.demo ? '模拟提交 ' : '向学校教务提交 ') + courses.length + ' 门课';
    $('confirm-list').replaceChildren(...Array.from(groupBy(courses, 'label'), ([label, items]) =>
      el('p', '', meta(label, new Set(items.map(c => c.profileId)).size + ' 张课表', items.length + ' 门课'))));
    const dirty = state.edits.size > 0;
    $('confirm-detail').textContent = (dirty ? '先保存所有待选修改。' : '') +
      ($('endless').checked ? '将持续等待开放和余量。' : '') +
      (state.config.demo ? '本次仅发送到本地模拟教务。' : '提交会实际选课，停止运行不会撤销已选课程。');
    $('submit-run').textContent = dirty ? '保存并提交' : '确认提交';
    notice('confirm-status');
    $('confirm-run').showModal();
  };
  $('confirm-form').onsubmit = event => {
    event.preventDefault();
    const labels = [...new Set(chosen().map(c => c.label))];
    const data = {labels, endless: $('endless').checked, previous: state.run?.id ?? null};
    task('confirm-status', '正在提交…', async () => {
      if (state.edits.size) await savePlan();
      await api('runs', data);
      $('confirm-run').close();
      notice('confirm-status');
      if (state.run && state.run.id !== data.previous) showLive();
    });
  };
  $('stop').onclick = async () => {
    $('stop').disabled = true;
    try {
      await api('runs/' + state.run.id + '/stop', {});
    } catch (error) {
      notice('run-message', error.message, 'error');
      sync();
    }
  };

  function connect() {
    const events = new EventSource('/api/events');
    events.onerror = () => {
      state.connected = false;
      notice('connection', '运行连接中断，正在重新连接。', 'error');
      sync();
    };
    events.onmessage = event => {
      const data = JSON.parse(event.data);
      if ('run' in data) {
        const old = state.run;
        const wasRunning = running();
        state.connected = true;
        notice('connection');
        if (data.run && old?.id === data.run.id) {
          // Keep each course and its button in place across snapshots of the same run.
          data.run.courses.forEach(updateCourse);
          data.run.courses = old.courses;
        } else if (data.run) buildBoard($('tasks'), data.run.courses, true);
        state.run = data.run;
        logLimit = data.logLimit;
        if (state.run && (running() || !preview || old?.id !== state.run.id)) {
          if ($('confirm-run').open) $('confirm-run').close();
          showLive();
        } else if (!state.run && old && state.config) showPreview();
        changed(wasRunning && !running());
        return;
      }
      if (data.runId !== state.run?.id) return;
      updateCourse(data.patch, data.index);
      if (data.line) {
        state.run.log.push(data.line);
        if (state.run.log.length > logLimit) state.run.log.shift();
      }
      summary();
    };
  }

  return {
    sync, connect, showPreview, closeDetail,
    visit() {
      if (running() || (state.run && !preview)) showLive();
      else showPreview(preview && plans.length ? new Set(selected) : null);
    },
  };
}
