import {$, api, button, capacity, checkCounts, coursesFor, el, ids, meta, notice, running,
        source, splitIds, state, tableKey, tableName} from './common.js';

const PAGE_SIZE = 40;
const fields = ['id', 'no', 'name', 'teacher', 'type', 'credits', 'enrolled', 'limit'];
const profile = $('profile'), account = $('account'), search = $('search');
let page = 0, visible = [];

function profiles() {
  if (state.inquiry) return state.config.inquiry.profiles.map(profileId => ({profileId}));
  return state.account?.tables ?? [];
}

function tableFor(pid) {
  return state.account?.tables.find(t => t.profileId === pid);
}

function populateProfiles() {
  const tables = profiles();
  const previous = profile.value;
  const options = tables.map(t => new Option(tableName(t), t.profileId));
  if (tables.length > 1) options.unshift(new Option('全部课表', ''));
  profile.replaceChildren(...options);
  if (options.some(o => o.value === previous)) profile.value = previous;
}

function filteredProfiles() {
  return profiles().filter(t => !profile.value || t.profileId === profile.value);
}

function rows() {
  const catalog = state.catalogs.get(source());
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
  link.download = '课程目录.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function syncActions() {
  for (const node of $('results').querySelectorAll('.action')) {
    const table = tableFor(node.dataset.profile);
    const added = table && ids(table).includes(node.dataset.id);
    node.textContent = added ? '已加入' : '加入';
    node.setAttribute('aria-pressed', String(!!added));
    node.setAttribute('aria-label', (added ? '移出待选，' : '加入待选，') + node.dataset.description);
    node.disabled = state.busy || running() || !state.account?.tables.length;
  }
}

function drawResults(reset = true) {
  if (reset) page = 0;
  const query = search.value.trim().toLowerCase();
  const all = rows();
  visible = all.filter(row => matches(row, query));
  const pages = Math.ceil(visible.length / PAGE_SIZE);
  page = Math.max(0, Math.min(page, pages - 1));
  const scope = filteredProfiles();
  const loaded = scope.filter(t => state.catalogs.get(source())?.has(t.profileId)).length;
  const count = all.length === visible.length ? visible.length : visible.length + ' / ' + all.length;
  $('count').textContent = loaded ? meta(count + ' 门',
    loaded < scope.length ? '已查 ' + loaded + ' / ' + scope.length + ' 张课表' : '') : '';
  $('export').disabled = !visible.length;
  const empty = $('course-empty');
  empty.replaceChildren();
  if (!profiles().length) {
    const link = el('a', '', '账号与设置');
    link.href = '#settings';
    empty.append('请在', link, '中添加账号和选课表。');
  } else if (!loaded) {
    empty.textContent = '点击「查询课程」加载目录。已知课程 ID 可以直接添加。';
  } else if (!visible.length) {
    empty.textContent = all.length ? '未找到匹配的课程。' : '这张课表没有开设课程。';
  }

  const slice = visible.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  $('results').replaceChildren(...slice.map(course => {
    const {id, name, no, teacher, type, credits, profileId} = course;
    const seats = capacity(course);
    const row = el('li', 'row'), info = el('details', 'info'), summary = el('summary');
    const profileName = !profile.value ? tableName(tableFor(profileId) ?? {profileId}) : '';
    summary.append(el('span', 'course-name', name || '课程 ID ' + id),
      el('span', 'meta', meta(teacher, credits != null ? credits + ' 学分' : '', profileName)));
    const identifiers = el('p', 'meta identifiers');
    if (name) identifiers.append(el('span', '', '课程 ID ' + id));
    if (no) identifiers.append(el('span', '', '课程序号 ' + no));
    identifiers.append(el('span', '', '课表 ID ' + profileId));
    info.append(summary, el('p', 'meta', meta(type, seats.count)), identifiers);
    const action = el('button', 'action');
    action.dataset.id = id;
    action.dataset.profile = profileId;
    action.dataset.description = meta(name, teacher, '课程 ID ' + id);
    row.append(info, el('span', seats.left ? 'seats' : 'seats full', seats.text), action);
    return row;
  }));
  $('pagination').hidden = pages <= 1;
  $('page').textContent = (page + 1) + ' / ' + pages;
  $('prev').disabled = !page;
  $('next').disabled = page >= pages - 1;
  syncActions();
}

