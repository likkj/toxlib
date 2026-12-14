/* 设置面板（b-386）：五个页签 + 快捷键注册表编辑 + 存储位置 + 关于。

 * 只经 server 的 settings API 持久化；命令注册表来自 /api/commands，默认键位由
 * 注册表提供，settings.json 只存用户覆盖。 */

import * as app from './app.js';
import * as commandRegistry from './command_registry.mjs';
import * as pluginManager from './plugin_manager.mjs';
import { downloadPluginGuide } from './plugin_guide.mjs';
import { openTourCatalog } from './tour.mjs';

const $ = (id) => document.getElementById(id);

const MODIFIER_KEYS = new Set(['Control', 'Shift', 'Alt', 'Meta', 'CapsLock']);

export const panel = {
  commands: [],
  reserved: new Set(),
  settings: {},
  defaults: {},
  sources: {},
  effective: {},
  overrides: {},
  draft: null,
  tab: 'general',
  search: '',
  recording: null,
  migrate: false,
  version: null,
  updateInfo: null,
  onSaved: null,
  inited: false,
  pluginRestarting: false,
};

/* ---------------- 文案 ---------------- */
function term(code, fallback) {
  const entry = app.state.labels[code];
  return (entry && entry.zh) || fallback || code;
}

function helpText(code, fallback) {
  const entry = app.state.labels[code];
  return (entry && entry.help) || fallback || '';
}

function el(tag, props, children) {
  const node = document.createElement(tag);
  Object.assign(node, props || {});
  (children || []).forEach((child) => node.appendChild(child));
  return node;
}

function status(text, isError) {
  const box = $('settings-status');
  if (!box) return;
  box.textContent = text || '';
  box.classList.toggle('error', Boolean(isError));
}

/* ---------------- 加载 / 保存 ---------------- */
function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

async function loadAll() {
  const [commandBody, metaBody, settingsBody, effectiveBody] = await Promise.all([
    app.api('/api/commands'),
    app.api('/api/command-meta'),
    app.api('/api/settings'),
    app.api('/api/settings/effective'),
  ]);
  const meta = metaBody.data || {};
  const actions = meta.actions || {};
  /* 描述符 = /api/commands 的公开字段 + /api/command-meta 的动作；
     commands.json 是唯一元数据真源，前端注册表只做运行期索引。 */
  panel.commands = commandRegistry.installCommands(
    (commandBody.data || []).map((command) => ({
      ...command,
      action: actions[command.id] || null,
    })),
  );
  panel.reserved = new Set(meta.reserved || []);
  panel.settings = settingsBody.data.settings || {};
  panel.defaults = settingsBody.data.defaults || {};
  panel.sources = settingsBody.data.sources || {};
  panel.settingsFile = settingsBody.data.file;
  panel.effective = effectiveBody.data || {};
  const overrides = panel.settings.keybindings || {};
  panel.overrides = { ...overrides };
  panel.draft = clone(panel.settings);
  panel.draft.keybindings = { ...panel.overrides };
  panel.migrate = Boolean(panel.draft.paths && panel.draft.paths.migrate_on_change);
}

export async function refresh() {
  try {
    await loadAll();
    render();
  } catch (err) {
    app.handleError(err);
  }
}

/**
 * 冷启动加载命令注册表（b-397 缺陷 ①）。
 * 之前只有打开设置面板（open → refresh）才填 panel.commands，导致快捷键在
 * 打开设置前全部失效。boot() 在置 __toxready 之前必须 await 本函数。
 */
export async function ensureLoaded() {
  if (panel.commands.length) return;
  try {
    await loadAll();
  } catch (err) {
    app.handleError(err);
  }
}

async function save() {
  const conflicts = conflictList();
  if (conflicts.length) {
    status(app.msg('settings.l121_0', { message: conflicts[0].message }), true);
    return;
  }
  const payload = {
    general: panel.draft.general,
    paths: panel.draft.paths,
    server: panel.draft.server,
    acute: panel.draft.acute,
    keybindings: { ...panel.overrides },
    migrate: panel.migrate,
  };
  payload.paths.migrate_on_change = panel.migrate;
  try {
    const body = await app.api('/api/settings', app.postOptions(payload));
    status(app.msg('settings.l135_0'));
    panel.settings = body.data.settings || panel.settings;
    panel.effective = body.data.effective || panel.effective;
    panel.overrides = { ...(panel.settings.keybindings || {}) };
    panel.dirty = false;
    if (body.data.migrated && body.data.migrated.length) {
      const copied = body.data.migrated.reduce(
        (total, log) => total + (log.copied || []).length,
        0,
      );
      status(app.msg('settings.l145_0', { copied: copied }));
    }
    app.notify(app.msg('settings.l147_0'));
    if (panel.onSaved) panel.onSaved();
  } catch (err) {
    const details = err.body && err.body.error ? err.body.error.details : null;
    if (details && details.conflicts) {
      status(details.conflicts[0].message, true);
    } else {
      app.handleError(err);
      status(err.message, true);
    }
  }
}

/* ---------------- 快捷键：运行时 lookup ---------------- */
export function effectiveChord(commandId) {
  if (Object.prototype.hasOwnProperty.call(panel.overrides, commandId)) {
    return panel.overrides[commandId] || '';
  }
  const command = panel.commands.find((item) => item.id === commandId);
  return (command && command.default) || '';
}

