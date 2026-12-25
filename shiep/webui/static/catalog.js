import {$, api, button, capacity, choicesFor, countLabel, coursesFor, creditLabel, el, ids, meta, notice, planLocked,
        running, splitIds, state, tableKey, tableName} from './common.js';

const PAGE_SIZE = 40;
const expanded = new WeakSet();
const fields = ['id', 'no', 'name', 'teacher', 'type', 'credits', 'enrolled', 'limit'];
const profile = $('profile'), account = $('account'), search = $('search');
const toggleDetails = $('toggle-details');
let page = 0, visible = [];

function profiles() {
  return state.account?.tables ?? [];
}

function tableFor(pid) {
  return state.account?.tables.find(t => t.profileId === pid);
}

function populateProfiles() {
  const tables = profiles();
  const previous = profile.value;
  const options = tables.map(t => new Option(tableName(t), t.profileId));
  if (!tables.length) options.push(new Option('None', ''));
  if (tables.length > 1) options.unshift(new Option('All tables', ''));
  profile.replaceChildren(...options);
  if (options.some(o => o.value === previous)) profile.value = previous;
}

function filteredProfiles() {
  return profiles().filter(t => !profile.value || t.profileId === profile.value);
}

function rows() {
  const catalog = state.catalogs.get(state.account?.label);
  return filteredProfiles().flatMap(t => [...(catalog?.get(t.profileId)?.values() ?? [])]);
}

function matches(course, query) {
  if ($('available').checked && !(capacity(course).left > 0)) return false;
  if (!query) return true;
  const pos = query.indexOf('=');
  if (pos !== -1) {
    const key = query.slice(0, pos).trim();
    const value = ['enrolled', 'limit'].includes(key) ? capacity(course)[key] : course[key];
    return fields.includes(key) && String(value ?? '').toLowerCase().includes(query.slice(pos + 1).trim());
  }
  return [course.name, course.no, course.teacher, course.id, course.type].some(
    v => String(v).toLowerCase().includes(query));
}

function csvCell(value) {
  const text = String(value ?? '');
  const safe = /^[=+\-@\t\r\n]/.test(text) ? "'" + text : text;
  return '"' + safe.replaceAll('"', '""') + '"';
}

function exportCSV() {
  const keys = ['profileId', ...fields];
  const lines = visible.map(course => {
    const row = {...course, ...capacity(course)};
    return keys.map(key => csvCell(row[key])).join(',');
  });
  const url = URL.createObjectURL(new Blob(['\uFEFF', [keys.join(','), ...lines].join('\r\n')],
    {type: 'text/csv;charset=utf-8'}));
  const link = el('a');
  link.href = url;
  link.download = 'courses.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function syncActions(locked) {
  const planned = new Map(profiles().map(table => [table.profileId, new Set(ids(table).flat())]));
  for (const node of $('results').querySelectorAll('.action')) {
    const added = planned.get(node.dataset.profile)?.has(node.dataset.id);
    node.textContent = added ? 'Added' : 'Add';
    node.setAttribute('aria-pressed', String(!!added));
    node.setAttribute('aria-label', (added ? 'Remove from plan, ' : 'Add to plan, ') + node.dataset.description);
    node.disabled = locked;
  }
}

function setExpanded(course, open) {
  if (open) expanded.add(course);
  else expanded.delete(course);
}

function syncExpansion() {
  const allOpen = visible.length > 0 && visible.every(course => expanded.has(course));
  toggleDetails.ariaExpanded = String(allOpen);
  toggleDetails.textContent = allOpen ? 'Collapse all' : 'Expand all';
}

function courseInfo(title, subtitle, detail, identifiers) {
  const info = el('details', 'info'), summary = el('summary');
  summary.append(title, subtitle);
  const labels = el('p', 'meta identifiers');
  for (const value of identifiers) if (value) labels.append(el('span', '', value));
  info.append(summary, el('p', 'meta', detail), labels);
  return info;
}

