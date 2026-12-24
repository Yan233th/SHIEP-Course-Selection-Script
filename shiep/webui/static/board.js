import {$, activeChoice, api, capacity, choicesFor, countLabel, coursesFor, creditLabel, el,
        meta, notice, planLocked, running, state} from './common.js';

const states = {running: 'Running', stopping: 'Stopping', stopped: 'Stopped', finished: 'Finished', error: 'Run failed'};
const tones = {
  queued: 'waiting', stopped: 'waiting', sending: 'sending', retry: 'retry', waiting: 'retry',
  selected: 'success', already: 'success', verified: 'success', unknown: 'unknown',
};
const outcomes = {
  full: 'Course full', selected: 'Enrolled', already: 'Already enrolled', expired: 'Session expired', conflict: 'Course conflict',
  unavailable: 'Registrar unavailable', limited: 'Rate limited', unknown: 'Unconfirmed', closed: 'Enrollment closed',
  rejected: 'Declined', error: 'Request failed', network: 'Connection failed', tls: 'TLS connection failed', proxy: 'Proxy connection failed',
};
const rehearsalOutcomes = {...outcomes, verified: 'Verified', full: 'Simulated full course', conflict: 'Simulated conflict'};
const outcome = code => (state.run?.rehearsal ? rehearsalOutcomes : outcomes)[code];
const tone = status => tones[status] ?? 'failed';
const receiptTone = code => ['closed', 'limited', 'unavailable', 'network', 'error'].includes(code)
  || (state.run?.rehearsal && ['full', 'conflict'].includes(code)) ? 'retry' : tone(code);
const selected = new Set();
const cells = new WeakMap();
const summaries = [];
const anchored = 'popoverTargetElement' in HTMLButtonElement.prototype && CSS.supports('position-area: top');
let plans = [], preview = false, logLimit;

function attemptCount({status, attempts}) {
  if (status === 'sending') return 'Attempt ' + attempts;
  if (attempts) return countLabel(attempts, 'attempt');
  return ['queued', 'waiting'].includes(status) ? '' : 'Not submitted';
}

function attemptOffset(item) {
  return item.attempts - item.receipts.length - Number(item.status === 'sending');
}

function choiceNumber(item, attempt) {
  if (!item.choices) return '';
  const index = item.previous.findIndex(([end]) => end >= attempt);
  return 'Choice ' + (index < 0 ? item.previous.length + 1 : index + 1);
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
  const current = status === last || (last && (status === 'waiting' || status === 'retry'));
  if (!current) result.append(detailLine(item.message, attemptCount(item), 'current'));
  let end = receipts.length;
  while (end > 0) {
    const code = receipts[end - 1];
    let start = end - 1;
    const choice = choiceNumber(item, offset + end);
    while (start > 0 && receipts[start - 1] === code && choiceNumber(item, offset + start) === choice) start--;
    const range = start + 1 === end ? offset + end : (offset + start + 1) + '–' + (offset + end);
    const latest = current && end === receipts.length;
    result.append(detailLine(latest ? item.message : outcome(code) ?? 'Failed',
      meta(choice, '#' + range), latest ? 'current' : 'note'));
    end = start;
  }
  if (offset > 0) result.append(el('p', 'note', 'Showing the last ' + receipts.length + ' results'));
  return result;
}

function detailResult(item) {
  if (item.status) return runResult(item);
  const {left, count} = capacity(activeChoice(item));
  const seats = left === null ? 'Seats unknown' : left ? countLabel(left, 'seat') + ' left' : 'Course full';
  return detailLine(seats, count, 'detail-result current');
}