function sourceOf(commandId) {
  return Object.prototype.hasOwnProperty.call(panel.overrides, commandId)
    ? 'user'
    : 'default';
}

export function commandForChord(scope, chord) {
  return commandRegistry.commandForChord(scope, chord, effectiveChord);
}

export function isRecording() {
  return Boolean(panel.recording);
}

export function chordFromEvent(event) {
  const key = normalizeKey(event.key);
  if (!key) return null;
  const mods = [];
  if (event.ctrlKey || event.metaKey) mods.push('Ctrl');
  if (event.altKey) mods.push('Alt');
  if (event.shiftKey) mods.push('Shift');
  return [...mods, key].join('+');
}

function normalizeKey(key) {
  if (!key || MODIFIER_KEYS.has(key)) return null;
  if (key === ' ') return 'Space';
  if (key === 'Esc') return 'Escape';
  if (key.length === 1) return key.toUpperCase();
  return key;
}

/**
 * 同 scope 同 chord 冲突（b-524）：scope 集合从命令注册表派生，不再写死枚举。
 * 新增 scope 只要出现在描述符里，这里就会分组校验。
 */
export function conflictList() {
  const conflicts = [];
  for (const scope of commandRegistry.registeredScopes()) {
    const byChord = {};
    panel.commands.forEach((command) => {
      if (command.scope !== scope) return;
      const chord = effectiveChord(command.id);
      if (!chord) return;
      if (!byChord[chord]) byChord[chord] = [];
      byChord[chord].push(command);
    });
    Object.keys(byChord).forEach((chord) => {
      const commands = byChord[chord];
      if (commands.length < 2) return;
      const titles = commands.map((command) => command.title);
      conflicts.push({
        chord,
        scope,
        commands,
        titles,
        message: app.msg('settings.l225_0', { chord: chord, join: titles.join('、') }),
      });
    });
  }
  return conflicts;
}

function conflictText(commandId) {
  const mine = effectiveChord(commandId);
  if (!mine) return '';
  const command = panel.commands.find((item) => item.id === commandId);
  const others = panel.commands.filter(
    (item) =>
      item.id !== commandId &&
      item.scope === command.scope &&
      effectiveChord(item.id) === mine,
  );
  return others.length ? app.msg('settings.l242_0', { join: others.map((item) => item.title).join('、') }) : '';
}

function applyChord(commandId, chord) {
  const command = panel.commands.find((item) => item.id === commandId);
  const fallback = (command && command.default) || '';
  if (chord === fallback) delete panel.overrides[commandId];
  else panel.overrides[commandId] = chord;
  panel.recording = null;
  panel.dirty = true;
  render();
}

function onRecordKey(event) {
  if (!panel.recording) return;
  event.preventDefault();
  event.stopPropagation();
  if (event.key === 'Escape' && !event.ctrlKey && !event.altKey && !event.shiftKey) {
    panel.recording = null;
    status(app.msg('settings.l261_0'));
    render();
    return;
  }
  const chord = chordFromEvent(event);
  if (!chord) return;
  const bare = !event.ctrlKey && !event.altKey && !event.shiftKey;
  if (bare && event.key.length === 1 && event.key !== ' ') {
    status(app.msg('settings.l269_0'), true);
    return;
  }
  if (panel.reserved.has(chord)) {
    status(app.msg('settings.l273_0', { chord: chord }), true);
    return;
  }
  if (chord === 'Ctrl+W' && panel.recording.pending !== chord) {
    panel.recording.pending = chord;
    status(app.msg('settings.l278_0'));
    return;
  }
  applyChord(panel.recording.id, chord);
}