function drawResults(reset = true) {
  if (reset) page = 0;
  const query = search.value.trim().toLowerCase();
  const all = rows();
  visible = all.filter(row => matches(row, query));
  const pages = Math.ceil(visible.length / PAGE_SIZE);
  page = Math.max(0, Math.min(page, pages - 1));
  const scope = filteredProfiles();
  const loaded = scope.filter(t => state.catalogs.get(state.account.label)?.has(t.profileId)).length;
  const count = all.length === visible.length ? visible.length : visible.length + ' of ' + all.length;
  $('count').textContent = loaded ? meta(count,
    loaded < scope.length ? loaded + ' of ' + scope.length + ' tables loaded' : '') : '';
  toggleDetails.disabled = $('export').disabled = !visible.length;
  syncExpansion();
  const empty = $('course-empty');
  empty.replaceChildren();
  if (!profiles().length) {
    const link = el('a', '', 'Settings');
    link.href = '#settings';
    empty.append(state.account ? 'Add a table for this account in ' : 'Add an account and a course table in ', link, '.');
  } else if (!loaded) {
    empty.textContent = 'Choose “Load courses” to browse the catalog, or add courses by ID.';
  } else if (!visible.length) {
    empty.textContent = all.length ? 'No matching courses.' : 'No courses in this table.';
  }

  const slice = visible.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  $('results').replaceChildren(...slice.map(course => {
    const {id, name, no, teacher, type, credits, profileId} = course;
    const seats = capacity(course);
    const row = el('li', 'row');
    const profileName = !profile.value ? tableName(tableFor(profileId)) : '';
    const info = courseInfo(el('span', 'course-name', name || 'Course ID ' + id),
      el('span', 'meta', meta(teacher, profileName, creditLabel(credits))), meta(type, seats.count),
      [name && 'Course ID ' + id, no && 'Course no. ' + no, 'Table ID ' + profileId]);
    info.open = expanded.has(course);
    info.ontoggle = () => {
      if (!info.isConnected || info.open === expanded.has(course)) return;
      setExpanded(course, info.open);
      syncExpansion();
    };
    const action = el('button', 'action');
    action.dataset.id = id;
    action.dataset.profile = profileId;
    action.dataset.description = meta(name, teacher, 'Course ID ' + id);
    row.append(info);
    if (seats.text) row.append(el('span', seats.left ? 'seats' : 'seats full', seats.text));
    row.append(action);
    return row;
  }));
  $('pagination').hidden = pages <= 1;
  $('page').textContent = (page + 1) + ' / ' + pages;
  $('prev').disabled = !page;
  $('next').disabled = page >= pages - 1;
  syncActions(planLocked());
}

function openIds() {
  const tables = state.account.tables;
  const select = $('ids-table');
  select.replaceChildren(...tables.map(t => new Option(meta(state.account.label, tableName(t)), t.profileId)));
  if (tableFor(profile.value)) select.value = profile.value;
  $('ids').value = '';
  notice('ids-status');
  $('ids-dialog').showModal();
}