function renderDetail(panel, item) {
  const current = activeChoice(item);
  const info = meta(current.teacher, current.type, creditLabel(current.credits));
  const title = el('strong', '', current.name || 'Course ID ' + current.id);
  const context = detailLine(meta(item.label, item.table || item.profileId),
    current.name ? 'Course ID ' + current.id : '', 'detail-context');
  panel.replaceChildren(title);
  if (info || current.no) panel.append(detailLine(info, current.no && 'Course no. ' + current.no));
  if (item.choices) {
    const missing = item.choices.some(choice => choice.missing);
    item.choices.forEach((choice, index) => {
      const result = item.previous?.[index]?.[1];
      let status;
      if (!item.status) status = capacity(choice).text;
      else if (missing) status = choice.missing ? 'Not listed' : 'Found';
      else if (choice === current) status = outcome(item.status) ?? 'Current';
      else status = result ? outcome(result) : state.run.rehearsal ? 'Not tried' : 'Not submitted';
      panel.append(detailLine((index + 1) + '. ' + meta(choice.name, choice.teacher, choice.id),
        status, (missing ? choice.missing : choice === current) ? 'current' : 'note'));
    });
  }
  panel.append(detailResult(item), context);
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

function paint(item, detailsChanged = false) {
  const {cell, strip, panel, dots, position} = cells.get(item);
  const course = activeChoice(item);
  if (detailsChanged || strip.dataset.id !== course.id) {
    strip.dataset.id = course.id;
    strip.firstChild.textContent = course.name || 'ID ' + course.id;
    strip.lastChild.textContent = course.teacher ?? '';
    if (position) position.textContent = 'Choice ' + ((item.previous?.length ?? 0) + 1) + ' of ' + item.choices.length;
  }
  cell.dataset.tone = tone(item.status ?? 'queued');
  const result = item.status ? meta(item.message, attemptCount(item)) : capacity(course).text;
  strip.setAttribute('aria-label', meta(course.name || 'Course ID ' + course.id, course.teacher, position?.textContent, result));
  if (anchored ? panel.matches(':popover-open') : !panel.hidden) {
    if (position || detailsChanged) renderDetail(panel, item);
    else panel.querySelector('.detail-result').replaceWith(detailResult(item));
  }
  if (!dots || (item.status === 'sending' && dots.childElementCount)) return;
  const offset = attemptOffset(item);
  dots.replaceChildren();
  if (offset > 0) dots.append('+' + offset);
  item.receipts.forEach((code, i) => {
    const dot = el('i');
    dot.dataset.tone = receiptTone(code);
    dot.title = meta(choiceNumber(item, offset + i + 1), 'Attempt ' + (offset + i + 1), outcome(code) ?? 'Failed');
    dots.append(dot);
  });
}

function updateCourse(patch, index) {
  const course = state.run.courses[index];
  Object.assign(course, patch);
  paint(course, 'name' in patch || 'choices' in patch);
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
    const count = el('span', 'note', countLabel(items.length, 'course'));
    if (live && accounts.size > 1) summaries.push({items, count});
    header.append(count);
    block.append(header);
    for (const [profile, rows] of groupBy(items, 'profileId')) {
      const row = el('section', 'table-row');
      const title = el('h3', '', rows[0].table || profile);
      title.title = 'Table ID ' + profile;
      const list = el('ul', 'course-list');
      for (const item of rows) {
        const cell = el('li', 'course-cell'), strip = el('button', 'course-strip');
        strip.append(el('strong'), el('span', 'teacher'));
        cell.append(strip);
        const position = item.choices ? el('p', 'choice-position note') : null;
        if (position) cell.append(position);
        const dots = live ? el('span', 'attempts') : null;
        if (dots) {
          dots.setAttribute('aria-hidden', 'true');
          cell.append(dots);
        }
        const panel = courseDetail(strip, item);
        cell.append(panel);
        cells.set(item, {cell, strip, panel, dots, position});
        paint(item);
        list.append(cell);
      }
      row.append(title, list);
      block.append(row);
    }
    container.append(block);
  }
}

function chosen() {
  return plans.filter(c => selected.has(c.label));
}

function runOptions() {
  const labels = [...new Set(chosen().map(c => c.label))];
  return {labels, endless: $('endless').checked, previous: state.run?.id ?? null};
}

function sync() {
  const disabled = planLocked() || !chosen().length;
  $('start').disabled = disabled || !state.connected || !$('missing').hidden;
  $('rehearse').disabled = $('submit-run').disabled = $('start').disabled;
  $('check-all').disabled = disabled;
  $('run-options').inert = $('preview').inert = state.busy;
  $('last-run').hidden = !state.run;
  $('stop').hidden = !running();
  $('stop').disabled = state.run?.state === 'stopping';
  $('new-run').hidden = running() || !state.config;
  $('run-link').toggleAttribute('data-running', running());
}