/* ---------------- 渲染 ---------------- */
export function render() {
  document.querySelectorAll('.settings-tab').forEach((tab) => {
    const active = tab.dataset.settingsTab === panel.tab;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  const saveButton = $('settings-save');
  if (saveButton) saveButton.disabled = conflictList().length > 0;
  const body = $('settings-body');
  if (!body) return;
  body.innerHTML = '';
  if (panel.tab === 'general') renderGeneral(body);
  else if (panel.tab === 'shortcuts') renderShortcuts(body);
  else if (panel.tab === 'storage') renderStorage(body);
  else if (panel.tab === 'run') renderRun(body);
  else if (panel.tab === 'plugins') renderPlugins(body);
  else if (panel.tab === 'about') renderAbout(body);
}

function field(code, controlId, hintCode, control) {
  const box = el('div', { className: 'field' });
  box.appendChild(el('label', { textContent: term(code), htmlFor: controlId }));
  box.appendChild(control);
  box.appendChild(el('p', { className: 'hint', textContent: helpText(hintCode) }));
  return box;
}

function textInput(id, value, onChange) {
  const input = el('input', { id, type: 'text', value: value || '' });
  input.addEventListener('input', () => onChange(input.value));
  return input;
}

function checkbox(id, checked, onChange) {
  const input = el('input', { id, type: 'checkbox', checked: Boolean(checked) });
  input.addEventListener('change', () => onChange(input.checked));
  return input;
}

function numberInput(id, value, min, max, unit, onChange) {
  const input = el('input', { id, type: 'number', value: String(value), min, max });
  input.addEventListener('input', () => onChange(input.value));
  const wrap = el('span', { className: 'inline-control' }, [input]);
  wrap.appendChild(el('span', { className: 'unit', textContent: unit }));
  return wrap;
}

async function browseInto(input) {
  try {
    const body = await app.api(
      '/api/dialog/folder',
      app.postOptions({ initial: input.value.trim() }),
    );
    if (body.data && body.data.path) {
      input.value = body.data.path;
      input['dispatch' + 'Event'](new Event('input'));
    }
  } catch (err) {
    app.handleError(err);
  }
}

function pathRow(code, hintCode, key, section, withClear) {
  const input = textInput(`settings-${key}`, panel.draft[section][key], (value) => {
    panel.draft[section][key] = value.trim() || null;
    panel.dirty = true;
  });
  const row = el('div', { className: 'row' }, [input]);
  const browse = el('button', { type: 'button', className: 'secondary', textContent: term('shell.settings.storage.browse') });
  browse.addEventListener('click', () => browseInto(input));
  row.appendChild(browse);
  if (withClear) {
    const clear = el('button', { type: 'button', className: 'secondary', textContent: term('shell.settings.shortcuts.clear') });
    clear.addEventListener('click', () => {
      input.value = '';
      panel.draft[section][key] = null;
      panel.dirty = true;
    });
    row.appendChild(clear);
  }
  const box = el('div', { className: 'field' });
  box.appendChild(el('label', { textContent: term(code), htmlFor: input.id }));
  box.appendChild(row);
  box.appendChild(el('p', { className: 'hint', textContent: helpText(hintCode) }));
  if (section === 'paths' && key === 'shared_library' && !panel.draft.paths.shared_library) {
    box.appendChild(el('span', { className: 'badge-inline', textContent: term('shell.settings.storage.unset') }));
  }
  return box;
}

function renderGeneral(body) {
  const general = panel.draft.general;
  body.appendChild(
    field(
      'shell.settings.general.reopen',
      'settings-reopen',
      'shell.settings.general.reopen',
      checkbox('settings-reopen', general.reopen_last_project, (checked) => {
        general.reopen_last_project = checked;
        panel.dirty = true;
      }),
    ),
  );
  body.appendChild(
    pathRow(
      'shell.settings.general.default_project',
      'shell.settings.general.default_project',
      'default_project',
      'general',
      true,
    ),
  );
  const undoSelect = el('select', { id: 'settings-undo-limit' });
  [1, 3, 5, 10].forEach((count) => {
    undoSelect.appendChild(
      el('option', { value: String(count), textContent: app.msg('settings.l400_0', { count: count }) }),
    );
  });
  undoSelect.value = String(general.design_undo_limit || 3);
  undoSelect.addEventListener('change', () => {
    general.design_undo_limit = Number(undoSelect.value);
    panel.dirty = true;
  });
  body.appendChild(
    field(
      'shell.settings.general.undo_limit',
      'settings-undo-limit',
      'shell.settings.general.undo_limit',
      undoSelect,
    ),
  );
  body.appendChild(
    field(
      'shell.settings.general.feedback_draft_ttl',
      'settings-feedback-draft-ttl',
      'shell.settings.general.feedback_draft_ttl',
      numberInput(
        'settings-feedback-draft-ttl',
        general.feedback_draft_ttl_min,
        1,
        120,
        app.term('settings.l426_0'),
        (value) => {
          general.feedback_draft_ttl_min = Number(value);
          panel.dirty = true;
        },
      ),
    ),
  );
  body.appendChild(
    field(
      'shell.settings.run.port',
      'settings-general-port',
      'shell.settings.run.port',
      numberInput('settings-general-port', panel.draft.server.port, 1, 65535, app.term('settings.l439_0'), (value) => {
        panel.draft.server.port = Number(value);
        panel.dirty = true;
      }),
    ),
  );
  body.appendChild(
    field(
      'shell.settings.run.browser',
      'settings-general-browser',
      'shell.settings.run.browser',
      checkbox('settings-general-browser', panel.draft.server.open_browser, (checked) => {
        panel.draft.server.open_browser = checked;
        panel.dirty = true;
      }),
    ),
  );
  body.appendChild(renderAcuteSettings());
}

const ACUTE_RULES = [
  ['TG202-14-02', 'acute.rule_14_02'],
  ['TG202-14-03', 'acute.rule_14_03'],
  ['TG202-16-01A', 'acute.rule_16_01a'],
];

function renderAcuteSettings() {
  if (!panel.draft.acute) panel.draft.acute = { not_applicable_rules: [] };
  const acute = panel.draft.acute;
  const selected = new Set(acute.not_applicable_rules || []);
  const box = el('div', { className: 'field' });
  box.appendChild(
    el('label', { textContent: term('shell.settings.acute.title', '急性判据默认不适用') }),
  );
  box.appendChild(
    el('p', {
      className: 'hint',
      textContent: helpText('shell.settings.acute.not_applicable_rules', ''),
    }),
  );
  ACUTE_RULES.forEach(([ruleId, code]) => {
    const label = el('label', { className: 'inline-check' });
    const input = el('input', { type: 'checkbox', id: `settings-acute-${ruleId}` });
    input.checked = selected.has(ruleId);
    input.addEventListener('change', () => {
      const current = new Set(acute.not_applicable_rules || []);
      if (input.checked) current.add(ruleId);
      else current.delete(ruleId);
      acute.not_applicable_rules = [...current];
      panel.dirty = true;
    });
    label.appendChild(input);
    label.appendChild(document.createTextNode(`${ruleId} · ${term(code, ruleId)}`));
    box.appendChild(label);
  });
  return box;
}

function renderStorage(body) {
  body.appendChild(
    pathRow('shell.settings.storage.shared', 'shell.settings.storage.shared', 'shared_library', 'paths', true),
  );
  body.appendChild(
    pathRow('shell.settings.storage.state', 'shell.settings.storage.state', 'state_home', 'paths', true),
  );
  body.appendChild(
    pathRow('shell.settings.storage.cache', 'shell.settings.storage.cache', 'cache_home', 'paths', true),
  );
  body.appendChild(
    field(
      'shell.settings.storage.backup_keep',
      'settings-backup-keep',
      'shell.settings.storage.backup_keep',
      numberInput('settings-backup-keep', panel.draft.paths.backup_keep, 1, 200, app.term('settings.l512_0'), (value) => {
        panel.draft.paths.backup_keep = Number(value);
        panel.dirty = true;
      }),
    ),
  );
  body.appendChild(
    field(
      'shell.settings.storage.migrate',
      'settings-migrate',
      'shell.settings.storage.migrate',
      checkbox('settings-migrate', panel.migrate, (checked) => {
        panel.migrate = checked;
        panel.dirty = true;
      }),
    ),
  );
}

function renderRun(body) {
  const server = panel.draft.server;
  body.appendChild(
    field(
      'shell.settings.run.port',
      'settings-port',
      'shell.settings.run.port',
      numberInput('settings-port', server.port, 1, 65535, app.term('settings.l538_0'), (value) => {
        server.port = Number(value);
        panel.dirty = true;
      }),
    ),
  );
  body.appendChild(
    field(
      'shell.settings.run.browser',
      'settings-browser',
      'shell.settings.run.browser',
      checkbox('settings-browser', server.open_browser, (checked) => {
        server.open_browser = checked;
        panel.dirty = true;
      }),
    ),
  );
}

function renderAbout(body) {
  const info = panel.version || { version: '—', display: '—' };
  const versionBox = el('div', { className: 'field' });
  versionBox.appendChild(el('label', { textContent: term('shell.settings.about.version') }));
  versionBox.appendChild(
    el('p', {
      className: 'meta-value',
      textContent: info.display || info.version || '—',
    }),
  );
  versionBox.appendChild(el('p', { className: 'hint', textContent: helpText('shell.settings.about.version') }));
  body.appendChild(versionBox);

  const pathsBox = el('div', { className: 'field' });
  pathsBox.appendChild(el('label', { textContent: term('shell.settings.about.paths') }));
  const table = el('table', { className: 'data-table settings-paths' });
  const thead = el('thead', {}, [
    el('tr', {}, [
      el('th', { textContent: app.term('settings.l575_0') }),
      el('th', { textContent: app.term('settings.l576_0') }),
      el('th', { textContent: app.term('settings.l577_0') }),
    ]),
  ]);
  const tbody = el('tbody');
  (panel.effective.items || []).forEach((item) => {
    const tr = el('tr');
    tr.appendChild(el('td', { textContent: item.name }));
    tr.appendChild(el('td', { className: 'path-cell', textContent: item.path || term('shell.settings.storage.unset') }));
    tr.appendChild(
      el('td', {
        textContent: item.path ? (item.exists ? app.term('settings.l587_0') : app.term('settings.l587_1')) : app.term('settings.l587_2'),
      }),
    );
    tbody.appendChild(tr);
  });
  table.appendChild(thead);
  table.appendChild(tbody);
  pathsBox.appendChild(table);
  pathsBox.appendChild(el('p', { className: 'hint', textContent: helpText('shell.settings.about.paths') }));
  pathsBox.appendChild(
    el('p', { className: 'hint', textContent: app.msg('settings.l597_0', { json: panel.settingsFile || 'settings.json' }) }),
  );
  body.appendChild(pathsBox);

  renderUpdate(body);

  const actions = el('div', { className: 'row' });
  /* b-967：与帮助菜单同一入口；复看不写 tutorial_seen。 */
  const tourButton = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'tour-settings-replay',
    textContent: '重新查看教程',
  });
  tourButton.addEventListener('click', () => openTourCatalog());
  actions.appendChild(tourButton);
  const openState = el('button', { type: 'button', className: 'secondary', textContent: term('shell.settings.about.open_state') });
  openState.addEventListener('click', async () => {
    try {
      const result = await app.api('/api/settings/open-state', app.postOptions({}));
      status(app.msg('settings.l608_0', { path: result.data.path }));
    } catch (err) {
      app.handleError(err);
    }
  });
  const resetState = el('button', { type: 'button', className: 'secondary', textContent: term('shell.settings.about.reset_state') });
  resetState.addEventListener('click', async () => {
    try {
      const result = await app.api('/api/settings/reset-ui-state', app.postOptions({}));
      status(app.msg('settings.l617_0', { length: result.data.removed.length }));
    } catch (err) {
      app.handleError(err);
    }
  });
  actions.appendChild(openState);
  actions.appendChild(resetState);
  body.appendChild(actions);
}