// Leave rows in place during a drag. A group and its choices have separate lists.
function dragRow(event, row, from, finish) {
  const grip = event.currentTarget, list = row.parentElement;
  const rows = [...list.children], pane = $('selected');
  const scroller = getComputedStyle(pane).overflowY === 'auto' ? pane : document.scrollingElement;
  const events = new AbortController(), {signal} = events;
  let point, to = from, frame;

  function position({clientX, clientY}) {
    const hit = document.elementFromPoint(clientX, clientY);
    const index = rows.findIndex(item => item.contains(hit));
    return index < 0 ? from : index;
  }

  function preview() {
    cancelAnimationFrame(frame);
    const next = position(point);
    const area = pane.getBoundingClientRect(), bounds = list.getBoundingClientRect();
    if (next !== to) {
      rows[to].classList.remove('drop-before', 'drop-after');
      to = next;
      if (to !== from) rows[to].classList.add(to < from ? 'drop-before' : 'drop-after');
    }

    // A scroll event moves the marker even when the pointer stays at the edge.
    const {clientX: x, clientY: y} = point;
    if (x < bounds.left || x > bounds.right) return;
    const top = Math.max(0, area.top), bottom = Math.min(innerHeight, area.bottom);
    let delta = 0;
    if (y < top + 36 && bounds.top < top) delta = Math.max(-10, bounds.top - top);
    if (y > bottom - 36 && bounds.bottom > bottom) delta = Math.min(10, bounds.bottom - bottom);
    if (delta) frame = requestAnimationFrame(() => scroller.scrollBy(0, delta));
  }

  function end(e) {
    if (e.pointerId != null && e.pointerId !== event.pointerId) return;
    events.abort();
    cancelAnimationFrame(frame);
    rows[to].classList.remove('drop-before', 'drop-after');
    row.classList.remove('dragging');
    if (e.type === 'pointerup' && row.isConnected && !planLocked()) finish(point ? position(e) : null);
  }

  grip.setPointerCapture(event.pointerId);
  grip.addEventListener('pointermove', e => {
    if (e.pointerId !== event.pointerId) return;
    if (!point) {
      if (Math.hypot(e.clientX - event.clientX, e.clientY - event.clientY) < 5) return;
      row.classList.add('dragging');
      window.addEventListener('scroll', preview, {capture: true, signal});
    }
    point = e;
    preview();
  }, {signal});
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) document.addEventListener(type, end, {signal});
  for (const type of ['blur', 'resize', 'hashchange']) window.addEventListener(type, end, {signal});
  window.addEventListener('keydown', e => { if (e.key === 'Escape') end(e); }, {signal});
}

function reorderGrip(row, description, index, length, move) {
  let tapped;
  const grip = button('', 'Move ' + description + ', position ' + (index + 1) + ' of ' + length, e => {
    // Pointer capture also delivers a click after a cancelled drag. Keyboard clicks have no detail.
    if (e.detail && !tapped) return;
    const select = el('select', 'position');
    select.setAttribute('aria-label', 'Move ' + description + ' to position');
    for (let i = 1; i <= length; i++) select.add(new Option(String(i)));
    select.selectedIndex = index;
    select.onchange = () => move(select.selectedIndex);
    select.onblur = () => { select.remove(); grip.hidden = false; };
    select.onkeydown = e => {
      if (e.key !== 'Escape') return;
      select.blur();
      grip.focus();
    };
    grip.before(select);
    grip.hidden = true;
    select.focus();
    if (e.isTrusted) select.showPicker?.();
  });
  grip.className = 'grip';
  grip.title = 'Drag to reorder, click to choose a position, or use the arrow keys';
  grip.setAttribute('aria-keyshortcuts', 'ArrowUp ArrowDown Home End');
  grip.onkeydown = e => {
    const to = {ArrowUp: index - 1, ArrowDown: index + 1, Home: 0, End: length - 1}[e.key];
    if (to === undefined) return;
    e.preventDefault();
    if (to >= 0 && to < length && to !== index) move(to);
  };
  grip.onpointerdown = e => {
    if (e.button !== 0 || !e.isPrimary || planLocked()) return;
    tapped = false;
    dragRow(e, row, index, to => {
      tapped = to === null;
      if (!tapped && to !== index) move(to);
    });
  };
  return grip;
}