function updateSelection() {
  notice('check-status');
  $('availability').hidden = true;
  for (const box of $('preview').querySelectorAll('input')) {
    box.checked = selected.has(box.value);
    box.closest('.account-block').toggleAttribute('data-disabled', !box.checked);
  }
  const labels = new Set(plans.map(c => c.label));
  const courses = chosen();
  const count = new Set(courses.map(c => c.label)).size;
  $('plan-count').textContent = meta(countLabel(count, 'account'), countLabel(courses.length, 'course'));
  $('all-option').hidden = labels.size <= 1;
  $('all-accounts').checked = count === labels.size;
  $('all-accounts').indeterminate = count > 0 && count < labels.size;
  $('run-options').hidden = !plans.length;
  $('idle').hidden = !!plans.length;
  const missing = state.config.accounts.filter(a => selected.has(a.label) && !a.configured);
  $('missing').hidden = !missing.length;
  $('missing-users').textContent = missing.map(a => a.label).join(', ');
  updateMode();
  sync();
}

function updateMode() {
  const limit = state.config.maxAttempts;
  const tries = limit === 1 ? 'once' : 'up to ' + limit + ' times';
  const grouped = chosen().some(item => item.choices);
  const policy = $('endless').checked
    ? 'Retry full courses and temporary errors without a limit.'
    : 'Try full courses ' + tries + (grouped ? ' before moving to the next choice.' : '.');
  $('mode-help').textContent = policy + (grouped ? ' Conflicts and restrictions skip ahead immediately.' : '');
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
}

function report(items, node) {
  const totals = {pending: 0, success: 0, failed: 0, skipped: 0, unknown: 0, stopped: 0};
  for (const item of items) {
    if (['queued', 'sending', 'retry', 'waiting'].includes(item.status)) totals.pending++;
    else if (item.status === 'stopped') totals.stopped++;
    else if (item.status === 'unknown') totals.unknown++;
    else if (tone(item.status) === 'success') totals.success++;
    else if (!item.attempts && !state.run.rehearsal) totals.skipped++;
    else totals.failed++;
  }
  const text = meta(totals.success + ' of ' + items.length + (state.run.rehearsal ? ' verified' : ' enrolled'),
    totals.pending ? totals.pending + ' pending' : '', totals.failed ? totals.failed + ' failed' : '',
    totals.skipped ? totals.skipped + ' not submitted' : '',
    totals.unknown ? totals.unknown + ' unconfirmed' : '', totals.stopped ? totals.stopped + ' stopped' : '');
  if (node.textContent !== text) node.textContent = text;
  return totals;
}

function summary() {
  const totals = report(state.run.courses, $('progress'));
  for (const {items, count} of summaries) report(items, count);
  if (totals.unknown) {
    notice('run-message', 'Check unconfirmed results in the university portal before retrying.', 'unknown');
  }
  if ($('run-output').open) showLog();
}

function showLog() {
  const log = $('log');
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
  log.textContent = state.run?.log.join('\n') || (state.run?.rehearsal ? 'Checking access…' : 'Waiting for enrollment results…');
  if (atEnd) log.scrollTop = log.scrollHeight;
}

function updateLegend() {
  const live = running();
  const {rehearsal} = state.run;
  const visible = new Set();
  if (!live) {
    for (const item of state.run.courses) {
      visible.add(tone(item.status));
      if ($('show-attempts').checked) for (const code of item.receipts) visible.add(receiptTone(code));
    }
  }
  for (const node of document.querySelectorAll('.legend span')) {
    node.hidden = !live && !visible.has(node.dataset.tone);
    if (node.dataset.tone === 'waiting') node.textContent = live ? 'Queued' : 'Stopped';
    if (node.dataset.tone === 'retry') node.textContent = live ? 'Retrying' : rehearsal ? 'Retried' : 'Retryable';
    if (node.dataset.tone === 'sending') node.textContent = rehearsal ? 'Rehearsing' : 'Submitting';
    if (node.dataset.tone === 'success') node.textContent = rehearsal ? 'Verified' : 'Enrolled';
    if (node.dataset.tone === 'failed') node.textContent = rehearsal ? 'Check failed' : 'Failed';
    if (node.dataset.tone === 'unknown' && rehearsal) node.hidden = true;
  }
}