/* ---------------- 程序更新（b-663 / b-670） ----------------
 * 与 CLI `toxlib update` 共用 adapters.updater。查版在设置页；「立即更新」走
 * job + 轮询（POST 立即返回 job_id，长下载不再被 WKWebView 的 60s 请求超时误报）。
 * 准备阶段只写暂存目录，装完自动重启，切换发生在进程退出后。 */
const UPDATE_POLL_INTERVAL = 1000;
const UPDATE_POLL_TIMEOUT = 30 * 60 * 1000;
const UPDATE_RESTART_GRACE = 3000;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** 设置页签角标：只由「已检查过且有新版」决定（样式沿用 .badge）。 */
export function refreshUpdateBadge(visible) {
  const badge = $('settings-update-badge');
  if (!badge) return;
  const show = Boolean(visible);
  badge.hidden = !show;
  badge.textContent = show ? term('shell.settings.about.update_badge') : '';
}

/** 启动时拉一次角标状态；启动检查延迟 5s，之后有界补拉两次（不漏、也不无限轮询）。 */
export async function loadUpdateBadge() {
  const fetchBadge = async () => {
    try {
      const body = await app.api('/api/update/state');
      const badge = Boolean((body.data || {}).badge);
      refreshUpdateBadge(badge);
      return badge;
    } catch (err) {
      /* 角标失败静默：不影响主界面 */
      return false;
    }
  };
  if (await fetchBadge()) return;
  for (const delay of [9000, 15000]) {
    await sleep(delay);
    if (await fetchBadge()) return;
  }
}