export function initCatalog({task, savePlan, checkCounts, replaceCounts, suggestTerm, discard, review, edited}) {
  function sync() {
    const locked = planLocked();
    const tables = state.account?.tables ?? [];
    const hasCourses = tables.some(t => ids(t).length);
    $('add-ids').disabled = locked || !tables.length;
    $('query').disabled = locked || !tables.length;
    const hasCatalog = filteredProfiles().some(t => state.catalogs.get(state.account.label)?.get(t.profileId)?.size);
    $('check').disabled = locked || !(hasCourses || hasCatalog);
    $('review').textContent = running() ? 'View run' : 'Review';
    $('review').disabled = !running() && (!hasCourses || locked);
    $('save').disabled = locked || !state.edits.size;
    $('discard').hidden = !state.edits.size;
    $('discard').disabled = locked;
    $('selected').inert = state.busy || running();
    account.disabled = state.busy || state.grouping || !state.config.accounts.length;
    profile.disabled = state.busy || state.grouping || !tables.length;
    syncActions(locked);
  }

  function edit(table, values) {
    if (planLocked()) return;
    const key = tableKey(table);
    if (JSON.stringify(values) === JSON.stringify(table.course_ids)) state.edits.delete(key);
    else state.edits.set(key, {label: state.account.label, profileId: table.profileId, course_ids: values});
    drawSelected();
    edited();
  }

  function planSection(table) {
    return Array.from($('selected').children).find(node => node.dataset.profile === table.profileId);
  }

  function move(table, row, to, choice = null) {
    const plan = ids(table).slice();
    const items = choice === null ? plan : plan[row].slice();
    const index = choice ?? row;
    const [item] = items.splice(index, 1);
    if (to !== null) items.splice(to, 0, item);
    if (choice !== null) plan[row] = items.length === 1 ? items[0] : items;
    edit(table, plan);
    const position = Math.min(to ?? index, items.length - 1);
    const entry = planSection(table)?.querySelectorAll('li')[choice === null ? position : row];
    const head = choice === null || items.length === 1 ? 0 : position + 1;
    const target = entry?.querySelectorAll('.item-head')[head]?.querySelector(to === null ? '.remove' : '.grip');
    (target ?? $('add-ids')).focus();
  }

  function itemHead(row, content, description, index, length, change) {
    const head = el('div', 'item-head');
    if (length > 1) head.append(reorderGrip(row, description, index, length, change));
    const remove = button('×', 'Remove ' + description, () => change(null));
    remove.classList.add('remove');
    head.append(content, remove);
    return head;
  }

  function courseNumber(course) {
    return course.no && 'No.\u00a0' + course.no;
  }

  function groupChoices(table, courses) {
    const plan = ids(table);
    const list = el('ul', 'choice-picker');
    const boxes = courses.map(item => {
      const row = el('li'), label = el('label', 'check'), box = el('input');
      box.type = 'checkbox';
      const titles = choicesFor(item).map(c =>
        meta(c.name, c.teacher, creditLabel(c.credits), courseNumber(c) || 'ID ' + c.id));
      label.append(box, el('span', '', titles.join(' → ')));
      row.append(label);
      list.append(row);
      return box;
    });
    const header = el('div', 'plan-heading');
    const cancel = button('Cancel', 'Cancel grouping', () => {
      state.grouping = false;
      drawSelected();
      edited();
      planSection(table).querySelector('.plan-heading button').focus();
    });
    const group = button('Group', 'Group selected choices', () => {
      const first = boxes.findIndex(box => box.checked);
      const choices = plan.filter((_, i) => boxes[i].checked).flat();
      const next = plan.filter((_, i) => !boxes[i].checked);
      next.splice(first, 0, choices);
      state.grouping = false;
      edit(table, next);
      planSection(table).querySelectorAll('li')[first].querySelector('.ungroup').focus();
    });
    group.disabled = true;
    list.onchange = () => { group.disabled = boxes.filter(box => box.checked).length < 2; };
    header.append(el('h3', '', tableName(table)), cancel, group);
    const hint = el('p', 'note', 'Pick two or more. Try them in plan order.');
    const section = planSection(table);
    section.replaceChildren(header, hint, list);
    for (const other of $('selected').children) other.inert = other !== section;
    section.onkeydown = event => { if (event.key === 'Escape') cancel.click(); };
    state.grouping = true;
    edited();
    boxes[0].focus();
  }

  function drawSelected() {
    if (state.grouping) return;
    const courses = state.account ? coursesFor(state.account) : [];
    const open = new Set(Array.from($('selected').querySelectorAll('details[open]'), node => node.dataset.key));
    $('selected').replaceChildren();
    let low = 0, high = 0, unknown = 0;
    for (const table of state.account?.tables ?? []) {
      const plan = ids(table);
      if (!plan.length) continue;
      const entries = courses.filter(c => c.profileId === table.profileId);
      const group = el('section'), list = el('ul'), header = el('div', 'plan-heading');
      group.dataset.profile = table.profileId;
      header.append(el('h3', '', tableName(table)));
      if (plan.length > 1) {
        header.append(button('Group choices', 'Group choices in ' + tableName(table), () => groupChoices(table, entries)));
      }
      group.append(header, list);
      entries.forEach((item, i) => {
        const row = el('li', item.choices ? 'fallback-group' : 'plan-course');
        const options = choicesFor(item);
        let choices;
        if (item.choices) {
          const name = 'choices for ' + (options[0].name || options[0].id);
          const title = el('strong', '', 'Choose one of ' + options.length);
          const head = itemHead(row, title, name, i, plan.length, to => move(table, i, to));
          const split = button('Ungroup', 'Ungroup ' + name, () => {
            const next = plan.slice();
            next.splice(i, 1, ...plan[i]);
            edit(table, next);
            planSection(table).querySelector('.plan-heading button').focus();
          });
          split.classList.add('ungroup');
          head.lastChild.before(split);
          choices = el('div', 'choices');
          row.append(head, choices);
        }
        options.forEach((course, j) => {
          const title = course.name || 'ID ' + course.id;
          const id = course.name && 'Course ID ' + course.id;
          const number = courseNumber(course);
          const seats = capacity(course);
          const description = meta(title, course.teacher, number || id);
          const subtitle = el('span', 'meta', meta(course.teacher, creditLabel(course.credits), seats.text.replace(' ', '\u00a0')));
          if (number) subtitle.append(el('span', '', number));
          const info = courseInfo(el('strong', '', choices ? (j + 1) + '. ' + title : title),
            subtitle, meta(course.type, seats.count), [id, 'Table ID ' + item.profileId]);
          info.dataset.key = JSON.stringify([item.label, item.profileId, course.id]);
          info.open = open.has(info.dataset.key);
          const block = choices ? el('div', 'plan-course') : row;
          const head = choices
            ? itemHead(block, info, description, j, options.length, to => move(table, i, to, j))
            : itemHead(block, info, description, i, plan.length, to => move(table, i, to));
          block.append(head);
          choices?.append(block);
        });
        list.append(row);
        const credits = options.map(c => c.credits == null ? NaN : Number(c.credits));
        if (credits.every(Number.isFinite)) {
          low += Math.min(...credits);
          high += Math.max(...credits);
        } else unknown++;
      });
      $('selected').append(group);
    }
    $('selected-count').textContent = courses.length;
    $('jump').textContent = courses.length ? 'View plan (' + courses.length + ')' : 'View plan';
    $('selection-empty').hidden = courses.length > 0;
    $('selection-empty').textContent = !state.account ? 'Add an account first.'
      : !state.account.tables.length ? 'This account has no tables.'
      : 'Add courses from the catalog or enter their IDs.';
    const total = Number(low.toFixed(2)), maximum = Number(high.toFixed(2));
    $('total').textContent = unknown ? '—' : total === maximum ? total : total + '–' + maximum;
    $('total').title = unknown ? 'Credits unavailable for ' + countLabel(unknown, 'course') : '';
    const dirty = state.edits.size;
    let scope = '';
    if (dirty && state.config.accounts.length > 1) {
      const labels = [...new Set(Array.from(state.edits.values(), edit => edit.label))];
      scope = labels.length > 1 ? countLabel(labels.length, 'account') : labels[0];
    }
    notice('plan-status', dirty ? meta('Unsaved changes', scope, countLabel(dirty, 'table')) : '');
    sync();
  }

  function redraw(reset = true) {
    drawResults(reset);
    drawSelected();
  }

  async function query(selected) {
    const {label} = state.account;
    await task('catalog-status', 'Loading courses…', async () => {
      const profileId = selected.length === 1 ? selected[0].profileId : null;
      const data = await api('catalog', {label, profileId});
      const catalog = state.catalogs.get(label) ?? new Map();
      for (const {profileId} of selected) catalog.delete(profileId);
      for (const [pid, records] of Object.entries(data.tables)) {
        catalog.set(pid, new Map(records.map(course => [course.id, {...course, profileId: pid}])));
      }
      state.catalogs.set(label, catalog);
      suggestTerm(data.term);
      replaceCounts(data.counts, true);
      notice('catalog-status', data.warnings.join(' · '), 'error');
    });
  }

  account.onchange = () => {
    state.account = state.config.accounts[account.selectedIndex];
    populateProfiles();
    notice('catalog-status');
    redraw();
  };
  profile.onchange = () => {
    notice('catalog-status');
    drawResults();
    sync();
  };
  search.oninput = () => drawResults();
  $('available').onchange = () => drawResults();
  toggleDetails.onclick = () => {
    const open = toggleDetails.ariaExpanded !== 'true';
    for (const course of visible) setExpanded(course, open);
    for (const info of $('results').querySelectorAll('details')) info.open = open;
    syncExpansion();
  };
  $('export').onclick = exportCSV;
  $('query').onclick = () => query(filteredProfiles());
  $('prev').onclick = () => { page--; drawResults(false); $('search').focus(); };
  $('next').onclick = () => { page++; drawResults(false); $('search').focus(); };
  $('jump').onclick = () => { $('shortlist').focus(); $('shortlist').scrollIntoView(); };
  $('results').onclick = event => {
    if (!event.target.matches('.action')) return;
    const {id, profile} = event.target.dataset;
    const table = tableFor(profile);
    const current = ids(table);
    const index = current.findIndex(entry => Array.isArray(entry) ? entry.includes(id) : entry === id);
    if (index < 0) edit(table, [...current, id]);
    else {
      const plan = current.slice();
      if (Array.isArray(plan[index])) {
        const remaining = plan[index].filter(value => value !== id);
        plan[index] = remaining.length === 1 ? remaining[0] : remaining;
      } else plan.splice(index, 1);
      edit(table, plan);
    }
  };
  $('add-ids').onclick = openIds;
  $('ids-form').onsubmit = event => {
    event.preventDefault();
    const table = tableFor($('ids-table').value);
    const values = splitIds($('ids').value);
    if (!values.length || !values.every(v => /^[a-zA-Z0-9_.-]+$/.test(v))) {
      return notice('ids-status', 'Enter valid course IDs.', 'error');
    }
    const existing = new Set(ids(table).flat());
    const combined = [...ids(table), ...values.filter(id => !existing.has(id))];
    if (combined.length === ids(table).length) return notice('ids-status', 'Already in your plan.');
    edit(table, combined);
    $('ids-dialog').close();
  };
  $('check').onclick = () => task('catalog-status', 'Refreshing seat counts…', async () => {
    await checkCounts();
    notice('catalog-status', 'Seat counts updated');
  });
  $('review').onclick = review;
  $('save').onclick = () => task('plan-status', 'Saving…', async () => {
    await savePlan();
    notice('plan-status', 'Plan saved');
  });
  $('discard').onclick = () => {
    if (confirm('Discard unsaved plan changes for all accounts?')) discard();
  };

  return {
    sync, redraw,
    render() {
      const accounts = state.config.accounts;
      account.replaceChildren(...accounts.map(u => new Option(u.label, u.label)));
      if (state.account) account.value = state.account.label;
      else account.add(new Option('None'));
      populateProfiles();
      redraw(false);
    },
  };
}