function openIds(id = '') {
  const tables = state.account.tables;
  const select = $('ids-table');
  select.replaceChildren(...tables.map(t => new Option(meta(state.account.label, tableName(t)), t.profileId)));
  if (tableFor(profile.value)) select.value = profile.value;
  $('ids').value = id;
  notice('ids-status');
  $('ids-dialog').showModal();
}

export function initCatalog({task, savePlan, discard, review, edited}) {
  function sync() {
    const locked = state.busy || running();
    const tables = state.account?.tables ?? [];
    const hasCourses = tables.some(t => ids(t).length);
    $('add-ids').disabled = locked || !tables.length;
    $('query').disabled = locked || !profiles().length;
    const hasCatalog = filteredProfiles().some(t => state.catalogs.get(source())?.get(t.profileId)?.size);
    $('check').disabled = locked || !(hasCourses || hasCatalog);
    $('review').textContent = running() ? '查看运行' : '准备选课';
    $('review').disabled = !running() && (!hasCourses || state.busy);
    $('save').disabled = locked || !state.edits.size;
    $('discard').hidden = !state.edits.size;
    $('discard').disabled = locked;
    $('selected').inert = locked;
    account.disabled = state.busy || !state.config.accounts.length;
    profile.disabled = state.busy || !profiles().length;
    $('use-inquiry').disabled = state.busy || !state.account;
    syncActions();
  }

  function edit(table, values) {
    if (state.busy || running()) return;
    const key = tableKey(table);
    if (values.join() === table.course_ids.join()) state.edits.delete(key);
    else state.edits.set(key, {label: state.account.label, profileId: table.profileId, course_ids: values});
    drawSelected();
    edited();
  }

  function move(table, index, offset) {
    const values = ids(table).slice();
    const [item] = values.splice(index, 1);
    if (offset !== null) values.splice(index + offset, 0, item);
    edit(table, values);
    const group = Array.from($('selected').children).find(node => node.dataset.profile === table.profileId);
    const position = Math.min(index + (offset ?? 0), values.length - 1);
    const controls = group?.querySelectorAll('li')[position]?.querySelectorAll('button');
    const target = controls?.[offset === null ? 2 : offset < 0 ? 0 : 1];
    (target && !target.disabled ? target : controls?.[2] ?? $('add-ids')).focus();
  }

  function drawSelected() {
    const courses = state.account ? coursesFor(state.account) : [];
    $('selected').replaceChildren();
    let credits = 0, unknown = 0;
    for (const table of state.account?.tables ?? []) {
      if (!ids(table).length) continue;
      const group = el('section'), list = el('ul');
      group.dataset.profile = table.profileId;
      group.append(el('h3', '', tableName(table)), list);
      courses.filter(c => c.profileId === table.profileId).forEach((course, i) => {
        const title = course.name || 'ID ' + course.id;
        const id = course.name ? 'ID ' + course.id : '';
        const description = meta(title, course.teacher, id);
        const row = el('li'), head = el('div', 'item-head'), actions = el('div', 'buttons');
        const up = button('↑', '上移' + description, () => move(table, i, -1));
        const down = button('↓', '下移' + description, () => move(table, i, 1));
        up.disabled = i === 0;
        down.disabled = i === ids(table).length - 1;
        actions.append(up, down, button('×', '移除' + description, () => move(table, i, null)));
        head.append(el('strong', '', title), actions);
        row.append(head, el('p', 'meta', meta(course.teacher, id, capacity(course).text)));
        list.append(row);
        if (course.credits != null && Number.isFinite(+course.credits)) credits += Number(course.credits);
        else unknown++;
      });
      $('selected').append(group);
    }
    $('selected-count').textContent = courses.length + ' 门';
    $('jump').textContent = courses.length ? '查看待选 ' + courses.length : '查看待选';
    $('selection-empty').hidden = courses.length > 0;
    $('selection-empty').textContent = state.account ? '还没有待选课程。' : '请先添加选课账号。';
    $('total').textContent = unknown ? '—' : Number(credits.toFixed(2));
    $('total').title = unknown ? unknown + ' 门课尚未获取学分' : '';
    const dirty = state.edits.size;
    notice('plan-status', dirty ? '有 ' + dirty + ' 张课表待保存，保存时一并写入。' : '');
    sync();
  }

  function redraw(reset = true) {
    drawResults(reset);
    drawSelected();
  }

  async function query(selected) {
    const label = source();
    await task('catalog-status', '正在查询课程…', async () => {
      const profileId = selected.length === 1 ? selected[0].profileId : null;
      const data = await api('catalog', {label, profileId});
      const catalog = state.catalogs.get(label) ?? new Map();
      for (const {profileId} of selected) catalog.delete(profileId);
      for (const [pid, records] of Object.entries(data.tables)) {
        catalog.set(pid, new Map(records.map(row => [row.id, {...row, profileId: pid}])));
        for (const {id, enrolled, limit} of records) state.counts.set(id, {enrolled, limit});
      }
      state.catalogs.set(label, catalog);
      redraw();
      notice('catalog-status', data.warnings.join('　'), 'error');
    });
  }

  function loadDemo() {
    if (!state.config.demo || !state.connected || $('courses-page').hidden || state.busy || running()) return;
    const catalog = state.catalogs.get(source());
    const missing = filteredProfiles().filter(table => !catalog?.has(table.profileId));
    if (missing.length) query(missing);
  }

  function switchScope() {
    populateProfiles();
    notice('catalog-status');
    redraw();
    loadDemo();
  }

  account.onchange = () => {
    state.account = state.config.accounts[account.selectedIndex];
    switchScope();
  };
  $('use-inquiry').onchange = () => {
    state.inquiry = $('use-inquiry').checked;
    switchScope();
  };
  profile.onchange = () => {
    notice('catalog-status');
    drawResults();
    sync();
    loadDemo();
  };
  search.oninput = () => drawResults();
  $('available').onchange = () => drawResults();
  $('export').onclick = exportCSV;
  $('query').onclick = () => query(filteredProfiles());
  $('prev').onclick = () => { page--; drawResults(false); $('search').focus(); };
  $('next').onclick = () => { page++; drawResults(false); $('search').focus(); };
  $('jump').onclick = () => { $('shortlist').focus(); $('shortlist').scrollIntoView(); };
  $('results').onclick = event => {
    if (!event.target.matches('.action')) return;
    const {id, profile} = event.target.dataset;
    const table = tableFor(profile);
    if (!table) return openIds(id);
    const current = ids(table);
    edit(table, current.includes(id) ? current.filter(x => x !== id) : [...current, id]);
  };
  $('add-ids').onclick = () => openIds();
  $('ids-form').onsubmit = event => {
    event.preventDefault();
    const table = tableFor($('ids-table').value);
    const values = splitIds($('ids').value);
    if (!values.length || !values.every(v => /^[a-zA-Z0-9_.-]+$/.test(v))) {
      return notice('ids-status', '请输入有效的课程 ID。', 'error');
    }
    const combined = [...new Set([...ids(table), ...values])];
    if (combined.length === ids(table).length) return notice('ids-status', '课程已在待选列表中。');
    edit(table, combined);
    $('ids-dialog').close();
  };
  $('check').onclick = () => task('catalog-status', '正在更新余量…', async () => {
    const selected = state.account ? coursesFor(state.account) : [];
    await checkCounts([...rows(), ...selected], {label: source()});
    redraw(false);
    notice('catalog-status', '余量已更新');
  });
  $('review').onclick = review;
  $('save').onclick = () => task('plan-status', '正在保存…', async () => {
    await savePlan();
    notice('plan-status', state.config.demo ? '已保存到演示配置' : '已写入 config.toml');
  });
  $('discard').onclick = () => {
    if (confirm('撤销所有账号未保存的待选修改？')) discard();
  };

  return {
    sync, redraw, loadDemo,
    render() {
      const accounts = state.config.accounts;
      account.replaceChildren(...accounts.map(u => new Option(u.label, u.label)));
      if (state.account) account.value = state.account.label;
      else account.add(new Option(state.config.inquiry?.label ?? '未配置'));
      $('source-option').hidden = !state.config.inquiry || !state.account;
      $('use-inquiry').checked = state.inquiry;
      populateProfiles();
      redraw(false);
    },
  };
}