function renderUpdate(body) {
  const box = el('div', { className: 'field' });
  box.appendChild(el('label', { textContent: term('shell.settings.about.check_update') }));

  const current = (panel.version && panel.version.version) || '—';
  const info = el('p', {
    className: 'meta-value',
    textContent: `${term('shell.settings.about.update_current')}：${current}`,
  });
  box.appendChild(info);

  const row = el('div', { className: 'row' });
  const check = el('button', {
    type: 'button',
    className: 'secondary',
    textContent: term('shell.settings.about.check_update'),
  });
  const run = el('button', {
    type: 'button',
    textContent: term('shell.settings.about.update_now'),
  });
  run.disabled = true;
  row.appendChild(check);
  row.appendChild(run);
  box.appendChild(row);

  const notes = el('p', { className: 'hint', textContent: '' });
  box.appendChild(notes);
  box.appendChild(el('p', { className: 'hint', textContent: helpText('shell.settings.about.check_update') }));

  const prefetchChecked = (panel.settings.update || {}).prefetch !== false;
  const prefetch = checkbox('settings-update-prefetch', prefetchChecked, async (checked) => {
    try {
      await app.api('/api/settings', app.postOptions({ update: { prefetch: checked } }));
      panel.settings.update = { ...(panel.settings.update || {}), prefetch: checked };
    } catch (err) {
      app.handleError(err);
    }
  });
  box.appendChild(
    field(
      'shell.settings.about.update_prefetch',
      'settings-update-prefetch',
      'shell.settings.about.update_prefetch',
      prefetch,
    ),
  );

  /* b-694：重建 .app。更新器只换源码头，不碰薄壳；图标 / plist 模板改动后
     需要在 Mac 本机重编薄壳并原子换入，重启应用才看到新图标。 */
  /* b-921：「重建应用」是 Mac 专有（swiftc + .app），Windows 下不渲染。 */
  const isWindows = /Windows/i.test(
    (typeof navigator !== 'undefined' && navigator.userAgent) || '',
  );
  const rebuild = el('button', {
    type: 'button',
    className: 'secondary',
    textContent: term('shell.settings.about.rebuild_app'),
  });
  const rebuildRow = el('div', { className: 'row' });
  rebuildRow.appendChild(rebuild);
  if (!isWindows) {
    box.appendChild(rebuildRow);
    box.appendChild(
      el('p', { className: 'hint', textContent: helpText('shell.settings.about.rebuild_app') }),
    );
  }

  rebuild.addEventListener('click', async () => {
    rebuild.disabled = true;
    status(term('shell.settings.about.rebuild_app_progress'));
    try {
      const body = await app.api('/api/app/rebuild', app.postOptions({}));
      const data = body.data || {};
      status(
        data.restart_required
          ? term('shell.settings.about.update_restart')
          : term('shell.settings.about.rebuild_app_done'),
      );
    } catch (err) {
      status(term('shell.settings.about.rebuild_app_failed'), true);
      app.handleError(err);
    } finally {
      rebuild.disabled = false;
    }
  });

  body.appendChild(box);

  const setBusy = (busy) => {
    check.disabled = busy;
    run.disabled = busy || !(panel.updateInfo && panel.updateInfo.update_available);
    rebuild.disabled = busy;
  };

  const show = (data) => {
    panel.updateInfo = data;
    const latest = data.latest_version || '—';
    /* 「当前」永远用运行中模块的版本，不用 last_result 里可能过期的快照。 */
    info.textContent =
      `${term('shell.settings.about.update_current')}：${current} · ` +
      `${term('shell.settings.about.update_latest')}：${latest}`;
    notes.textContent = data.release_notes
      ? `${term('shell.settings.about.update_notes')}：${data.release_notes}`
      : term('shell.settings.about.update_notes_empty');
    run.disabled = !data.update_available;
    refreshUpdateBadge(Boolean(data.update_available));
  };

  const pollJob = async (jobId) => {
    const deadline = Date.now() + UPDATE_POLL_TIMEOUT;
    while (Date.now() < deadline) {
      await sleep(UPDATE_POLL_INTERVAL);
      let body;
      try {
        body = await app.api(`/api/update/job?job_id=${encodeURIComponent(jobId)}`);
      } catch (err) {
        /* 服务已关闭 = 准备完成、正在重启；由调用方等待服务回来。 */
        return { restarting: true };
      }
      const data = body.data || {};
      if (data.stage) {
        status(`${term('shell.settings.about.update_progress')}：${data.stage}`);
      }
      if (data.state === 'done' || data.state === 'failed') return data;
    }
    throw new Error(term('shell.settings.about.update_failed'));
  };

  const waitForRestart = async () => {
    status(term('shell.settings.about.update_restart'));
    await sleep(UPDATE_RESTART_GRACE);
    try {
      await pluginManager.waitForServer(app.api, { attempts: 120, interval: 1000 });
    } catch (err) {
      /* 窗口会被新进程替换；浏览器模式由刷新兜底 */
    }
    window.location.reload();
  };

  check.addEventListener('click', async () => {
    check.disabled = true;
    status(term('shell.settings.about.update_progress'));
    try {
      const result = await app.api('/api/update/check');
      show(result.data || {});
      status(
        panel.updateInfo && panel.updateInfo.update_available
          ? term('shell.settings.about.update_available')
          : term('shell.settings.about.up_to_date'),
      );
    } catch (err) {
      status(term('shell.settings.about.update_failed'), true);
      app.handleError(err);
    } finally {
      setBusy(false);
    }
  });

  run.addEventListener('click', async () => {
    setBusy(true);
    status(term('shell.settings.about.update_progress'));
    try {
      const started = await app.api(
        '/api/update/run',
        app.postOptions({ source: panel.updateInfo ? panel.updateInfo.source : undefined }),
      );
      const jobId = (started.data || {}).job_id;
      if (!jobId) throw new Error(term('shell.settings.about.update_failed'));
      const done = await pollJob(jobId);
      if (done && done.state === 'failed') {
        const message = (done.result && done.result.message) || term('shell.settings.about.update_failed');
        status(message, true);
        return;
      }
      if (done && (done.restarting || (done.result && done.result.pending_apply))) {
        await waitForRestart();
        return;
      }
      show((done && done.result) || {});
      status(term('shell.settings.about.up_to_date'));
    } catch (err) {
      status(term('shell.settings.about.update_failed'), true);
      app.handleError(err);
    } finally {
      setBusy(false);
    }
  });

  /* 启动检查的结果：打开关于页就显示一行「有新版本」，不必再点检查。 */
  app.api('/api/update/state').then((body) => {
    const state = body.data || {};
    const last = state.last_result || {};
    if (!last.update_available || !last.latest_version) return;
    /* b-674：只用真发布说明（state.release_notes 已是 last_result.release_notes），
       不回退到可能含「有新版本：…」状态话术的字段。 */
    const notesText = last.release_notes || state.release_notes || '';
    panel.updateInfo = {
      current_version: current,
      latest_version: last.latest_version,
      update_available: true,
      release_notes: notesText,
    };
    info.textContent =
      `${term('shell.settings.about.update_current')}：${current} · ` +
      `${term('shell.settings.about.update_latest')}：${last.latest_version}`;
    notes.textContent = notesText
      ? `${term('shell.settings.about.update_notes')}：${notesText}`
      : term('shell.settings.about.update_notes_empty');
    run.disabled = false;
    refreshUpdateBadge(true);
  }).catch(() => { /* 状态读不到就保持被动按钮 */ });
}