function showLive() {
  const run = state.run;
  if (!run) return;
  if (preview) closeDetail();
  preview = false;
  $('prepare').hidden = true;
  $('live').hidden = false;
  $('run-state').textContent = meta(run.rehearsal ? 'Rehearsal' : '', states[run.state]);
  $('stop').textContent = run.rehearsal ? 'Stop rehearsal' : 'Stop run';
  $('new-run').textContent = run.rehearsal ? 'Review plan' : 'New run';
  $('last-run').textContent = run.rehearsal ? 'Last rehearsal' : 'Last run';
  $('attempts-label').textContent = run.rehearsal ? 'Simulated attempts' : 'Show attempts';
  updateLegend();
  const mode = run.rehearsal ? 'No courses submitted' : run.endless ? 'Keep trying' : 'Standard run';
  $('run-time').textContent = meta(run.origin !== state.config?.origin ? run.origin : '', mode,
    run.started.slice(11, 19) + (run.ended ? ' – ' + run.ended.slice(11, 19) : ''));
  const failure = run.rehearsal ? 'Rehearsal interrupted. No courses submitted.' : 'Run failed. Check the university portal.';
  notice('run-message', run.state === 'error' ? failure : '', 'error');
  summary();
  sync();
}

function showCheck() {
  const courses = chosen().flatMap(item => choicesFor(item).map((choice, index) => ({
    label: item.label, table: item.table, ...choice,
    position: item.choices ? 'Choice ' + (index + 1) + ' of ' + item.choices.length : '',
  })));
  let available = 0, full = 0;
  $('check-results').replaceChildren(...courses.map(item => {
    const seats = capacity(item);
    if (seats.left > 0) available++;
    if (seats.left === 0) full++;
    const row = el('div', 'check-row');
    const course = el('div', 'check-course');
    course.append(el('strong', '', item.name || 'Course ID ' + item.id));
    if (item.teacher) course.append(el('span', '', item.teacher));
    row.append(course, el('span', 'note', meta(item.label, item.table, item.position, item.name && 'ID ' + item.id)),
      el('span', 'note', seats.count), el('span', '', seats.text));
    return row;
  }));
  $('check-summary').textContent = meta(available + ' open', full + ' full', (courses.length - full - available) + ' unknown');
  $('availability').hidden = false;
  $('availability').open = true;
}

export function initBoard({task, savePlan, changed, checkCounts}) {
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
  $('check-all').onclick = () => task('check-status', 'Checking seats…', async () => {
    $('availability').hidden = true;
    await checkCounts();
    showCheck();
    notice('check-status');
  });
  $('rehearse').onclick = () => {
    if (state.run && !state.run.rehearsal &&
        !confirm('Replace the last run on this board with a rehearsal? No courses will be submitted.')) return;
    const data = runOptions();
    const edits = [...state.edits.values()].filter(edit => selected.has(edit.label));
    if (edits.length) data.edits = edits;
    task('check-status', 'Checking access…', async () => {
      await api('rehearsals', data);
      notice('check-status');
    });
  };
  $('start').onclick = () => {
    const courses = chosen();
    $('confirm-title').textContent = meta(new URL(state.config.origin).host, countLabel(courses.length, 'course'));
    $('confirm-list').replaceChildren(...Array.from(groupBy(courses, 'label'), ([label, items]) =>
      detailLine(label, meta(countLabel(new Set(items.map(c => c.profileId)).size, 'table'),
        countLabel(items.length, 'course')))));
    const dirty = state.edits.size > 0;
    $('confirm-detail').textContent = (dirty ? 'All plan changes will be saved first. ' : '') +
      'The run will wait for enrollment to open. Stopping won’t drop any courses.';
    $('submit-run').textContent = dirty ? 'Save and submit' : 'Submit';
    notice('confirm-status');
    $('confirm-run').showModal();
  };
  $('confirm-form').onsubmit = event => {
    event.preventDefault();
    if ($('submit-run').disabled || !$('confirm-run').open) return;
    const data = runOptions();
    task('confirm-status', 'Submitting…', async () => {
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
      notice('connection', 'Connection lost. Reconnecting…', 'error');
      sync();
    };
    events.onmessage = event => {
      const data = JSON.parse(event.data);
      if ('run' in data) {
        const old = state.run;
        const wasRunning = running();
        state.connected = true;
        notice('connection');
        // Static assets can update before a running server restarts.
        $('rehearse').hidden = !data.canRehearse;
        if (data.run && old?.id === data.run.id) {
          // Keep each course and its button in place across snapshots of the same run.
          data.run.courses.forEach(updateCourse);
          data.run.courses = old.courses;
        }
        state.run = data.run;
        if (state.run && old?.id !== state.run.id) buildBoard($('tasks'), state.run.courses, true);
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
    refreshCounts() {
      if (preview) plans.forEach(item => paint(item));
    },
    visit() {
      if (running() || (state.run && !preview)) showLive();
      else showPreview(preview && plans.length ? new Set(selected) : null);
    },
  };
}