/* ---------------- 插件装卸（b-538） ----------------
 * 装卸 = 改磁盘 / 清单，重启后生效；列表只在打开这一页时拉一次（/api/plugins
 * 做全量指纹，不能轮询）。重启后只探 /api/health。 */
let pluginPanel = null;

function renderPlugins(body) {
  /* b-610：插件页的规范入口。与「参考」栏下载同一个端点，不复制文件。 */
  const guide = el('div', { className: 'row' });
  const guideButton = el('button', {
    type: 'button',
    className: 'secondary',
    textContent: app.term('settings.l887_0'),
  });
  guideButton.addEventListener('click', downloadPluginGuide);
  guide.appendChild(guideButton);
  body.appendChild(guide);
  body.appendChild(
    el('p', {
      className: 'hint',
      textContent: app.msg('settings.l895_0'),
    }),
  );
  /* 2c：同一功能多实现时的选择与冲突。无冲突也能打开，只是没有可选项。 */
  const choices = el('div', { id: 'settings-registry-choices' });
  const check = el('button', {
    type: 'button',
    className: 'secondary',
    textContent: app.msg('settings.l903_0'),
  });
  check.addEventListener('click', async () => {
    const opened = await app.openRegistryConflicts();
    if (!opened) status(app.msg('settings.l907_0'));
  });
  choices.appendChild(check);
  choices.appendChild(
    el('p', {
      className: 'hint',
      textContent: app.msg('settings.l913_0'),
    }),
  );
  body.appendChild(choices);
  const wrap = el('div', { id: 'settings-plugins' });
  body.appendChild(wrap);
  pluginPanel = wrap;
  refreshPlugins();
}

async function refreshPlugins() {
  const wrap = pluginPanel;
  if (!wrap) return;
  wrap.innerHTML = '';
  wrap.appendChild(el('p', { className: 'hint', textContent: app.msg('settings.l927_0') }));
  let records = [];
  try {
    records = await pluginManager.loadPlugins(app.api);
  } catch (err) {
    app.handleError(err);
    wrap.innerHTML = '';
    wrap.appendChild(el('p', { className: 'hint', textContent: app.term('settings.l934_0') }));
    return;
  }
  if (pluginPanel !== wrap) return; // 已切到别的页签
  drawPlugins(wrap, records);
}

function drawPlugins(wrap, records) {
  pluginManager.renderPluginPanel(wrap, {
    records,
    document,
    term,
    opt: app.opt,
    restartPending: panel.pluginRestarting,
    // 复用 app.js 的确认面板（#confirm-panel / askConfirm），不另造对话框。
    // 确认后先关面板，再发卸载请求（其它 askConfirm 调用同一惯例）。
    confirm: (text, onOk) =>
      app.askConfirm(text, () => {
        app.closeConfirm();
        onOk();
      }),
    actions: {
      toggle: (id, enabled) => togglePlugin(id, enabled),
      uninstall: (id) => removePlugin(id),
      install: (file) => installPlugin(file),
      restart: () => restartPlugins(),
    },
  });
}

async function togglePlugin(id, enabled) {
  try {
    await pluginManager.setPluginEnabled(app.api, id, enabled);
    status(app.msg('settings.l966_0', { enabled: enabled ? app.term('settings.l966_90') : app.term('settings.l966_91') }));
    await refreshPlugins();
  } catch (err) {
    app.handleError(err);
    status(err.message, true);
  }
}

async function installPlugin(file) {
  try {
    await pluginManager.installPlugin(app.api, file);
    status(app.msg('settings.l977_0', { name: file.name }));
    await refreshPlugins();
  } catch (err) {
    app.handleError(err);
    status(err.message, true);
  }
}

async function removePlugin(id) {
  try {
    await pluginManager.uninstallPlugin(app.api, id);
    status(app.msg('settings.l988_0'));
    await refreshPlugins();
  } catch (err) {
    app.handleError(err);
    status(err.message, true);
  }
}

async function restartPlugins() {
  panel.pluginRestarting = true;
  render();
  status(app.msg('settings.l999_0'));
  try {
    await pluginManager.restartServer(app.api, {
      reload: () => window.location.reload(),
    });
  } catch (err) {
    panel.pluginRestarting = false;
    render();
    status(app.msg('settings.l1007_0'), true);
  }
}

function renderShortcuts(body) {
  const search = el('input', {
    id: 'settings-shortcut-search',
    type: 'search',
    placeholder: term('shell.settings.shortcuts.search'),
    value: panel.search,
  });
  search.addEventListener('input', () => {
    panel.search = search.value;
    renderShortcutsBody();
  });
  const searchField = el('div', { className: 'field' });
  searchField.appendChild(el('label', { textContent: term('shell.settings.shortcuts.search'), htmlFor: search.id }));
  searchField.appendChild(search);
  searchField.appendChild(el('p', { className: 'hint', textContent: helpText('shell.settings.shortcuts.search') }));
  body.appendChild(searchField);

  const tableWrap = el('div', { id: 'settings-shortcut-table', className: 'settings-shortcut-table' });
  body.appendChild(tableWrap);

  const actions = el('div', { className: 'row' });
  const importButton = el('button', { type: 'button', className: 'secondary', textContent: term('shell.settings.shortcuts.import') });
  const fileInput = el('input', { type: 'file', accept: '.json,application/json', hidden: true });
  importButton.addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', () => importKeybindings(fileInput));
  const exportButton = el('button', { type: 'button', className: 'secondary', textContent: term('shell.settings.shortcuts.export') });
  exportButton.addEventListener('click', exportKeybindings);
  actions.appendChild(importButton);
  actions.appendChild(fileInput);
  actions.appendChild(exportButton);
  body.appendChild(actions);

  renderShortcutsBody();
}

function renderShortcutsBody() {
  const wrap = $('settings-shortcut-table');
  if (!wrap) return;
  wrap.innerHTML = '';
  const needle = panel.search.trim().toLowerCase();
  const rows = panel.commands.filter((command) => {
    if (!needle) return true;
    return [command.title, command.category, effectiveChord(command.id), command.id]
      .join(' ')
      .toLowerCase()
      .includes(needle);
  });
  const table = el('table', { className: 'data-table shortcuts-table' });
  const head = el('tr', {}, [
    el('th', { textContent: term('shell.settings.shortcuts.command') }),
    el('th', { textContent: term('shell.settings.shortcuts.category') }),
    el('th', { textContent: term('shell.settings.shortcuts.current') }),
    el('th', { textContent: term('shell.settings.shortcuts.source') }),
    el('th', { textContent: term('shell.settings.shortcuts.actions') }),
  ]);
  const thead = el('thead', {}, [head]);
  const tbody = el('tbody');
  rows.forEach((command) => {
    const tr = el('tr', { className: 'shortcut-row' });
    tr.dataset.command = command.id;
    tr.appendChild(el('td', { textContent: command.title }));
    tr.appendChild(el('td', { textContent: command.category }));
    const chord = effectiveChord(command.id);
    tr.appendChild(el('td', { className: 'chord-cell', textContent: chord || app.term('settings.l1074_0') }));
    tr.appendChild(
      el('td', {
        textContent: term(
          sourceOf(command.id) === 'user'
            ? 'shell.settings.source.user'
            : 'shell.settings.source.default',
        ),
      }),
    );
    const cell = el('td', { className: 'shortcut-actions' });
    const conflict = conflictText(command.id);
    if (panel.recording && panel.recording.id === command.id) {
      cell.appendChild(el('span', { className: 'shortcut-recording', textContent: app.msg('settings.l1087_0') }));
    }
    if (conflict) {
      cell.appendChild(el('span', { className: 'shortcut-conflict', textContent: conflict }));
    }
    const record = el('button', { type: 'button', className: 'mini-btn', textContent: term('shell.settings.shortcuts.record') });
    record.addEventListener('click', () => {
      panel.recording = { id: command.id, pending: null };
      status(app.msg('settings.l1095_0'));
      renderShortcutsBody();
    });
    const reset = el('button', { type: 'button', className: 'mini-btn', textContent: term('shell.settings.shortcuts.reset') });
    reset.addEventListener('click', () => {
      delete panel.overrides[command.id];
      panel.recording = null;
      panel.dirty = true;
      render();
    });
    const clear = el('button', { type: 'button', className: 'mini-btn', textContent: term('shell.settings.shortcuts.clear') });
    clear.addEventListener('click', () => {
      panel.overrides[command.id] = '';
      panel.recording = null;
      panel.dirty = true;
      render();
    });
    cell.appendChild(record);
    cell.appendChild(reset);
    cell.appendChild(clear);
    tr.appendChild(cell);
    tbody.appendChild(tr);
  });
  table.appendChild(thead);
  table.appendChild(tbody);
  wrap.appendChild(table);

  const conflicts = conflictList();
  const saveButton = $('settings-save');
  if (saveButton) saveButton.disabled = conflicts.length > 0;
  if (conflicts.length) status(conflicts[0].message, true);
}

/* ---------------- 导入 / 导出 ---------------- */
function importKeybindings(fileInput) {
  const file = fileInput.files && fileInput.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    try {
      const data = JSON.parse(String(reader.result || '[]'));
      const overrides = {};
      if (Array.isArray(data)) {
        data.forEach((entry) => {
          if (entry && entry.command && typeof entry.key === 'string') {
            overrides[entry.command] = entry.key;
          }
        });
      } else if (data && typeof data === 'object') {
        Object.keys(data).forEach((key) => {
          if (typeof data[key] === 'string') overrides[key] = data[key];
        });
      }
      const known = new Set(panel.commands.map((command) => command.id));
      const unknown = Object.keys(overrides).filter((id) => !known.has(id));
      if (unknown.length) {
        status(app.msg('settings.l1151_0', { join: unknown.slice(0, 3).join('、') }), true);
        return;
      }
      panel.overrides = overrides;
      panel.draft.keybindings = { ...overrides };
      panel.dirty = true;
      status(app.msg('settings.l1157_0', { length: Object.keys(overrides).length }));
      render();
    } catch (err) {
      status(app.msg('settings.l1160_0', { message: err.message }), true);
    }
  };
  reader.readAsText(file);
}

function exportKeybindings() {
  const entries = Object.keys(panel.overrides)
    .filter((id) => panel.overrides[id])
    .map((id) => ({ key: panel.overrides[id], command: id }));
  const blob = new Blob([JSON.stringify(entries, null, 2)], { type: 'application/json' });
  const link = el('a', { href: URL.createObjectURL(blob), download: 'keybindings.json' });
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

/* ---------------- 打开 / 页签 / 启动 ---------------- */
export async function open(tab) {
  if (tab) panel.tab = tab;
  if (!panel.inited) init();
  await refresh();
  try {
    const body = await app.api('/api/ui-version');
    panel.version = body.data;
  } catch (err) {
    panel.version = null;
  }
  render();
}

function setTab(tab) {
  panel.tab = tab;
  panel.recording = null;
  render();
}

function resetTab() {
  if (panel.tab === 'shortcuts') {
    panel.overrides = {};
    panel.draft.keybindings = {};
    panel.dirty = true;
    status(app.msg('settings.l1203_0'));
    render();
    return;
  }
  if (panel.tab === 'general') {
    panel.draft.general = clone(panel.defaults.general || {});
  } else if (panel.tab === 'storage') {
    panel.draft.paths = clone(panel.defaults.paths || {});
    panel.migrate = false;
  } else if (panel.tab === 'run') {
    panel.draft.server = clone(panel.defaults.server || {});
  }
  panel.dirty = true;
  status(app.msg('settings.l1216_0'));
  render();
}

function cancel() {
  panel.recording = null;
  panel.dirty = false;
  refresh();
  status(app.msg('settings.l1224_0'));
}

function init() {
  panel.inited = true;
  document.querySelectorAll('.settings-tab').forEach((tab) => {
    tab.addEventListener('click', () => setTab(tab.dataset.settingsTab));
  });
  const saveButton = $('settings-save');
  if (saveButton) saveButton.addEventListener('click', save);
  const cancelButton = $('settings-cancel');
  if (cancelButton) cancelButton.addEventListener('click', cancel);
  const resetButton = $('settings-reset');
  if (resetButton) resetButton.addEventListener('click', resetTab);
  document.addEventListener('keydown', onRecordKey, true);
}

export function initSettings(options) {
  panel.onSaved = options && options.onSaved;
  init();
}

export const DEFAULTS_FOR_TESTS = {
  get RESERVED() {
    return panel.reserved;
  },
};
