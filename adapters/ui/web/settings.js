/* 设置面板（b-386）：五个页签 + 快捷键注册表编辑 + 存储位置 + 关于。

 * 只经 server 的 settings API 持久化；命令注册表来自 /api/commands，默认键位由
 * 注册表提供，settings.json 只存用户覆盖。 */

import * as app from './app.js';
import { iconSvg } from './icons.mjs';
import * as commandRegistry from './command_registry.mjs';
import { getView, hasView, registeredViews } from './view_registry.mjs';
import * as pluginManager from './plugin_manager.mjs';
import * as iconCrop from './icon_crop.mjs';
import { downloadPluginGuide } from './plugin_guide.mjs';
import { openTourCatalog } from './tour.mjs';
import { OPEN_SOURCE_REFS } from './open_source_refs.mjs';
import {
  hasSettingsPanel,
  registeredSettingsPanels,
  settingsPanelSource,
} from './settings_registry.mjs';
import { withFrontendSource } from './frontend_source.mjs';
import { getUiState } from './ui_host.mjs';
import { navigate, readOnlyState } from './slot_host.mjs';
import { serviceContext, serviceContextFor } from './services.mjs';
import { eventContext, eventContextFor } from './events.mjs';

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
  dependencies: null,
  dependenciesLoading: false,
  dependenciesError: null,
  version: null,
  updateInfo: null,
  onSaved: null,
  onUiStateSync: null,
  inited: false,
  pluginRestarting: false,
  pluginSettingsSelected: null,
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
  panel.draft.dependencies = panel.draft.dependencies || { python: null, r: null };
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
  if (isPluginSettingsTab(panel.tab)) return;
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
    network: panel.draft.network || clone(panel.defaults.network || {}),
    keybindings: { ...panel.overrides },
    migrate: panel.migrate,
  };
  if (panel.draft.dependencies) {
    payload.dependencies = {
      python: panel.draft.dependencies.python || null,
      r: panel.draft.dependencies.r || null,
    };
  }
  payload.paths.migrate_on_change = panel.migrate;
  try {
    const body = await app.api('/api/settings', app.postOptions(payload));
    status(app.msg('settings.l135_0'));
    panel.settings = body.data.settings || panel.settings;
    panel.effective = body.data.effective || panel.effective;
    panel.overrides = { ...(panel.settings.keybindings || {}) };
    panel.dependencies = null;
    panel.dependenciesLoading = false;
    panel.dependenciesError = null;
    panel.draft.dependencies = clone(panel.settings.dependencies || { python: null, r: null });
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
  /* b-1054：单字符非字母数字的 Shift 符号键（如 Shift+/ 产生 '?'）归一为符号本身，
     不再重复加 Shift，Ctrl+Shift+/ 记作 Ctrl+?。 */
  const shiftSymbol = key.length === 1 && !/[A-Za-z0-9]/.test(key);
  if (event.shiftKey && !shiftSymbol) mods.push('Shift');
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
  if (isPluginSettingsTab(panel.tab)) {
    const target = pluginSettingsPanelId(panel.tab);
    const visible = visiblePluginSettingsEntries().some((entry) => entry.desc.id === target);
    if (visible) {
      panel.pluginSettingsSelected = target;
    } else {
      releasePluginSettings();
      const next = firstVisiblePluginSettingsPanel();
      if (next) {
        panel.tab = pluginSettingsTabId(next.id);
        panel.pluginSettingsSelected = next.id;
      } else {
        panel.tab = 'plugins';
        panel.pluginSettingsSelected = null;
      }
    }
  }
  document.querySelectorAll('.settings-tab').forEach((tab) => {
    const active = tab.dataset.settingsTab === panel.tab;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  const saveButton = $('settings-save');
  if (saveButton) saveButton.disabled = conflictList().length > 0;
  syncSettingsActionsRow();
  renderPluginSettingsNav();
  const body = $('settings-body');
  if (!body) return;
  if (!isPluginSettingsTab(panel.tab)) clearPluginSettingsView();
  body.innerHTML = '';
  if (panel.tab === 'general') renderGeneral(body);
  else if (panel.tab === 'shortcuts') renderShortcuts(body);
  else if (panel.tab === 'storage') renderStorage(body);
  else if (panel.tab === 'dependencies') renderDependencies(body);
  else if (panel.tab === 'run') renderRun(body);
  else if (panel.tab === 'network') renderNetwork(body);
  else if (panel.tab === 'plugins') renderPlugins(body);
  else if (isPluginSettingsTab(panel.tab)) renderPluginSettingsTab(body);
  else if (panel.tab === 'about') renderAbout(body);
}

function field(code, controlId, hintCode, control) {
  const box = el('div', { className: 'field field-row' });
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
  const box = el('div', { className: 'field field-row' });
  box.appendChild(el('label', { textContent: term(code), htmlFor: input.id }));
  box.appendChild(row);
  box.appendChild(el('p', { className: 'hint', textContent: helpText(hintCode) }));
  if (section === 'paths' && key === 'shared_library' && !panel.draft.paths.shared_library) {
    box.appendChild(el('span', { className: 'badge-inline', textContent: term('shell.settings.storage.unset') }));
  }
  return box;
}

function settingsGroupTitle(text) {
  return el('h3', { className: 'settings-group-title', textContent: text });
}

function renderGeneral(body) {
  const general = panel.draft.general;
  body.appendChild(settingsGroupTitle('常规'));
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
  body.appendChild(settingsGroupTitle('主题与外观'));
  renderThemeSettings().forEach((node) => body.appendChild(node));
  body.appendChild(settingsGroupTitle('急性判据'));
  body.appendChild(renderAcuteSettings());
}

/* ---------------- b-1493：风格包与外观（设置 → 通用内；只用 data-* 不新增静态 id） ---------------- */
const APPEARANCE_CODES = {
  system: 'shell.settings.general.appearance_system',
  light: 'shell.settings.general.appearance_light',
  dark: 'shell.settings.general.appearance_dark',
};

function themeDocumentElement() {
  if (typeof document === 'undefined') return null;
  return document.documentElement || null;
}

function applyAppearanceToDocument(value) {
  if (value !== 'system' && value !== 'light' && value !== 'dark') return;
  const root = themeDocumentElement();
  if (root && root.dataset) root.dataset.appearance = value;
}

/* b-1528：主题/外观切换已由 /api/themes/use 落盘，同步宿主内存态，避免 shell.js 的
   300ms 防抖 ui-state 持久化拿旧 uiState.theme 覆盖服务端刚写入的值。 */
function syncShellUiState(patch) {
  if (!patch || typeof panel.onUiStateSync !== 'function') return;
  panel.onUiStateSync(patch);
}

/* ---------------- b-1573：界面字号缩放（0.85–1.25 步进 0.05；ui-state.font_scale） ----------------
 * 只缩放宿主 --tox-font-size-* 基于 token 的文字（乘数写在 style.css 的 calc 里）；
 * 即时应用到 html 根变量 --tox-ui-font-scale 并 POST /api/ui-state 持久化，失败回滚旧值。 */
const FONT_SCALE_PERCENT_MIN = 85;
const FONT_SCALE_PERCENT_MAX = 125;
const FONT_SCALE_PERCENT_STEP = 5;
let fontScalePersisted = null;
let fontScaleChain = Promise.resolve();

function normalizeFontScale(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return 1;
  const percent = Math.round(num * 100);
  if (Math.abs(num * 100 - percent) > 1e-6) return 1;
  if (
    percent < FONT_SCALE_PERCENT_MIN ||
    percent > FONT_SCALE_PERCENT_MAX ||
    (percent - FONT_SCALE_PERCENT_MIN) % FONT_SCALE_PERCENT_STEP !== 0
  ) {
    return 1;
  }
  return percent / 100;
}

function currentFontScale() {
  const root = themeDocumentElement();
  try {
    const raw = root && root.style && typeof root.style.getPropertyValue === 'function'
      ? root.style.getPropertyValue('--tox-ui-font-scale')
      : '';
    const parsed = parseFloat(raw);
    if (Number.isFinite(parsed)) return normalizeFontScale(parsed);
  } catch (_) {
    /* ignore */
  }
  return 1;
}

function applyFontScaleToDocument(value) {
  const scale = normalizeFontScale(value);
  const root = themeDocumentElement();
  if (root && root.style && typeof root.style.setProperty === 'function') {
    root.style.setProperty('--tox-ui-font-scale', String(scale));
  }
  return scale;
}

function saveFontScale(value) {
  const next = normalizeFontScale(value);
  if (fontScalePersisted == null) fontScalePersisted = currentFontScale();
  applyFontScaleToDocument(next);
  syncShellUiState({ font_scale: next });
  const run = async () => {
    const previous = fontScalePersisted;
    try {
      const body = await app.api('/api/ui-state', app.postOptions({ font_scale: next }));
      const applied = normalizeFontScale(
        body && body.data && body.data.font_scale !== undefined ? body.data.font_scale : next,
      );
      fontScalePersisted = applied;
      applyFontScaleToDocument(applied);
      syncShellUiState({ font_scale: applied });
      return applied;
    } catch (err) {
      fontScalePersisted = previous;
      applyFontScaleToDocument(previous);
      syncShellUiState({ font_scale: previous });
      status(app.msg('shell.font_scale.save_failed'), true);
      return null;
    }
  };
  const task = fontScaleChain.then(run, run);
  fontScaleChain = task.catch(() => null);
  return task;
}

function renderFontScaleSettings() {
  const initial = currentFontScale();
  const range = el('input', { className: 'font-scale-range', type: 'range' });
  range.min = String(FONT_SCALE_PERCENT_MIN);
  range.max = String(FONT_SCALE_PERCENT_MAX);
  range.step = String(FONT_SCALE_PERCENT_STEP);
  range.value = String(Math.round(initial * 100));
  range.setAttribute('data-font-scale-range', '');
  range.setAttribute('aria-label', term('shell.settings.general.font_scale', '界面字号'));
  const valueEl = el('span', { className: 'font-scale-value', textContent: `${range.value}%` });
  valueEl.setAttribute('data-font-scale-value', '');
  const resetButton = el('button', {
    type: 'button',
    className: 'secondary font-scale-reset',
    textContent: term('shell.settings.general.font_scale_reset', '恢复 100%'),
  });
  resetButton.setAttribute('data-font-scale-reset', '');
  const applyControl = async (percent) => {
    range.value = String(percent);
    valueEl.textContent = `${percent}%`;
    const applied = await saveFontScale(percent / 100);
    if (Number(range.value) !== percent) return;
    const appliedPercent = Math.round((applied == null ? currentFontScale() : applied) * 100);
    range.value = String(appliedPercent);
    valueEl.textContent = `${appliedPercent}%`;
  };
  range.addEventListener('input', () => {
    void applyControl(Number(range.value));
  });
  range.addEventListener('change', () => {
    void applyControl(Number(range.value));
  });
  resetButton.addEventListener('click', () => {
    void applyControl(100);
  });
  const control = el('div', { className: 'font-scale-control' });
  control.appendChild(range);
  control.appendChild(valueEl);
  control.appendChild(resetButton);
  const box = fieldWithoutId(
    'shell.settings.general.font_scale',
    'shell.settings.general.font_scale',
    control,
  );
  box.classList.add('font-scale-field');
  return box;
}

function themeStylesheetHref(themeId, url) {
  /* b-1495：入口 URL 以服务端返回的 manifest.entry 为准（可含子目录）；缺失时回落 theme.css。 */
  if (typeof url === 'string' && url.startsWith('/themes/')) return url;
  return `/themes/${encodeURIComponent(themeId)}/theme.css`;
}

function mountThemeStylesheet(themeId, url) {
  /* 插入新 <link data-theme-link> 并等 load / error；不改旧 link 与持久化。 */
  return new Promise((resolve) => {
    const root = themeDocumentElement();
    if (!root || typeof document.createElement !== 'function' || !document.head) {
      resolve(null);
      return;
    }
    const next = document.createElement('link');
    next.rel = 'stylesheet';
    next.href = themeStylesheetHref(themeId, url);
    next.dataset.themeLink = themeId;
    let settled = false;
    const done = (okay) => {
      if (settled) return;
      settled = true;
      if (okay) {
        resolve(next);
      } else {
        next.remove();
        resolve(null);
      }
    };
    next.addEventListener('load', () => done(true));
    next.addEventListener('error', () => done(false));
    document.head.appendChild(next);
  });
}

async function saveThemeSelection(change) {
  /* b-1495：先换样式表（load 成功）再持久化，失败时 ui-state 与旧 link 均保持不变。 */
  const root = themeDocumentElement();
  const previousTheme = root && root.dataset ? root.dataset.theme || '' : '';
  const previousAppearance = root && root.dataset ? root.dataset.appearance || '' : '';
  const oldLink = typeof document !== 'undefined' && typeof document.querySelector === 'function'
    ? document.querySelector('link[data-theme-link]')
    : null;
  let mounted = null;
  if (change.theme) {
    mounted = await mountThemeStylesheet(change.theme, change.url || '');
    if (!mounted) {
      status(app.msg('shell.theme.switch_failed'), true);
      return null;
    }
    /* b-1528：新样式表就绪后、POST 前先同步宿主 uiState，避免在途的 300ms 防抖写盘把旧 theme 写回服务端。 */
    syncShellUiState({ theme: change.theme });
  }
  if (change.appearance) syncShellUiState({ appearance: change.appearance });
  try {
    const payload = change.theme
      ? { theme: change.theme, ...(change.appearance ? { appearance: change.appearance } : {}) }
      : { appearance: change.appearance };
    const body = await app.api('/api/themes/use', app.postOptions(payload));
    const data = body.data || {};
    if (change.theme) {
      if (data.current && data.current !== change.theme) {
        /* 服务端解析出不同主题（回退 / 规范化）：改挂服务端返回的入口。 */
        mounted.remove();
        mounted = await mountThemeStylesheet(data.current, data.url || '');
        if (!mounted) {
          status(app.msg('shell.theme.switch_failed'), true);
          syncShellUiState({ theme: previousTheme });
          return null;
        }
      }
      if (oldLink && oldLink !== mounted) oldLink.remove();
      const appliedTheme = data.current || change.theme;
      if (root && root.dataset) root.dataset.theme = appliedTheme;
      syncShellUiState({ theme: appliedTheme });
    }
    if (change.appearance) {
      const appliedAppearance = data.appearance || change.appearance;
      applyAppearanceToDocument(appliedAppearance);
      syncShellUiState({ appearance: appliedAppearance });
    }
    status(app.msg('shell.theme.switched'));
    return data;
  } catch (err) {
    if (mounted) mounted.remove();
    if (change.theme && previousTheme) syncShellUiState({ theme: previousTheme });
    if (change.appearance && previousAppearance) syncShellUiState({ appearance: previousAppearance });
    status(app.msg('shell.theme.switch_failed'), true);
    return null;
  }
}

function fieldWithoutId(code, hintCode, control) {
  const box = el('div', { className: 'field field-row' });
  box.appendChild(el('label', { textContent: term(code) }));
  box.appendChild(control);
  box.appendChild(el('p', { className: 'hint', textContent: helpText(hintCode) }));
  return box;
}

function renderThemeSettings() {
  const themeSelect = el('select', { className: 'theme-select' });
  themeSelect.setAttribute('data-theme-select', '');
  const appearanceSelect = el('select', { className: 'appearance-select' });
  appearanceSelect.setAttribute('data-appearance-select', '');
  Object.keys(APPEARANCE_CODES).forEach((value) => {
    appearanceSelect.appendChild(
      el('option', { value, textContent: term(APPEARANCE_CODES[value], value) }),
    );
  });
  const rootEl = themeDocumentElement();
  const currentAppearance = (rootEl && rootEl.dataset && rootEl.dataset.appearance) || 'system';
  appearanceSelect.value = currentAppearance in APPEARANCE_CODES ? currentAppearance : 'system';
  appearanceSelect.addEventListener('change', async () => {
    const previous = (themeDocumentElement() || {}).dataset?.appearance || 'system';
    const data = await saveThemeSelection({ appearance: appearanceSelect.value });
    if (!data) appearanceSelect.value = previous;
  });

  themeSelect.appendChild(
    el('option', { value: '', textContent: term('shell.settings.general.theme_loading') }),
  );
  themeSelect.disabled = true;
  let usable = [];
  themeSelect.addEventListener('change', async () => {
    const previous = (themeDocumentElement() || {}).dataset?.theme || '';
    const item = usable.find((entry) => entry && entry.id === themeSelect.value);
    const data = await saveThemeSelection({ theme: themeSelect.value, url: item ? item.url : '' });
    if (!data) themeSelect.value = previous;
  });

  const failThemeList = () => {
    themeSelect.innerHTML = '';
    themeSelect.appendChild(
      el('option', { value: '', textContent: term('shell.settings.general.theme_unavailable') }),
    );
    themeSelect.disabled = true;
  };

  /* 主题列表由 shell.js 启动时拉一次放进 app.state.themes（render 不触发请求）。 */
  const data = app.state && app.state.themes ? app.state.themes : null;
  const themes = data && Array.isArray(data.themes) ? data.themes : [];
  usable = themes.filter((item) => item && item.valid);
  if (!usable.length) {
    failThemeList();
  } else {
    themeSelect.innerHTML = '';
    usable.forEach((item) => {
      themeSelect.appendChild(el('option', { value: item.id, textContent: item.name || item.id }));
    });
    themeSelect.value = data.current || data.requested || usable[0].id;
    themeSelect.disabled = false;
    if (data.appearance && data.appearance in APPEARANCE_CODES) {
      appearanceSelect.value = data.appearance;
      applyAppearanceToDocument(data.appearance);
    }
  }

  return [
    fieldWithoutId('shell.settings.general.theme', 'shell.settings.general.theme', themeSelect),
    fieldWithoutId('shell.settings.general.appearance', 'shell.settings.general.appearance', appearanceSelect),
    renderFontScaleSettings(),
    renderThemeManage(),
  ];
}

/* ---------------- b-1522：主题管理区（列表 / 切换 / 导入 zip / 删除；class + data-* 无静态 id） ---------------- */
const THEME_SOURCE_CODES = {
  builtin: ['shell.settings.general.theme_source_builtin', '内建'],
  preset: ['shell.settings.general.theme_source_preset', '预置'],
  user: ['shell.settings.general.theme_source_user', '用户'],
};

function themeSourceBadge(source) {
  const entry = THEME_SOURCE_CODES[source];
  return entry ? term(entry[0], entry[1]) : String(source || '');
}

function clearChildren(node) {
  while (node && node.children && node.children.length) node.removeChild(node.children[0]);
}

async function refreshThemeList() {
  const body = await app.api('/api/themes');
  const data = body.data || null;
  app.state.themes = data;
  return data;
}

function installThemeZip(file) {
  return app.api('/api/themes/install', {
    method: 'POST',
    headers: { 'Content-Type': 'application/zip' },
    body: file,
  });
}

function uninstallTheme(themeId) {
  return app.api('/api/themes/uninstall', app.postOptions({ theme: themeId }));
}

function confirmUninstallTheme(item) {
  return new Promise((resolve, reject) => {
    app.askConfirm(
      app.msg('shell.theme.uninstall_confirm', { name: item.name || item.id }),
      () => {
        app.closeConfirm();
        uninstallTheme(item.id).then(() => resolve(true), reject);
      },
      { onCancel: () => resolve(false), focusCancel: true },
    );
  });
}

async function syncCurrentTheme(data) {
  /* 删除当前主题后服务端已把 ui-state 重置为默认主题：同步 DOM 的 <html data-theme> 与样式表 link。 */
  const root = themeDocumentElement();
  const serverCurrent = data && data.current ? data.current : '';
  if (!root || !root.dataset || !serverCurrent) return;
  if (root.dataset.theme === serverCurrent) return;
  const item = (Array.isArray(data.themes) ? data.themes : []).find((entry) => entry && entry.id === serverCurrent);
  const oldLink = typeof document !== 'undefined' && typeof document.querySelector === 'function'
    ? document.querySelector('link[data-theme-link]')
    : null;
  const mounted = await mountThemeStylesheet(serverCurrent, item ? item.url || '' : '');
  if (!mounted) return;
  if (oldLink && oldLink !== mounted) oldLink.remove();
  root.dataset.theme = serverCurrent;
  syncShellUiState({ theme: serverCurrent });
  const themeSelect = typeof document !== 'undefined' && typeof document.querySelector === 'function'
    ? document.querySelector('select[data-theme-select]')
    : null;
  if (themeSelect) themeSelect.value = serverCurrent;
}

async function reloadThemesAndSync() {
  const data = await refreshThemeList();
  if (data) await syncCurrentTheme(data);
  return data;
}

function buildThemeManage(data, handlers) {
  const actions = handlers || {};
  const wrap = el('div', { className: 'theme-manage' });
  const toolbar = el('div', { className: 'theme-manage-toolbar' });
  const importButton = el('button', {
    type: 'button',
    className: 'secondary',
    textContent: term('shell.settings.general.theme_import', '导入'),
  });
  importButton.setAttribute('data-theme-action', 'import');
  const fileInput = el('input', { type: 'file', accept: '.zip,application/zip', hidden: true });
  fileInput.setAttribute('data-theme-file', '');
  const list = el('div', { className: 'theme-manage-list' });
  const statusNode = el('p', { className: 'theme-manage-status' });
  statusNode.setAttribute('role', 'status');
  statusNode.setAttribute('aria-live', 'polite');

  let currentData = data && typeof data === 'object' ? data : { themes: [] };

  const setStatus = (text, isError) => {
    statusNode.textContent = text || '';
    statusNode.classList.toggle('error', Boolean(isError));
  };

  const runUse = (item) => {
    (async () => {
      try {
        const okay = await actions.use(item);
        if (!okay) {
          setStatus(app.msg('shell.theme.switch_failed'), true);
          return;
        }
        setStatus(app.msg('shell.theme.switched'), false);
        currentData = await actions.reload();
        paint();
      } catch (err) {
        app.handleError(err);
        setStatus((err && err.message) || app.msg('shell.theme.switch_failed'), true);
      }
    })();
  };

  const runInstall = (file) => {
    (async () => {
      try {
        await actions.install(file);
        setStatus(app.msg('shell.theme.installed', { name: (file && file.name) || '' }), false);
        currentData = await actions.reload();
        paint();
      } catch (err) {
        app.handleError(err);
        setStatus((err && err.message) || app.msg('shell.theme.install_failed'), true);
      }
    })();
  };

  const runUninstall = (item) => {
    (async () => {
      try {
        const removed = await actions.uninstall(item);
        if (!removed) return;
        setStatus(app.msg('shell.theme.uninstalled', { name: item.name || item.id }), false);
        currentData = await actions.reload();
        paint();
      } catch (err) {
        app.handleError(err);
        setStatus((err && err.message) || app.msg('shell.theme.uninstall_failed'), true);
      }
    })();
  };

  const paint = () => {
    clearChildren(list);
    currentData = currentData && typeof currentData === 'object' ? currentData : { themes: [] };
    const themes = Array.isArray(currentData.themes) ? currentData.themes : [];
    const current = currentData.current || '';
    if (!themes.length) {
      list.appendChild(el('p', {
        className: 'hint',
        textContent: term('shell.settings.general.theme_unavailable', '主题不可用'),
      }));
      return;
    }
    themes.forEach((item) => {
      if (!item || !item.id) return;
      const source = item.source || 'user';
      const node = el('div', { className: 'theme-item' });
      node.setAttribute('data-theme-id', item.id);
      node.setAttribute('data-theme-source', source);
      if (item.id === current) node.setAttribute('data-theme-current', 'true');
      if (!item.valid) node.setAttribute('data-theme-invalid', 'true');

      const main = el('div', { className: 'theme-item-main' });
      const title = el('div', { className: 'theme-item-title' });
      title.appendChild(el('span', { className: 'theme-item-name', textContent: item.name || item.id }));
      const badge = el('span', { className: 'theme-item-source', textContent: themeSourceBadge(source) });
      badge.setAttribute('data-theme-source-badge', source);
      title.appendChild(badge);
      if (item.id === current) {
        title.appendChild(el('span', {
          className: 'theme-item-current',
          textContent: term('shell.settings.general.theme_current', '当前'),
        }));
      }
      main.appendChild(title);
      const metaParts = [item.id];
      if (item.version) metaParts.push(item.version);
      main.appendChild(el('div', { className: 'theme-item-meta', textContent: metaParts.join(' · ') }));
      if (!item.valid) {
        main.appendChild(el('div', {
          className: 'theme-item-error',
          textContent: String(item.manifest_error || term('shell.settings.general.theme_invalid', '无效主题')),
        }));
      }
      node.appendChild(main);

      const rowActions = el('div', { className: 'theme-item-actions' });
      const useButton = el('button', {
        type: 'button',
        className: 'secondary',
        textContent: term('shell.settings.general.theme_use', '使用'),
      });
      useButton.setAttribute('data-theme-action', 'use');
      useButton.disabled = !item.valid || item.id === current;
      useButton.addEventListener('click', () => runUse(item));
      rowActions.appendChild(useButton);
      if (source === 'preset' || source === 'user') {
        const removeButton = el('button', {
          type: 'button',
          className: 'danger',
          textContent: term('shell.settings.general.theme_delete', '删除'),
        });
        removeButton.setAttribute('data-theme-action', 'uninstall');
        removeButton.addEventListener('click', () => runUninstall(item));
        rowActions.appendChild(removeButton);
      }
      node.appendChild(rowActions);
      list.appendChild(node);
    });
  };

  importButton.addEventListener('click', () => {
    if (typeof fileInput.click === 'function') fileInput.click();
  });
  fileInput.addEventListener('change', () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    const task = runInstall(file);
    fileInput.value = '';
    return task;
  });

  toolbar.appendChild(importButton);
  toolbar.appendChild(fileInput);
  wrap.appendChild(toolbar);
  wrap.appendChild(list);
  wrap.appendChild(statusNode);
  paint();
  return wrap;
}

function renderThemeManage() {
  const box = el('div', { className: 'field' });
  box.appendChild(el('label', { textContent: term('shell.settings.general.theme_manage', '主题管理') }));
  box.appendChild(el('p', { className: 'hint', textContent: helpText('shell.settings.general.theme_manage') }));
  const data = app.state && app.state.themes ? app.state.themes : null;
  box.appendChild(buildThemeManage(data, {
    use: async (item) => {
      const result = await saveThemeSelection({ theme: item.id, url: item.url || '' });
      if (!result) return false;
      const themeSelect = typeof document !== 'undefined' && typeof document.querySelector === 'function'
        ? document.querySelector('select[data-theme-select]')
        : null;
      if (themeSelect) themeSelect.value = item.id;
      return true;
    },
    install: (file) => installThemeZip(file),
    uninstall: (item) => confirmUninstallTheme(item),
    reload: () => reloadThemesAndSync(),
  }));
  return box;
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
  // b-1084：统一数据根（默认 ~/.toxlib）；显式状态/缓存目录仍优先。
  body.appendChild(
    pathRow('shell.settings.storage.data_root', 'shell.settings.storage.data_root', 'data_root', 'paths', true),
  );
  const effectiveIds = ['data_root', 'local_state', 'cache', 'r_portable', 'skill_source'];
  const effectiveItems = (panel.effective.items || []).filter((item) => effectiveIds.includes(item.id));
  if (effectiveItems.length) {
    const box = el('div', { className: 'field' });
    box.appendChild(el('label', { textContent: term('shell.settings.about.paths') }));
    const table = el('table', { className: 'data-table settings-paths' });
    const tbody = el('tbody');
    effectiveItems.forEach((item) => {
      const tr = el('tr');
      tr.appendChild(el('td', { textContent: item.name }));
      tr.appendChild(
        el('td', { className: 'path-cell', textContent: item.path || term('shell.settings.storage.unset') }),
      );
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    box.appendChild(table);
    box.appendChild(el('p', { className: 'hint', textContent: helpText('shell.settings.storage.data_root') }));
    body.appendChild(box);
  }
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

function normalizeDependencyPath(value) {
  const raw = String(value == null ? '' : value).trim();
  if (!raw) return '';
  return raw.replace(/\\/g, '/').replace(/\/+/g, '/').toLowerCase();
}

function dependencyIdentity(kind, item) {
  const norm = normalizeDependencyPath(item && (item.executable || item.path));
  if (!norm) return '';
  if (kind === 'r') {
    const match = norm.match(/^(.*?)\/(?:bin\/(?:x64\/)?rscript(?:\.exe|\.cmd)?|resources\/bin\/rscript)$/);
    if (match) return `install:${match[1]}`;
  }
  return `exe:${norm}`;
}

function dedupeDependencyCandidates(kind, candidates) {
  // 与 adapters/dependency_probe.py dedupe_candidates 同口径：同一安装只列一次。
  const seen = new Set();
  const out = [];
  (Array.isArray(candidates) ? candidates : []).forEach((item) => {
    if (!item || typeof item !== 'object') return;
    const key = dependencyIdentity(kind, item);
    if (!key || seen.has(key)) return;
    seen.add(key);
    out.push(item);
  });
  return out;
}

function groupDependencyCandidates(candidates) {
  const groups = {};
  (Array.isArray(candidates) ? candidates : []).forEach((item) => {
    const key = item.source || 'unknown';
    if (!groups[key]) groups[key] = [];
    groups[key].push(item);
  });
  return groups;
}

function resolveDependencySelection(kind, selected, candidates) {
  // 与 dependency_probe.resolve_selection 同口径（auto/null → 首个适用候选，否则下载官方）。
  if (selected) {
    return { mode: 'reuse', executable: selected, download: false, auto: false };
  }
  const list = dedupeDependencyCandidates(kind, candidates);
  const picked = list.find((item) => item && item.applicable);
  if (picked) {
    return { mode: 'reuse', executable: picked.executable || picked.path, download: false, auto: true };
  }
  return { mode: 'download', executable: null, download: true, auto: true };
}

function renderDependencyKind(kind, candidates) {
  const titleCode = kind === 'python' ? 'shell.settings.dependencies.python' : 'shell.settings.dependencies.r';
  const box = el('div', { className: 'field' });
  box.appendChild(el('label', { textContent: term(titleCode, kind === 'python' ? 'Python' : 'R') }));
  const selected = panel.draft.dependencies ? panel.draft.dependencies[kind] : null;
  const current = panel.dependencies.current ? panel.dependencies.current[kind] : null;
  const currentText = current
    ? `${term('shell.settings.dependencies.current', '当前选择')}：${current.version || '未知版本'} · ${current.source} · ${current.executable} · ${current.applicable ? term('shell.settings.dependencies.applicable', '适用') : term('shell.settings.dependencies.inapplicable', '不适用') + '（' + (current.reason || '') + '）'}`
    : `${term('shell.settings.dependencies.current', '当前选择')}：${term('shell.settings.dependencies.auto', '自动选择')}`;
  box.appendChild(el('p', { className: 'hint', textContent: currentText }));

  const autoLabel = el('label', { className: 'inline-check' });
  const autoInput = el('input', { type: 'radio', name: `settings-dep-${kind}`, id: `settings-dep-${kind}-auto` });
  autoInput.checked = !selected;
  autoInput.addEventListener('change', () => {
    panel.draft.dependencies[kind] = null;
    panel.dirty = true;
    render();
  });
  autoLabel.appendChild(autoInput);
  autoLabel.appendChild(document.createTextNode(term('shell.settings.dependencies.auto', '自动选择')));
  box.appendChild(autoLabel);

  let list = dedupeDependencyCandidates(kind, Array.isArray(candidates) ? candidates : []);
  if (selected && current && !list.some((item) => item.executable === selected)) {
    list = [current, ...list];
  }
  const groups = groupDependencyCandidates(list);
  Object.keys(groups).forEach((source) => {
    box.appendChild(el('p', { className: 'hint', textContent: `${term('shell.settings.dependencies.source', '来源')}：${source}` }));
    groups[source].forEach((item) => {
      const row = el('label', { className: 'inline-check' });
      const input = el('input', { type: 'radio', name: `settings-dep-${kind}`, value: item.executable || '' });
      input.checked = selected === item.executable;
      input.disabled = !item.applicable;
      input.addEventListener('change', () => {
        panel.draft.dependencies[kind] = item.executable;
        panel.dirty = true;
        render();
      });
      row.appendChild(input);
      const verdict = item.applicable
        ? term('shell.settings.dependencies.applicable', '适用')
        : `${term('shell.settings.dependencies.inapplicable', '不适用')}：${item.reason || ''}`;
      row.appendChild(document.createTextNode(
        `${item.version || '未知版本'} · ${item.path || item.executable || ''} · ${verdict}`,
      ));
      box.appendChild(row);
    });
  });
  if (!list.length) {
    box.appendChild(el('p', {
      className: 'hint',
      textContent: term('shell.settings.dependencies.scan_empty', '未发现可用候选，将下载官方依赖'),
    }));
  }
  const resolved = (panel.dependencies.resolved && panel.dependencies.resolved[kind])
    || resolveDependencySelection(kind, selected, list);
  const resolvedText = resolved.mode === 'reuse'
    ? `${term('shell.settings.dependencies.resolved', '生效方式')}：复用 ${resolved.executable || ''}`
    : `${term('shell.settings.dependencies.resolved', '生效方式')}：${term('shell.settings.dependencies.download', '下载官方依赖')}`;
  box.appendChild(el('p', { className: 'hint', textContent: resolvedText }));
  const scanError = panel.dependencies.scan_error;
  if (scanError) {
    box.appendChild(el('p', {
      className: 'hint error',
      textContent: `${term('shell.settings.dependencies.error', '扫描失败')}：${scanError}`,
    }));
  }
  const effective = panel.dependencies.effective ? panel.dependencies.effective[kind] : '';
  if (effective) {
    box.appendChild(el('p', { className: 'hint', textContent: `${term('shell.settings.dependencies.effective', '生效时机')}：${effective}` }));
  }
  return box;
}

function renderDependencies(body) {
  body.appendChild(el('h2', { textContent: term('shell.settings.dependencies.title', '依赖与环境') }));
  if (!panel.dependencies) {
    if (panel.dependenciesError) {
      body.appendChild(el('p', {
        className: 'hint error',
        textContent: `${term('shell.settings.dependencies.error', '扫描失败')}：${panel.dependenciesError}`,
      }));
    } else {
      body.appendChild(el('p', {
        className: 'hint',
        textContent: term('shell.settings.dependencies.scanning', '扫描中…'),
      }));
    }
    if (!panel.dependenciesLoading && !panel.dependenciesError) {
      panel.dependenciesLoading = true;
      app.api('/api/settings/dependencies').then((resp) => {
        panel.dependencies = resp.data;
        panel.dependenciesLoading = false;
        render();
      }).catch((err) => {
        panel.dependenciesError = (err && err.message) || String(err);
        panel.dependenciesLoading = false;
        render();
      });
    }
    return;
  }
  const rescan = el('button', {
    type: 'button',
    className: 'secondary',
    textContent: term('shell.settings.dependencies.scan', '重新扫描'),
  });
  rescan.addEventListener('click', async () => {
    panel.dependencies = null;
    panel.dependenciesError = null;
    panel.dependenciesLoading = true;
    render();
    try {
      const resp = await app.api('/api/settings/dependencies/scan', app.postOptions({}));
      panel.dependencies = resp.data;
    } catch (err) {
      panel.dependenciesError = (err && err.message) || String(err);
    } finally {
      panel.dependenciesLoading = false;
      render();
    }
  });
  body.appendChild(rescan);
  body.appendChild(renderDependencyKind('python', panel.dependencies.python || []));
  body.appendChild(renderDependencyKind('r', panel.dependencies.r || []));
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

/* ---------------- 网络代理（b-1065） ---------------- */
let networkGuideBound = false;

async function openNetworkGuide() {
  const dialog = $('network-guide-dialog');
  const body = $('network-guide-body');
  if (!dialog || !body) return;
  if (!networkGuideBound) {
    networkGuideBound = true;
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) dialog.close();
    });
    const closeButton = $('network-guide-close');
    if (closeButton) closeButton.addEventListener('click', () => dialog.close());
  }
  if (!dialog.open) dialog.showModal();
  body.textContent = app.msg('shell.settings.network.guide_loading');
  try {
    const response = await fetch('/api/reference/network-guide?format=html');
    const type = response.headers.get('content-type') || '';
    if (!response.ok || !type.includes('text/html')) {
      throw new Error(`HTTP ${response.status}`);
    }
    body.innerHTML = await response.text();
  } catch (err) {
    body.textContent = app.msg('shell.settings.network.guide_failed', {
      message: err.message || err,
    });
  }
}

function renderNetwork(body) {
  const defaults = { mode: 'off', port: 7897, url: '', username: '', password: '' };
  const base = { ...defaults, ...(panel.defaults.network || {}) };
  if (!panel.draft.network) panel.draft.network = clone(base);
  const draft = panel.draft.network;
  Object.keys(defaults).forEach((key) => {
    if (draft[key] === undefined || draft[key] === null) draft[key] = base[key];
  });

  const modeSelect = el('select', { id: 'settings-network-mode' });
  [
    ['off', 'shell.settings.network.mode_off'],
    ['port', 'shell.settings.network.mode_port'],
    ['custom', 'shell.settings.network.mode_custom'],
  ].forEach(([value, code]) => {
    const option = el('option', { value, textContent: app.msg(code) });
    if (draft.mode === value) option.selected = true;
    modeSelect.appendChild(option);
  });
  modeSelect.addEventListener('change', () => {
    draft.mode = modeSelect.value;
    panel.dirty = true;
    render();
  });
  body.appendChild(
    field(
      'shell.settings.network.mode',
      'settings-network-mode',
      'shell.settings.network.mode',
      modeSelect,
    ),
  );

  if (draft.mode === 'port') {
    const portInput = el('input', {
      id: 'settings-network-port',
      type: 'number',
      min: '1',
      max: '65535',
      value: String(draft.port === undefined || draft.port === null ? '' : draft.port),
    });
    portInput.addEventListener('input', () => {
      draft.port = portInput.value;
      panel.dirty = true;
    });
    const box = field(
      'shell.settings.network.port',
      'settings-network-port',
      'shell.settings.network.port',
      portInput,
    );
    box.appendChild(
      el('p', { className: 'hint', textContent: app.msg('shell.settings.network.port_help') }),
    );
    body.appendChild(box);
  }

  if (draft.mode === 'custom') {
    const urlInput = el('input', {
      id: 'settings-network-url',
      type: 'text',
      value: draft.url || '',
      placeholder: app.msg('shell.settings.network.url_placeholder'),
    });
    urlInput.addEventListener('input', () => {
      draft.url = urlInput.value.trim();
      panel.dirty = true;
      if (/^socks/i.test(draft.url)) {
        status(app.msg('shell.settings.network.socks_blocked'), true);
      }
    });
    const urlBox = field(
      'shell.settings.network.url',
      'settings-network-url',
      'shell.settings.network.url',
      urlInput,
    );
    urlBox.appendChild(
      el('p', { className: 'hint', textContent: app.msg('shell.settings.network.custom_help') }),
    );
    body.appendChild(urlBox);

    const userInput = textInput('settings-network-username', draft.username, (value) => {
      draft.username = value;
      panel.dirty = true;
    });
    body.appendChild(
      field(
        'shell.settings.network.username',
        'settings-network-username',
        'shell.settings.network.username',
        userInput,
      ),
    );
    const passInput = el('input', {
      id: 'settings-network-password',
      type: 'password',
      value: draft.password || '',
    });
    passInput.addEventListener('input', () => {
      draft.password = passInput.value;
      panel.dirty = true;
    });
    body.appendChild(
      field(
        'shell.settings.network.password',
        'settings-network-password',
        'shell.settings.network.password',
        passInput,
      ),
    );
  }

  if (draft.mode === 'off') {
    body.appendChild(
      el('p', { className: 'hint', textContent: app.msg('shell.settings.network.off_help') }),
    );
  }

  const guideRow = el('div', { className: 'row' });
  const guideButton = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'settings-network-guide',
    textContent: app.msg('shell.settings.network.guide_open'),
  });
  guideButton.addEventListener('click', () => openNetworkGuide());
  guideRow.appendChild(guideButton);
  body.appendChild(guideRow);
}

/* ---------------- 设置 → 关于：开源参考与致谢（b-1157，1.4.0） ---------------- */
function renderOpenSourceRefs(body) {
  const box = el('div', {
    className: 'field about-open-source-refs',
    id: 'about-open-source-refs',
  });
  box.appendChild(el('label', { textContent: term('shell.settings.about.open_source_refs') }));
  const details = el('details', {
    className: 'about-references reference-collapse',
    id: 'about-open-source-refs-details',
  });
  details.appendChild(el('summary', {
    id: 'about-open-source-refs-summary',
    textContent: app.msg('analysis.references.summary', { count: OPEN_SOURCE_REFS.length }),
  }));
  const list = el('ul', {
    className: 'reference-list',
    id: 'about-open-source-refs-list',
  });
  OPEN_SOURCE_REFS.forEach((ref) => {
    const item = el('li', { className: 'reference-item' });
    item.setAttribute('data-reference-project', ref.name);
    item.appendChild(el('a', {
      href: ref.url,
      target: '_blank',
      rel: 'noopener noreferrer',
      textContent: ref.name,
    }));
    item.appendChild(document.createTextNode(' '));
    item.appendChild(el('span', { className: 'reference-license', textContent: ref.license }));
    item.appendChild(document.createTextNode(' '));
    item.appendChild(el('span', {
      className: 'reference-date',
      textContent: app.msg('analysis.references.date', { date: ref.date }),
    }));
    item.appendChild(document.createTextNode(' '));
    item.appendChild(el('span', { className: 'reference-url', textContent: ref.url }));
    item.appendChild(document.createTextNode(' '));
    item.appendChild(el('span', {
      className: 'reference-usage',
      textContent: app.msg(ref.usageCode),
    }));
    list.appendChild(item);
  });
  details.appendChild(list);
  box.appendChild(details);
  box.appendChild(el('p', {
    className: 'hint',
    textContent: helpText('shell.settings.about.open_source_refs'),
  }));
  body.appendChild(box);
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

  renderUpdate(body);
  renderAppIcon(body);
  renderOpenSourceRefs(body);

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


/* ---------------- 应用图标（b-1033）：预览 / 选择图片 / 1:1 裁剪 / 恢复默认 ---------------- */
const APP_ICON_STAGE_SIZE = 320;
const APP_ICON_MAX_FILE_BYTES = 20 * 1024 * 1024;
const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

function renderAppIcon(body) {
  const box = el('div', { className: 'field app-icon-field', id: 'about-app-icon-field' });
  box.appendChild(el('label', { textContent: term('shell.settings.about.app_icon') }));
  const row = el('div', { className: 'app-icon-row' });
  const preview = el('img', {
    id: 'app-icon-preview',
    className: 'app-icon-preview',
    src: '/app-icon.png',
    alt: '',
    width: 72,
    height: 72,
  });
  row.appendChild(preview);
  const actions = el('div', { className: 'row app-icon-actions' });
  const choose = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'app-icon-choose',
    textContent: term('shell.settings.about.app_icon_choose'),
  });
  const reset = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'app-icon-reset',
    textContent: term('shell.settings.about.app_icon_reset'),
  });
  const shortcut = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'app-icon-shortcut',
    textContent: term('shell.settings.about.app_icon_shortcut_create'),
  });
  shortcut.hidden = true;
  actions.appendChild(choose);
  actions.appendChild(reset);
  actions.appendChild(shortcut);
  row.appendChild(actions);
  box.appendChild(row);
  const hint = el('p', {
    className: 'hint',
    id: 'app-icon-hint',
    textContent: helpText('shell.settings.about.app_icon'),
  });
  box.appendChild(hint);
  const statusLine = el('p', {
    className: 'hint app-icon-status',
    id: 'app-icon-status',
    textContent: '',
  });
  box.appendChild(statusLine);
  const fileInput = el('input', {
    type: 'file',
    id: 'app-icon-file',
    accept: 'image/png',
    hidden: true,
  });
  box.appendChild(fileInput);
  body.appendChild(box);

  let state = { custom: false, hasIco: false, platform: '', shortcutExists: false };
  const setStatus = (text, isError) => {
    statusLine.textContent = text || '';
    statusLine.classList.toggle('error', Boolean(isError));
  };
  const refreshImages = () => {
    const src = `/app-icon.png?t=${Date.now()}`;
    document.querySelectorAll('.about-app-icon, .app-icon-preview').forEach((node) => {
      node.src = src;
    });
  };
  const syncShortcutButton = () => {
    // b-1035：没有实际存在的自定义图标（或非 Windows）时不显示快捷方式按钮。
    const show = state.platform === 'windows' && state.custom && state.hasIco;
    shortcut.hidden = !show;
    if (!show) {
      // 隐藏时不保留「更新快捷方式」文案，避免状态回退后仍显示旧文案。
      shortcut.textContent = term('shell.settings.about.app_icon_shortcut_create');
      return;
    }
    shortcut.textContent = term(
      state.shortcutExists
        ? 'shell.settings.about.app_icon_shortcut'
        : 'shell.settings.about.app_icon_shortcut_create',
    );
  };
  const loadState = async () => {
    try {
      const result = await app.api('/api/app/icon');
      const data = result.data || {};
      state = {
        custom: Boolean(data.custom),
        hasIco: Boolean(data.has_ico),
        platform: data.platform || '',
        shortcutExists: Boolean(data.shortcut_exists),
      };
      syncShortcutButton();
      if (state.platform === 'macos') {
        hint.textContent = app.msg('shell.settings.about.app_icon_rebuild_hint');
      }
    } catch (err) {
      /* 状态读取失败不影响预览与后续操作 */
    }
  };
  const saveIconData = async (payload) => {
    setStatus(app.msg('shell.settings.about.app_icon_crop_working'), false);
    const result = await app.api('/api/app/icon', app.postOptions(payload));
    const data = result.data || {};
    state.custom = Boolean(data.custom);
    state.hasIco = Boolean(data.has_ico);
    state.platform = data.platform || state.platform;
    state.shortcutExists = Boolean(data.shortcut_exists);
    syncShortcutButton();
    refreshImages();
    setStatus(app.msg('shell.settings.about.app_icon_saved'), false);
  };

  async function isPngFile(file) {
    if (file.size > APP_ICON_MAX_FILE_BYTES) return 'too_big';
    const head = new Uint8Array(await file.slice(0, 8).arrayBuffer());
    if (head.length !== PNG_SIGNATURE.length) return 'not_png';
    for (let index = 0; index < PNG_SIGNATURE.length; index += 1) {
      if (head[index] !== PNG_SIGNATURE[index]) return 'not_png';
    }
    const type = String(file.type || '').toLowerCase();
    if (type && type !== 'image/png') return 'not_png';
    return 'ok';
  }

  choose.addEventListener('click', () => {
    fileInput.value = '';
    fileInput.click();
  });

  fileInput.addEventListener('change', async () => {
    const file = fileInput.files && fileInput.files[0];
    fileInput.value = '';
    if (!file) return;
    let verdict = 'not_png';
    try {
      verdict = await isPngFile(file);
    } catch (err) {
      verdict = 'not_png';
    }
    if (verdict === 'too_big') {
      setStatus(app.msg('shell.settings.about.app_icon_too_big'), true);
      return;
    }
    if (verdict !== 'ok') {
      setStatus(app.msg('shell.settings.about.app_icon_not_png'), true);
      return;
    }
    openAppIconCropDialog(file, saveIconData);
  });

  reset.addEventListener('click', async () => {
    reset.disabled = true;
    try {
      const result = await app.api('/api/app/icon', app.postOptions({ reset: true }));
      const data = result.data || {};
      state.custom = false;
      state.hasIco = false;
      state.shortcutExists = Boolean(data.shortcut_exists);
      syncShortcutButton();
      refreshImages();
      setStatus(app.msg('shell.settings.about.app_icon_reset_done'), false);
    } catch (err) {
      const message = (err && err.message) || String(err);
      setStatus(app.msg('shell.settings.about.app_icon_failed', { message }), true);
    } finally {
      reset.disabled = false;
    }
  });

  shortcut.addEventListener('click', async () => {
    shortcut.disabled = true;
    try {
      const result = await app.api(
        '/api/app/icon/shortcut',
        app.postOptions({ create: true }),
      );
      const data = result.data || {};
      state.shortcutExists = true;
      syncShortcutButton();
      setStatus(
        app.msg(
          data.created
            ? 'shell.settings.about.app_icon_shortcut_created'
            : 'shell.settings.about.app_icon_shortcut_done',
        ),
        false,
      );
    } catch (err) {
      const message = (err && err.message) || String(err);
      setStatus(app.msg('shell.settings.about.app_icon_shortcut_failed', { message }), true);
    } finally {
      shortcut.disabled = false;
    }
  });

  loadState();
}

/* b-1532：把裁好的方形图按 Apple HIG 圆角形状烘焙进画布（四角透明，主图与 ICO 共用）。 */
function paintRoundedIcon(ctx, source, sx, sy, sw, sh, size) {
  const shape = iconCrop.iconShapeRect(size);
  ctx.clearRect(0, 0, size, size);
  ctx.save();
  iconCrop.roundedRectPath(ctx, shape.x, shape.y, shape.width, shape.height, shape.radius);
  ctx.clip();
  ctx.drawImage(source, sx, sy, sw, sh, shape.x, shape.y, shape.width, shape.height);
  ctx.restore();
}

function openAppIconCropDialog(file, onSave) {
  const url = URL.createObjectURL(file);
  const dialog = el('dialog', { id: 'app-icon-crop-dialog', className: 'dialog app-icon-crop-dialog' });
  const title = el('h2', { textContent: term('shell.settings.about.app_icon_crop_title') });
  dialog.appendChild(title);

  const bodyRow = el('div', { className: 'app-icon-crop-body' });
  const stage = el('div', { id: 'app-icon-crop-stage', className: 'app-icon-crop-stage', tabIndex: 0 });
  stage.setAttribute('role', 'application');
  stage.setAttribute('aria-label', term('shell.settings.about.app_icon_crop_title'));
  const image = el('img', { id: 'app-icon-crop-image', className: 'app-icon-crop-image', alt: '' });
  image.draggable = false;
  stage.appendChild(image);
  bodyRow.appendChild(stage);

  const side = el('div', { className: 'app-icon-crop-side' });
  side.appendChild(
    el('label', { htmlFor: 'app-icon-crop-preview', textContent: term('shell.settings.about.app_icon_preview') }),
  );
  const previewCanvas = el('canvas', {
    id: 'app-icon-crop-preview',
    className: 'app-icon-crop-preview',
    width: iconCrop.PREVIEW_SIZE,
    height: iconCrop.PREVIEW_SIZE,
  });
  side.appendChild(previewCanvas);
  side.appendChild(
    el('label', { htmlFor: 'app-icon-crop-zoom', textContent: term('shell.settings.about.app_icon_zoom') }),
  );
  const zoomRow = el('div', { className: 'app-icon-crop-zoom-row' });
  const zoomInput = el('input', {
    id: 'app-icon-crop-zoom',
    type: 'range',
    min: String(iconCrop.MIN_ZOOM),
    max: String(iconCrop.MAX_ZOOM),
    step: '0.01',
    value: '1',
  });
  zoomInput.setAttribute('aria-label', term('shell.settings.about.app_icon_zoom'));
  const zoomValue = el('span', {
    id: 'app-icon-crop-zoom-value',
    className: 'app-icon-crop-zoom-value',
    textContent: '100%',
  });
  zoomRow.appendChild(zoomInput);
  zoomRow.appendChild(zoomValue);
  side.appendChild(zoomRow);
  bodyRow.appendChild(side);
  dialog.appendChild(bodyRow);

  const statusBox = el('p', {
    id: 'app-icon-crop-status',
    className: 'hint app-icon-crop-status',
    textContent: app.msg('shell.settings.about.app_icon_crop_hint'),
  });
  dialog.appendChild(statusBox);

  const actions = el('div', { className: 'row app-icon-crop-actions' });
  const resetCrop = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'app-icon-crop-reset',
    textContent: term('shell.settings.about.app_icon_crop_reset'),
  });
  const cancel = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'app-icon-crop-cancel',
    textContent: term('shell.settings.about.app_icon_cancel'),
  });
  const confirm = el('button', {
    type: 'button',
    id: 'app-icon-crop-confirm',
    textContent: term('shell.settings.about.app_icon_confirm'),
  });
  actions.appendChild(resetCrop);
  actions.appendChild(cancel);
  actions.appendChild(confirm);
  dialog.appendChild(actions);

  let state = iconCrop.initialState();
  let stageSize = APP_ICON_STAGE_SIZE;
  let naturalWidth = 0;
  let naturalHeight = 0;
  let drag = null;
  let cleaned = false;

  const ctx = previewCanvas.getContext('2d');

  const drawPreview = () => {
    if (!naturalWidth || !naturalHeight) return;
    const rect = iconCrop.sourceRect(
      stageSize,
      naturalWidth,
      naturalHeight,
      state.zoom,
      state.tx,
      state.ty,
    );
    ctx.clearRect(0, 0, iconCrop.PREVIEW_SIZE, iconCrop.PREVIEW_SIZE);
    if (!rect.sw) return;
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'high';
    paintRoundedIcon(
      ctx,
      image,
      rect.sx,
      rect.sy,
      rect.sw,
      rect.sh,
      iconCrop.PREVIEW_SIZE,
    );
  };

  const render = () => {
    if (!naturalWidth || !naturalHeight) return;
    const disp = iconCrop.displaySize(stageSize, naturalWidth, naturalHeight, state.zoom);
    image.style.width = `${disp.width}px`;
    image.style.height = `${disp.height}px`;
    image.style.transform = `translate(-50%, -50%) translate(${state.tx}px, ${state.ty}px)`;
    stage.dataset.tx = state.tx.toFixed(2);
    stage.dataset.ty = state.ty.toFixed(2);
    stage.dataset.zoom = state.zoom.toFixed(3);
    zoomInput.value = String(state.zoom);
    zoomValue.textContent = `${Math.round(state.zoom * 100)}%`;
    drawPreview();
  };

  const resetView = () => {
    state = iconCrop.initialState();
    render();
  };

  function cleanup() {
    if (cleaned) return;
    cleaned = true;
    URL.revokeObjectURL(url);
    if (dialog.open) dialog.close();
    dialog.remove();
  }

  stage.addEventListener('pointerdown', (event) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    event.preventDefault();
    stage.setPointerCapture(event.pointerId);
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY };
    stage.classList.add('dragging');
  });
  stage.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    drag.x = event.clientX;
    drag.y = event.clientY;
    state = iconCrop.moveBy(state, dx, dy, stageSize, naturalWidth, naturalHeight);
    render();
  });
  const endDrag = (event) => {
    if (!drag || (event && event.pointerId !== drag.id)) return;
    drag = null;
    stage.classList.remove('dragging');
  };
  stage.addEventListener('pointerup', endDrag);
  stage.addEventListener('pointercancel', endDrag);

  stage.addEventListener(
    'wheel',
    (event) => {
      event.preventDefault();
      const delta = Number(event.deltaY) || 0;
      const factor = Math.exp(-delta * 0.0015);
      state = iconCrop.applyZoom(state, state.zoom * factor, stageSize, naturalWidth, naturalHeight);
      render();
    },
    { passive: false },
  );

  zoomInput.addEventListener('input', () => {
    state = iconCrop.applyZoom(
      state,
      Number(zoomInput.value),
      stageSize,
      naturalWidth,
      naturalHeight,
    );
    render();
  });

  stage.addEventListener('keydown', (event) => {
    const step = event.shiftKey ? 4 : 12;
    const key = event.key;
    if (key === 'ArrowLeft') state = iconCrop.moveBy(state, step, 0, stageSize, naturalWidth, naturalHeight);
    else if (key === 'ArrowRight') state = iconCrop.moveBy(state, -step, 0, stageSize, naturalWidth, naturalHeight);
    else if (key === 'ArrowUp') state = iconCrop.moveBy(state, 0, step, stageSize, naturalWidth, naturalHeight);
    else if (key === 'ArrowDown') state = iconCrop.moveBy(state, 0, -step, stageSize, naturalWidth, naturalHeight);
    else if (key === '+' || key === '=') state = iconCrop.applyZoom(state, state.zoom + 0.25, stageSize, naturalWidth, naturalHeight);
    else if (key === '-' || key === '_') state = iconCrop.applyZoom(state, state.zoom - 0.25, stageSize, naturalWidth, naturalHeight);
    else if (key === '0' || key === 'Home') resetView();
    else return;
    event.preventDefault();
    render();
  });

  resetCrop.addEventListener('click', resetView);
  cancel.addEventListener('click', cleanup);
  dialog.addEventListener('cancel', (event) => {
    event.preventDefault();
    cleanup();
  });

  image.addEventListener('load', () => {
    naturalWidth = image.naturalWidth || 0;
    naturalHeight = image.naturalHeight || 0;
    stageSize = stage.clientWidth || APP_ICON_STAGE_SIZE;
    if (!naturalWidth || !naturalHeight) {
      statusBox.textContent = app.msg('shell.settings.about.app_icon_not_png');
      return;
    }
    resetView();
    stage.focus();
  });
  image.addEventListener('error', () => {
    statusBox.textContent = app.msg('shell.settings.about.app_icon_not_png');
  });

  confirm.addEventListener('click', async () => {
    if (cleaned || confirm.disabled || !naturalWidth || !naturalHeight) return;
    confirm.disabled = true;
    statusBox.classList.remove('error');
    statusBox.textContent = app.msg('shell.settings.about.app_icon_crop_working');
    try {
      const rect = iconCrop.sourceRect(
        stageSize,
        naturalWidth,
        naturalHeight,
        state.zoom,
        state.tx,
        state.ty,
      );
      const main = document.createElement('canvas');
      main.width = iconCrop.OUTPUT_SIZE;
      main.height = iconCrop.OUTPUT_SIZE;
      const mainCtx = main.getContext('2d');
      mainCtx.imageSmoothingEnabled = true;
      mainCtx.imageSmoothingQuality = 'high';
      paintRoundedIcon(
        mainCtx,
        image,
        rect.sx,
        rect.sy,
        rect.sw,
        rect.sh,
        iconCrop.OUTPUT_SIZE,
      );
      const pngBase64 = main.toDataURL('image/png').split(',')[1];
      const icoPngs = iconCrop.ICO_SIZES.map((size) => {
        const frame = document.createElement('canvas');
        frame.width = size;
        frame.height = size;
        const frameCtx = frame.getContext('2d');
        frameCtx.imageSmoothingEnabled = true;
        frameCtx.imageSmoothingQuality = 'high';
        frameCtx.drawImage(
          main,
          0,
          0,
          iconCrop.OUTPUT_SIZE,
          iconCrop.OUTPUT_SIZE,
          0,
          0,
          size,
          size,
        );
        return { size, data_base64: frame.toDataURL('image/png').split(',')[1] };
      });
      await onSave({ png_base64: pngBase64, ico_pngs: icoPngs });
      cleanup();
    } catch (err) {
      const message = (err && err.message) || String(err);
      statusBox.classList.add('error');
      statusBox.textContent = app.msg('shell.settings.about.app_icon_failed', { message });
      confirm.disabled = false;
    }
  });

  document.body.appendChild(dialog);
  dialog.showModal();
  image.src = url;
}

/* ---------------- 程序更新（b-663 / b-670 / b-1023） ----------------
 * 与 CLI `toxlib update` 共用 adapters.updater。设置 → 关于 是一张 CC Switch
 * 风格浅色蓝卡：应用图标 + 名称 + 版本 chip、主更新按钮、状态行、自动下载开关、
 * 链接行、内联更新说明、Star 横幅（b-1023）。更新仍走 job + 轮询，准备阶段只写
 * 暂存目录，装完自动重启，切换发生在进程退出后。 */
const UPDATE_POLL_INTERVAL = 1000;
const UPDATE_POLL_TIMEOUT = 30 * 60 * 1000;
const UPDATE_RESTART_GRACE = 3000;
const UPDATE_REPO_URL = 'https://github.com/likkj/toxlib';
const UPDATE_RELEASES_URL = `${UPDATE_REPO_URL}/releases`;
const UPDATE_CHECK_THROTTLE_MS = 24 * 60 * 60 * 1000;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function pad2(value) {
  return String(value).padStart(2, '0');
}

function formatLocalDateTime(value) {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

/** 相对时间：<1 分钟「刚刚」、<1 小时「N 分钟前」、<24 小时「N 小时前」、更早本地日期。 */
function relativeTime(value) {
  const date = new Date(value);
  const time = date.getTime();
  if (Number.isNaN(time)) return '';
  const diff = Date.now() - time;
  if (diff < 60 * 1000) return '刚刚';
  const minutes = Math.floor(diff / 60000);
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(diff / 3600000);
  if (hours < 24) return `${hours} 小时前`;
  return formatLocalDateTime(date);
}

/** 上次检查仍在 24h 节流窗内（未来超 1h 视为时钟回拨，不按节流处理）。 */
function checkThrottled(lastStamp) {
  const time = Date.parse(lastStamp);
  if (!Number.isFinite(time)) return false;
  const elapsed = Date.now() - time;
  return elapsed < UPDATE_CHECK_THROTTLE_MS && elapsed >= -60 * 60 * 1000;
}

/** 版本排序键：核心数字元组 + 阶段 + 测试序号（与 adapters/updater.py version_sort_key 同口径）。
 *  - 核心数字优先；同核心下正式版（stage=2）> 任意 -test（stage=1）；
 *  - -test 之间按序号：无序号 [] < -test.1 < -test.2；
 *  - 兼容 v/V 前缀、1.1.10 > 1.1.2、1.1 == 1.1.0（尾部 0 归一）。
 */
const TEST_SUFFIX_RE = /-test(?:\.(\d+))?$/i;

export function parseVersion(value) {
  if (!value) return { core: [], stage: 0, serial: [] };
  let core = String(value).trim().replace(/^[vV]+/, '');
  let stage = 2;
  let serial = [];
  const match = core.match(TEST_SUFFIX_RE);
  if (match) {
    stage = 1;
    core = core.slice(0, match.index);
    if (match[1]) serial = [Number(match[1])];
  }
  const parts = core.match(/\d+/g) || [];
  const nums = parts.map((part) => Number(part));
  while (nums.length && nums[nums.length - 1] === 0) nums.pop();
  return { core: nums, stage, serial };
}

function compareVersionKeys(a, b) {
  const coreLength = Math.max(a.core.length, b.core.length);
  for (let i = 0; i < coreLength; i += 1) {
    const left = a.core[i] || 0;
    const right = b.core[i] || 0;
    if (left !== right) return left > right ? 1 : -1;
  }
  if (a.stage !== b.stage) return a.stage > b.stage ? 1 : -1;
  const serialA = a.serial.length ? a.serial[0] : -1;
  const serialB = b.serial.length ? b.serial[0] : -1;
  if (serialA !== serialB) return serialA > serialB ? 1 : -1;
  return 0;
}

export function isNewerVersion(latest, current) {
  if (!latest) return false;
  if (!current) return true;
  return compareVersionKeys(parseVersion(latest), parseVersion(current)) > 0;
}

/** 设置页签角标：只由「已检查过且有新版」决定（样式沿用 .badge）。 */
export function refreshUpdateBadge(visible) {
  const badge = $('settings-update-badge');
  if (!badge) return;
  const show = Boolean(visible);
  badge.hidden = !show;
  badge.textContent = show ? term('shell.settings.about.update_badge') : '';
}

/** 角标判定：与后端同口径，实际 current_version 优先，latest 必须按数字元组更新。 */
export function shouldShowUpdateBadge(data) {
  const state = data || {};
  const last = state.last_result || {};
  const latest = last.latest_version || '';
  const current = state.current_version || last.current_version || '';
  return Boolean(last.update_available && latest && isNewerVersion(latest, current));
}

/** 启动时拉一次角标状态；启动检查延迟 5s，之后有界补拉两次（不漏、也不无限轮询）。 */
export async function loadUpdateBadge() {
  const fetchBadge = async () => {
    try {
      const body = await app.api('/api/update/state');
      /* b-1045：不直接采信后端 badge，前端再按实际 current_version 比较一次。 */
      const badge = shouldShowUpdateBadge(body.data || {});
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
  const info = panel.version || { version: '—', display: '—' };
  const card = el('div', { className: 'about-card', id: 'about-update-card' });

  /* ---- 头部：图标 + 名称 + 版本 chip + 操作按钮 ---- */
  const head = el('div', { className: 'about-head' });
  head.appendChild(
    el('img', { className: 'about-app-icon', src: '/app-icon.png', alt: '', width: 40, height: 40 }),
  );
  const titleBox = el('div', { className: 'about-head-title' });
  const nameRow = el('div', { className: 'about-name-row' });
  nameRow.appendChild(el('span', { className: 'about-name', textContent: 'toxlib' }));
  const chip = el('span', { className: 'about-version', id: 'about-version-chip', textContent: '—' });
  nameRow.appendChild(chip);
  titleBox.appendChild(nameRow);
  const sub = el('p', { className: 'about-sub', textContent: '' });
  const display = String(info.display || '');
  if (display && display !== info.version && display.includes('·')) {
    sub.textContent = `版本 · ${display.split('·').slice(1).join('·').trim()}`;
  } else {
    sub.textContent = `版本 ${String(info.version || '').replace(/^toxlib\s+/i, '') || '—'}`;
  }
  titleBox.appendChild(sub);
  head.appendChild(titleBox);

  const headActions = el('div', { className: 'about-head-actions' });
  const check = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'about-update-check',
    textContent: term('shell.settings.about.check_update'),
  });
  const run = el('button', {
    type: 'button',
    id: 'about-update-run',
    textContent: app.msg('shell.settings.about.update_run_action', { version: '' }),
  });
  run.hidden = true;
  headActions.appendChild(check);
  headActions.appendChild(run);
  head.appendChild(headActions);
  card.appendChild(head);

  /* ---- 状态区 ---- */
  const statusSection = el('div', { className: 'about-section about-status' });
  const primary = el('p', { className: 'about-status-primary', id: 'about-status-primary', textContent: '' });
  const secondary = el('p', { className: 'about-status-secondary', id: 'about-status-secondary', textContent: '' });
  statusSection.appendChild(primary);
  statusSection.appendChild(secondary);
  card.appendChild(statusSection);

  /* ---- 自动下载开关 ---- */
  const switchSection = el('div', { className: 'about-section about-switch-row' });
  const switchText = el('div', { className: 'about-switch-text' });
  switchText.appendChild(
    el('label', {
      className: 'about-switch-title',
      htmlFor: 'about-update-prefetch',
      textContent: app.msg('shell.settings.about.auto_download'),
    }),
  );
  switchText.appendChild(
    el('p', {
      className: 'about-switch-help',
      textContent: app.msg('shell.settings.about.auto_download_help'),
    }),
  );
  switchSection.appendChild(switchText);
  const prefetchChecked = (panel.settings.update || {}).prefetch !== false;
  const switchLabel = el('label', { className: 'switch', htmlFor: 'about-update-prefetch' });
  const prefetchInput = el('input', {
    type: 'checkbox',
    id: 'about-update-prefetch',
    checked: prefetchChecked,
  });
  switchLabel.appendChild(prefetchInput);
  switchLabel.appendChild(el('span', { className: 'switch-track' }));
  switchSection.appendChild(switchLabel);
  card.appendChild(switchSection);

  /* ---- 链接行 + 内联更新说明 ---- */
  const linksSection = el('div', { className: 'about-section about-links' });
  const openExternal = async (url) => {
    try {
      await app.api('/api/open-url', app.postOptions({ url }));
    } catch (err) {
      app.handleError(err);
    }
  };
  const linkRow = el('div', { className: 'row' });
  const repoButton = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'about-link-repo',
    textContent: app.msg('shell.settings.about.link_repo'),
  });
  const releasesButton = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'about-link-releases',
    textContent: app.msg('shell.settings.about.link_releases'),
  });
  const tutorialButton = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'about-link-tutorial',
    textContent: app.msg('shell.settings.about.link_tutorial'),
  });
  repoButton.addEventListener('click', () => openExternal(UPDATE_REPO_URL));
  releasesButton.addEventListener('click', () => openExternal(UPDATE_RELEASES_URL));
  tutorialButton.addEventListener('click', () => openTourCatalog());
  linkRow.appendChild(repoButton);
  linkRow.appendChild(releasesButton);
  linkRow.appendChild(tutorialButton);
  linksSection.appendChild(linkRow);

  const notes = el('details', { className: 'about-notes', id: 'about-update-notes' });
  notes.appendChild(el('summary', { textContent: app.msg('shell.settings.about.notes_summary') }));
  const notesBody = el('div', { className: 'about-notes-body', id: 'about-notes-body' });
  notes.appendChild(notesBody);
  linksSection.appendChild(notes);
  card.appendChild(linksSection);

  /* ---- 指定本地版本包路径（b-1065）：目录含 versions.json+资产，或单个 .tar.gz/.zip ---- */
  const localSection = el('div', { className: 'about-section about-local-package' });
  const localLabel = el('label', {
    htmlFor: 'about-local-path',
    textContent: app.msg('shell.settings.about.local_title'),
  });
  localSection.appendChild(localLabel);
  const localRow = el('div', { className: 'row' });
  const localInput = el('input', {
    id: 'about-local-path',
    type: 'text',
    placeholder: app.msg('shell.settings.about.local_placeholder'),
    value: '',
  });
  const localBrowseDir = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'about-local-browse-dir',
    textContent: app.msg('shell.settings.about.local_browse_dir'),
  });
  const localBrowseFile = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'about-local-browse-file',
    textContent: app.msg('shell.settings.about.local_browse_file'),
  });
  const localRun = el('button', {
    type: 'button',
    id: 'about-local-run',
    textContent: app.msg('shell.settings.about.local_run'),
  });
  localRow.appendChild(localInput);
  localRow.appendChild(localBrowseDir);
  localRow.appendChild(localBrowseFile);
  localRow.appendChild(localRun);
  localSection.appendChild(localRow);
  localSection.appendChild(
    el('p', { className: 'hint', id: 'about-local-hint', textContent: app.msg('shell.settings.about.local_help') }),
  );
  card.appendChild(localSection);

  /* b-694：重建 .app（Mac 专有）。更新器只换源码头，不碰薄壳；图标 / plist
     模板改动后需要在本机重编薄壳并原子换入。b-921：Windows 下不渲染。 */
  const isWindows = /Windows/i.test(
    (typeof navigator !== 'undefined' && navigator.userAgent) || '',
  );
  const rebuild = el('button', {
    type: 'button',
    className: 'secondary',
    textContent: term('shell.settings.about.rebuild_app'),
  });
  if (!isWindows) {
    const rebuildSection = el('div', { className: 'about-section about-rebuild' });
    const rebuildRow = el('div', { className: 'row' });
    rebuildRow.appendChild(rebuild);
    rebuildSection.appendChild(rebuildRow);
    rebuildSection.appendChild(
      el('p', { className: 'hint', textContent: helpText('shell.settings.about.rebuild_app') }),
    );
    card.appendChild(rebuildSection);
  }

  /* ---- Star 横幅（可关闭，持久化在 /api/ui-state 的 about_star_dismissed） ---- */
  const starBanner = el('div', { className: 'notice about-star-banner', id: 'about-star-banner' });
  starBanner.hidden = true;
  starBanner.appendChild(
    el('span', {
      className: 'about-star-text',
      textContent: `★ ${app.msg('shell.settings.about.star_prompt')}`,
    }),
  );
  const starAction = el('button', {
    type: 'button',
    className: 'secondary',
    id: 'about-star-action',
    textContent: app.msg('shell.settings.about.star_action'),
  });
  const starDismiss = el('button', {
    type: 'button',
    className: 'about-star-dismiss',
    id: 'about-star-dismiss',
  });
  starDismiss.classList.add('tox-icon');
  starDismiss.innerHTML = iconSvg('x', { size: 16 });
  starDismiss.setAttribute('aria-label', app.msg('shell.settings.about.star_dismiss'));
  starDismiss.title = app.msg('shell.settings.about.star_dismiss');
  starAction.addEventListener('click', () => openExternal(UPDATE_REPO_URL));
  starDismiss.addEventListener('click', async () => {
    try {
      await app.api('/api/ui-state', app.postOptions({ about_star_dismissed: true }));
      starBanner.hidden = true;
    } catch (err) {
      app.handleError(err);
    }
  });
  starBanner.appendChild(starAction);
  starBanner.appendChild(starDismiss);
  card.appendChild(starBanner);

  body.appendChild(card);

  rebuild.addEventListener('click', async () => {
    rebuild.disabled = true;
    status(term('shell.settings.about.rebuild_app_progress'));
    try {
      const result = await app.api('/api/app/rebuild', app.postOptions({}));
      const data = result.data || {};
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

  /* ---- 状态机（设计稿 §5 的 10 态矩阵） ---- */
  let updateState = null;
  let checking = false;
  let restarting = false;
  let activeJob = null; // { state, stage }
  let lastError = null; // { code, message, hint }
  let currentVersion = String(info.version || '').replace(/^toxlib\s+/i, '') || '—';
  if (currentVersion !== '—') chip.textContent = currentVersion;

  const errorHint = (code) => {
    if (!code) return '';
    const key = `shell.settings.about.err_hint.${code}`;
    const messages = (app.state && app.state.messages) || {};
    return messages[key] || code;
  };

  const paint = () => {
    const state = updateState || {};
    if (state.current_version) {
      currentVersion = String(state.current_version);
      chip.textContent = currentVersion;
    }
    const last = state.last_result || {};
    const latest = last.latest_version || '';
    const latestTag = latest ? `v${latest}` : '';
    const latestNewer = Boolean(latest && isNewerVersion(latest, currentVersion));
    const pre = state.predownload || null;
    const staged = state.staged || null;
    const lastStamp = state.last_check_at || last.checked_at || '';
    const throttled = Boolean(lastStamp) && checkThrottled(lastStamp);
    const checkedLine = app.msg('shell.settings.about.update_last_checked', {
      time: relativeTime(lastStamp),
    });
    let primaryText = '';
    let secondaryText = '';
    let showRun = false;
    let runLabel = '';
    let runDisabled = false;
    let checkDisabled = false;
    let prefetchDisabled = false;

    if (restarting) {
      primaryText = app.msg('shell.settings.about.update_restarting');
      showRun = true;
      runDisabled = true;
      checkDisabled = true;
      prefetchDisabled = true;
      if (!run.textContent) run.textContent = app.msg('shell.settings.about.update_restart_action');
    } else if (activeJob && activeJob.state === 'running') {
      primaryText = activeJob.stage
        ? app.msg('shell.settings.about.update_stage', { stage: activeJob.stage })
        : term('shell.settings.about.update_stage');
      secondaryText = app.msg('shell.settings.about.update_running_hint');
      showRun = true;
      runDisabled = true;
      checkDisabled = true;
      prefetchDisabled = true;
    } else if (checking) {
      primaryText = app.msg('shell.settings.about.update_checking');
      checkDisabled = true;
    } else if (
      state.last_apply_error
      && staged
      && (!state.last_apply_error.version
        || String(state.last_apply_error.version) === String(staged.version))
    ) {
      /* b-1081：上次切换/重启失败已回滚——保留 staged，但先明确显示失败原因与日志路径。 */
      const applyErr = state.last_apply_error;
      const errorText = applyErr.message || applyErr.error_type
        || app.msg('shell.settings.about.update_error_unknown');
      primaryText = app.msg('shell.settings.about.update_failed', { message: errorText });
      const logPath = state.update_log || applyErr.log_path || '';
      secondaryText = logPath ? `${errorText}；日志：${logPath}` : errorText;
      runLabel = app.msg('shell.settings.about.update_restart_action');
      showRun = true;
    } else if (staged && (staged.source_kind === 'local' || isNewerVersion(staged.version || last.latest_version || '', currentVersion))) {
      /* b-1025：staged 独立于 last_result——缺 last_result / update_available=false /
        有 error 时也要显示「更新已就绪」并给「重启并更新」按钮。
         b-1042：但 staged.version 必须高于当前版本；过期的旧暂存忽略。
         b-1065：显式本地版本包（source_kind=local）允许降级/同版本，放行展示。 */
      const stagedVersion = String(staged.version || last.latest_version || '');
      const stagedTag = stagedVersion ? `v${stagedVersion}` : '';
      if (staged.source_kind === 'local' && stagedTag) {
        primaryText = app.msg('shell.settings.about.local_staged', { version: stagedTag });
      } else {
        primaryText = stagedTag
          ? app.msg('shell.settings.about.update_available', { version: stagedTag })
          : app.msg('shell.settings.about.update_staged_ready');
      }
      secondaryText = app.msg('shell.settings.about.update_staged_ready');
      runLabel = app.msg('shell.settings.about.update_restart_action');
      showRun = true;
    } else if (lastError) {
      primaryText = app.msg('shell.settings.about.update_failed', {
        message: lastError.message || lastError.code || app.msg('shell.settings.about.update_error_unknown'),
      });
      secondaryText = lastError.hint || errorHint(lastError.code);
      /* 失败后主按钮恢复可用，可重试「更新到 vX」（无版本信息时退回「立即更新」）。 */
      runLabel = latestNewer
        ? app.msg('shell.settings.about.update_run_action', { version: latestTag })
        : term('shell.settings.about.update_now');
      showRun = true;
    } else if (last.error) {
      primaryText = app.msg('shell.settings.about.update_failed', {
        message: last.message || last.error,
      });
      secondaryText = errorHint(last.error);
      runLabel = latestNewer
        ? app.msg('shell.settings.about.update_run_action', { version: latestTag })
        : term('shell.settings.about.update_now');
      showRun = true;
    } else if (last.update_available && latest && latestNewer) {
      primaryText = app.msg('shell.settings.about.update_available', { version: latestTag });
      let baseSecondary = '';
      if (pre && pre.state === 'downloaded' && String(pre.version) === String(latest)) {
        baseSecondary = app.msg('shell.settings.about.update_downloaded', {
          time: formatLocalDateTime(pre.at),
        });
      } else if (pre && pre.state === 'failed' && (!pre.version || String(pre.version) === String(latest))) {
        baseSecondary = app.msg('shell.settings.about.update_prefetch_failed', {
          message: pre.message || pre.error || app.msg('shell.settings.about.update_error_unknown'),
        });
      } else {
        baseSecondary = app.msg('shell.settings.about.update_not_downloaded');
      }
      runLabel = app.msg('shell.settings.about.update_run_action', { version: latestTag });
      secondaryText = throttled
        ? `${baseSecondary}；${checkedLine}；${app.msg('shell.settings.about.update_throttle_hint')}`
        : baseSecondary;
      showRun = true;
    } else if (lastStamp) {
      primaryText = app.msg('shell.settings.about.update_up_to_date');
      secondaryText = throttled
        ? `${checkedLine}；${app.msg('shell.settings.about.update_throttle_hint')}`
        : checkedLine;
    } else {
      primaryText = app.msg('shell.settings.about.update_never_checked');
      secondaryText = app.msg('shell.settings.about.update_never_checked_hint');
    }

    primary.textContent = primaryText;
    secondary.textContent = secondaryText;
    secondary.hidden = !secondaryText;
    run.hidden = !showRun;
    run.disabled = runDisabled;
    if (runLabel) run.textContent = runLabel;
    check.disabled = checkDisabled;
    prefetchInput.disabled = prefetchDisabled;
    rebuild.disabled = restarting || Boolean(activeJob && activeJob.state === 'running');

    const notesText = last.release_notes || state.release_notes || '';
    notesBody.textContent = notesText || term('shell.settings.about.update_notes_empty');
    refreshUpdateBadge(shouldShowUpdateBadge({ current_version: currentVersion, last_result: last }));
  };

  const refreshState = async () => {
    try {
      const body = await app.api('/api/update/state');
      updateState = body.data || {};
      if (typeof updateState.prefetch === 'boolean') prefetchInput.checked = updateState.prefetch;
      paint();
      return updateState;
    } catch (err) {
      return null;
    }
  };

  prefetchInput.addEventListener('change', async () => {
    const checked = prefetchInput.checked;
    try {
      await app.api('/api/settings', app.postOptions({ update: { prefetch: checked } }));
      panel.settings.update = { ...(panel.settings.update || {}), prefetch: checked };
      await refreshState();
    } catch (err) {
      prefetchInput.checked = !checked;
      app.handleError(err);
    }
  });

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
      activeJob = { state: data.state || 'running', stage: data.stage || '' };
      paint();
      if (data.state === 'done' || data.state === 'failed') return data;
    }
    throw new Error(app.msg('shell.settings.about.update_error_unknown'));
  };

  const waitForRestart = async () => {
    restarting = true;
    paint();
    await sleep(UPDATE_RESTART_GRACE);
    try {
      await pluginManager.waitForServer(app.api, { attempts: 120, interval: 1000 });
    } catch (err) {
      /* 窗口会被新进程替换；浏览器模式由刷新兜底 */
    }
    window.location.reload();
  };

  check.addEventListener('click', async () => {
    if (checking) return;
    checking = true;
    lastError = null;
    paint();
    try {
      await app.api('/api/update/check');
    } catch (err) {
      const error = err.body && err.body.error ? err.body.error : null;
      lastError = {
        code: (error && error.code) || '',
        message: (error && error.message) || err.message || '',
        hint: (error && error.hint) || '',
      };
    } finally {
      checking = false;
    }
    const refreshed = await refreshState();
    if (!refreshed) paint();
  });

  const startJob = async (payload) => {
    if (activeJob) return;
    lastError = null;
    activeJob = { state: 'running', stage: '' };
    paint();
    try {
      const started = await app.api('/api/update/run', app.postOptions(payload || {}));
      const jobId = (started.data || {}).job_id;
      if (!jobId) throw new Error(app.msg('shell.settings.about.update_error_unknown'));
      const done = await pollJob(jobId);
      if (done && done.state === 'failed') {
        const result = done.result || {};
        activeJob = null;
        lastError = { code: result.code || '', message: result.message || '', hint: result.hint || '' };
        await refreshState();
        return;
      }
      if (done && (done.restarting || (done.result && done.result.pending_apply))) {
        activeJob = null;
        await waitForRestart();
        return;
      }
      activeJob = null;
      await refreshState();
    } catch (err) {
      const error = err.body && err.body.error ? err.body.error : null;
      activeJob = null;
      lastError = {
        code: (error && error.code) || '',
        message: (error && error.message) || err.message || '',
        hint: (error && error.hint) || '',
      };
      await refreshState();
    }
  };

  run.addEventListener('click', () => startJob({}));

  localBrowseDir.addEventListener('click', async () => {
    try {
      const picked = await app.api(
        '/api/dialog/folder',
        app.postOptions({ initial: localInput.value.trim() }),
      );
      if (picked.data && picked.data.path) localInput.value = picked.data.path;
    } catch (err) {
      app.handleError(err);
    }
  });

  localBrowseFile.addEventListener('click', async () => {
    try {
      const picked = await app.api(
        '/api/dialog/files',
        app.postOptions({
          initial: localInput.value.trim(),
          filetypes: [
            { label: app.msg('shell.settings.about.local_filetype'), pattern: '*.tar.gz *.zip *.tgz' },
            { label: app.msg('shell.settings.about.local_all_files'), pattern: '*.*' },
          ],
        }),
      );
      const paths = (picked.data && picked.data.paths) || [];
      if (paths.length) localInput.value = paths[0];
    } catch (err) {
      app.handleError(err);
    }
  });

  localRun.addEventListener('click', async () => {
    const localPath = localInput.value.trim();
    if (!localPath) {
      status(app.msg('shell.settings.about.local_empty'), true);
      return;
    }
    await startJob({ local_path: localPath });
  });

  /* b-1023 P2：启动检查结果已带 predownload；打开关于页即按状态机显示。 */
  paint();
  refreshState();

  app.api('/api/ui-state').then((body) => {
    const uiState = body.data || {};
    starBanner.hidden = uiState.about_star_dismissed === true;
  }).catch(() => {
    starBanner.hidden = false;
  });
}

/* ---------------- 插件装卸（b-538） ----------------
 * 装卸 = 改磁盘 / 清单，重启后生效；列表只在打开这一页时拉一次（/api/plugins
 * 做全量指纹，不能轮询）。重启后只探 /api/health。 */
let pluginPanel = null;

function renderPlugins(body, preloadedRecords = null) {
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
  if (Array.isArray(preloadedRecords)) {
    drawPlugins(wrap, preloadedRecords);
  } else {
    refreshPlugins();
  }
}

/* ---------------- 插件设置（b-1236 / b-1289） ----------------
 * 设置页左栏的分组导航（核心插件 / 第三方插件 + 筛选框）与右栏自渲染面板：
 * 左侧条目只显示插件名（来自 /api/plugins 的 name，缺失回落 plugin_id；标题放
 * title / aria-label）；右侧由选中面板自渲染。分类来自注册表来源 + 最近一次
 * /api/plugins 快照的 source（builtin=核心，user/未知/agent-panel 占位=第三方）。
 * 禁用 / manifest 错误 / 卸载后的插件面板不出现在左栏、不可进入；当前 plugin:*
 * 面板失效时清理并回退到其余可见面板中 order 最前者，否则回退「插件」管理页签。
 * 不新增静态 DOM id（只用 class / data 属性，DOM 基线零漂移）；不改 8 个顶部页签。 */
const PLUGIN_SETTINGS_TAB_PREFIX = 'plugin:';
const PLUGIN_SETTINGS_GROUPS = ['core', 'third-party'];
let pluginSettingsPaneBox = null;
let pluginSettingsCleanups = [];
let pluginSettingsActiveKey = null;
let pluginSettingsFilter = '';

function isPluginSettingsTab(tab) {
  return typeof tab === 'string' && tab.startsWith(PLUGIN_SETTINGS_TAB_PREFIX);
}

function pluginSettingsPanelId(tab) {
  return isPluginSettingsTab(tab) ? tab.slice(PLUGIN_SETTINGS_TAB_PREFIX.length) : '';
}

function pluginSettingsTabId(panelId) {
  return `${PLUGIN_SETTINGS_TAB_PREFIX}${panelId}`;
}

function pluginSettingsLabel(desc) {
  if (desc.titleCode) {
    const entry = app.state.labels[desc.titleCode];
    if (entry && entry.zh) return entry.zh;
  }
  return String(desc.title || desc.id);
}

function pluginSettingsPluginId(desc) {
  const source = settingsPanelSource(desc.id) || '';
  return source === 'builtin' || source === 'host' ? '' : source;
}

function pluginSettingsGroup(desc) {
  const pluginId = pluginSettingsPluginId(desc);
  if (!pluginId) return 'core';
  /* 用户拍板（b-1287）：agent-panel 归「第三方插件」占位。 */
  if (pluginId === 'agent-panel') return 'third-party';
  return pluginManager.pluginSourceOf(pluginId) === 'builtin' ? 'core' : 'third-party';
}

function pluginSettingsEntry(desc) {
  const pluginId = pluginSettingsPluginId(desc);
  const pluginName = pluginId ? pluginManager.pluginNameOf(pluginId) : '';
  return {
    desc,
    pluginId,
    group: pluginSettingsGroup(desc),
    name: pluginName || pluginId || pluginSettingsLabel(desc),
    title: pluginSettingsLabel(desc),
  };
}

function pluginSettingsEntryVisible(entry) {
  if (!entry.pluginId) return true;
  return pluginManager.pluginEnabledOf(entry.pluginId);
}

function visiblePluginSettingsEntries() {
  return registeredSettingsPanels()
    .map(pluginSettingsEntry)
    .filter(pluginSettingsEntryVisible);
}

function firstVisiblePluginSettingsPanel() {
  const entries = visiblePluginSettingsEntries();
  return entries.length ? entries[0].desc : null;
}

function warnPluginSettingsError(target, phase, error) {
  const message = error && error.message ? error.message : String(error);
  if (typeof console !== 'undefined' && console.warn) {
    console.warn(`[settings] ${target} ${phase} 失败：${message}`);
  }
}

function releasePluginSettings() {
  const cleanups = pluginSettingsCleanups;
  pluginSettingsCleanups = [];
  const key = pluginSettingsActiveKey;
  pluginSettingsActiveKey = null;
  for (let index = cleanups.length - 1; index >= 0; index -= 1) {
    try {
      cleanups[index]();
    } catch (error) {
      warnPluginSettingsError(key || '?', 'cleanup', error);
    }
  }
}

function clearPluginSettingsView() {
  releasePluginSettings();
  pluginSettingsPaneBox = null;
}

function syncSettingsActionsRow() {
  const actions = typeof document.querySelector === 'function'
    ? document.querySelector('.settings-actions')
    : null;
  if (!actions) return;
  actions.hidden = isPluginSettingsTab(panel.tab);
}

function selectedPluginSettingsPanel() {
  const entries = visiblePluginSettingsEntries();
  if (!entries.length) {
    panel.pluginSettingsSelected = null;
    return null;
  }
  const tabId = isPluginSettingsTab(panel.tab) ? pluginSettingsPanelId(panel.tab) : '';
  const desired = tabId || panel.pluginSettingsSelected || '';
  const match = entries.find((entry) => entry.desc.id === desired);
  if (match) {
    panel.pluginSettingsSelected = match.desc.id;
    return match.desc;
  }
  panel.pluginSettingsSelected = entries[0].desc.id;
  return entries[0].desc;
}

function renderPluginSettingsNavEntries(container) {
  Array.from(container.children || []).forEach((node) => {
    if (node && node.classList && node.classList.contains('settings-plugin-filter')) return;
    container.removeChild(node);
  });
  const entries = visiblePluginSettingsEntries();
  const needle = pluginSettingsFilter.trim().toLowerCase();
  const filteredEntries = needle
    ? entries.filter((entry) => `${entry.name} ${entry.title}`.toLowerCase().includes(needle))
    : entries;
  let count = 0;
  PLUGIN_SETTINGS_GROUPS.forEach((groupKey) => {
    const groupEntries = filteredEntries.filter((entry) => entry.group === groupKey);
    if (!groupEntries.length) return;
    const group = el('div', { className: 'settings-plugin-nav-group' });
    group.dataset.pluginGroup = groupKey;
    const title = el('div', {
      className: 'settings-plugin-nav-title',
      textContent: app.msg(groupKey === 'core' ? 'settings.plugins.group.core' : 'settings.plugins.group.third_party'),
    });
    title.setAttribute('role', 'presentation');
    group.appendChild(title);
    groupEntries.forEach((entry) => {
      const active = panel.tab === pluginSettingsTabId(entry.desc.id);
      const button = el('button', {
        type: 'button',
        className: `settings-plugin-tab${active ? ' active' : ''}`,
        textContent: entry.name,
        title: entry.title,
      });
      button.setAttribute('role', 'tab');
      button.setAttribute('aria-selected', active ? 'true' : 'false');
      button.setAttribute('aria-label', entry.title);
      button.dataset.settingsPanelId = entry.desc.id;
      button.dataset.pluginId = entry.pluginId || settingsPanelSource(entry.desc.id) || '';
      button.addEventListener('click', () => selectPluginSettingsPanel(entry.desc.id));
      group.appendChild(button);
      count += 1;
    });
    container.appendChild(group);
  });
  if (needle && count === 0) {
    container.appendChild(el('p', {
      className: 'hint settings-plugin-nav-empty',
      textContent: app.msg('settings.plugins.no_match'),
    }));
  }
}

function renderPluginSettingsNav() {
  const nav = $('settings-tabs');
  if (!nav) return;
  Array.from(nav.querySelectorAll ? nav.querySelectorAll('.settings-plugin-nav-groups') : [])
    .forEach((node) => node.remove());
  const groups = el('div', { className: 'settings-plugin-nav-groups' });
  const filter = el('input', {
    type: 'search',
    className: 'settings-plugin-filter',
    placeholder: '筛选插件…',
    value: pluginSettingsFilter,
  });
  filter.setAttribute('aria-label', app.msg('settings.plugins.list_label'));
  filter.addEventListener('input', () => {
    pluginSettingsFilter = filter.value;
    renderPluginSettingsNavEntries(groups);
  });
  groups.appendChild(filter);
  nav.appendChild(groups);
  renderPluginSettingsNavEntries(groups);
}

function selectPluginSettingsPanel(target) {
  if (!target || !hasSettingsPanel(target)) return;
  const entry = visiblePluginSettingsEntries().find((item) => item.desc.id === target);
  if (!entry) return;
  const tab = pluginSettingsTabId(target);
  if (panel.tab === tab) {
    panel.pluginSettingsSelected = target;
    return;
  }
  panel.pluginSettingsSelected = target;
  setTab(tab);
}

function renderPluginSettingsPane() {
  const pane = pluginSettingsPaneBox;
  if (!pane) return;
  releasePluginSettings();
  pane.innerHTML = '';
  pane.removeAttribute('data-settings-panel-active');
  const desc = selectedPluginSettingsPanel();
  if (!desc) {
    pane.dataset.settingsPanelState = 'empty';
    pane.appendChild(el('p', {
      className: 'hint settings-plugin-pane-empty settings-plugin-settings-empty',
      textContent: app.msg('settings.plugins.empty'),
    }));
    return;
  }
  const source = settingsPanelSource(desc.id) || '';
  pane.dataset.settingsPanelState = 'ready';
  pane.dataset.settingsPanelActive = desc.id;
  pluginSettingsActiveKey = desc.id;
  const rerender = () => {
    if (pluginSettingsPaneBox === pane) renderPluginSettingsPane();
  };
  const ctx = Object.freeze({
    pluginId: source,
    panelId: desc.id,
    id: desc.id,
    panel: desc,
    host: pane,
    container: pane,
    term,
    msg: app.msg,
    api: app.api,
    navigate,
    state: readOnlyState(),
    getUiState,
    services: source ? serviceContextFor(source) : serviceContext,
    events: source ? eventContextFor(source) : eventContext,
    rerender,
    refresh: rerender,
  });
  try {
    const output = withFrontendSource(source, () => desc.render(ctx));
    if (typeof output === 'string') {
      pane.innerHTML = output;
    } else if (output && typeof output === 'object' && typeof pane.appendChild === 'function') {
      pane.innerHTML = '';
      pane.appendChild(output);
    }
    if (typeof desc.cleanup === 'function') {
      const descriptorCleanup = desc.cleanup;
      pluginSettingsCleanups.push(() => withFrontendSource(source, () => descriptorCleanup(ctx)));
    }
    if (typeof desc.mounted === 'function') {
      const maybeCleanup = withFrontendSource(source, () => desc.mounted(pane, ctx));
      if (typeof maybeCleanup === 'function') pluginSettingsCleanups.push(maybeCleanup);
    }
  } catch (error) {
    warnPluginSettingsError(desc.id, 'render', error);
    pane.dataset.settingsPanelState = 'error';
    pane.innerHTML = '';
    pane.appendChild(el('p', {
      className: 'hint error settings-plugin-pane-error settings-plugin-settings-error',
      textContent: app.msg('settings.plugins.render_failed', {
        message: (error && error.message) || String(error),
      }),
    }));
  }
}

function renderPluginSettingsTab(body) {
  const pane = el('div', { className: 'settings-plugin-pane' });
  pane.setAttribute('role', 'tabpanel');
  body.appendChild(pane);
  pluginSettingsPaneBox = pane;
  renderPluginSettingsPane();
}

/* 启停 / 安装 / 卸载后的刷新：快照已更新，重建左栏并让当前 plugin:* 页签清理 /
 * 回退；仍合法则重画当前面板。其他静态页签只刷新左栏与操作行可见性。 */
function refreshPluginSettingsView(records) {
  let fellBackToPlugins = false;
  if (isPluginSettingsTab(panel.tab)) {
    const target = pluginSettingsPanelId(panel.tab);
    const visible = visiblePluginSettingsEntries().some((entry) => entry.desc.id === target);
    if (visible) {
      panel.pluginSettingsSelected = target;
    } else {
      releasePluginSettings();
      const next = firstVisiblePluginSettingsPanel();
      if (next) {
        panel.tab = pluginSettingsTabId(next.id);
        panel.pluginSettingsSelected = next.id;
      } else {
        panel.tab = 'plugins';
        panel.pluginSettingsSelected = null;
        fellBackToPlugins = true;
      }
    }
  }
  renderPluginSettingsNav();
  syncSettingsActionsRow();
  if (fellBackToPlugins) {
    clearPluginSettingsView();
    const body = $('settings-body');
    if (body) {
      body.innerHTML = '';
      renderPlugins(body, records);
    }
    return;
  }
  if (isPluginSettingsTab(panel.tab)) render();
}

async function refreshPlugins({ refreshSettings = true } = {}) {
  const wrap = pluginPanel;
  if (wrap) {
    wrap.innerHTML = '';
    wrap.appendChild(el('p', { className: 'hint', textContent: app.msg('settings.l927_0') }));
  }
  let records = [];
  try {
    records = await pluginManager.loadPlugins(app.api);
  } catch (err) {
    app.handleError(err);
    if (wrap && pluginPanel === wrap) {
      wrap.innerHTML = '';
      wrap.appendChild(el('p', { className: 'hint', textContent: app.term('settings.l934_0') }));
    }
    return;
  }
  pluginManager.rememberPluginRecords(records);
  if (wrap && pluginPanel === wrap) drawPlugins(wrap, records);
  if (refreshSettings) refreshPluginSettingsView(records);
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

function shortcutGroupTitle(scope) {
  if (scope === 'global') return term('shell.settings.shortcuts.group.global', '通用');
  if (scope === 'board') return term('shell.settings.shortcuts.group.board', '板编辑器');
  if (scope === 'dialog') return term('shell.settings.shortcuts.group.dialog', '对话框');
  if (scope.startsWith('view:')) {
    const viewId = scope.slice(5);
    if (hasView(viewId)) {
      const desc = getView(viewId);
      return app.term(desc.titleCode, viewId) || viewId;
    }
  }
  return scope;
}

function shortcutGroupOrder() {
  const scopes = commandRegistry.registeredScopes();
  const fixed = ['global', 'board', 'dialog'].filter((scope) => scopes.includes(scope));
  const viewOrder = registeredViews().map((view) => `view:${view.id}`);
  const viewScopes = scopes
    .filter((scope) => scope.startsWith('view:'))
    .sort((a, b) => {
      const ia = viewOrder.indexOf(a);
      const ib = viewOrder.indexOf(b);
      return (ia < 0 ? 1e9 : ia) - (ib < 0 ? 1e9 : ib);
    });
  const rest = scopes.filter(
    (scope) => !fixed.includes(scope) && !scope.startsWith('view:'),
  );
  return [...fixed, ...viewScopes, ...rest];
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
  const appendRow = (command) => {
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
  };
  const byScope = new Map();
  rows.forEach((command) => {
    const scope = command.scope || 'global';
    if (!byScope.has(scope)) byScope.set(scope, []);
    byScope.get(scope).push(command);
  });
  const order = shortcutGroupOrder();
  const scopes = [
    ...order.filter((scope) => byScope.has(scope)),
    ...[...byScope.keys()].filter((scope) => !order.includes(scope)),
  ];
  scopes.forEach((scope) => {
    const groupRows = byScope.get(scope) || [];
    if (!groupRows.length) return;
    const groupRow = el('tr', { className: 'shortcut-group-row' });
    groupRow.dataset.scope = scope;
    const header = el('th', {
      colSpan: 5,
      textContent: `${shortcutGroupTitle(scope)}（${groupRows.length}）`,
    });
    groupRow.appendChild(header);
    tbody.appendChild(groupRow);
    groupRows.forEach(appendRow);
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
  if (isPluginSettingsTab(panel.tab)) return;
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
  } else if (panel.tab === 'dependencies') {
    panel.draft.dependencies = clone(panel.defaults.dependencies || { python: null, r: null });
  } else if (panel.tab === 'run') {
    panel.draft.server = clone(panel.defaults.server || {});
  } else if (panel.tab === 'network') {
    panel.draft.network = clone(panel.defaults.network || {});
  }
  panel.dirty = true;
  status(app.msg('settings.l1216_0'));
  render();
}

function cancel() {
  if (isPluginSettingsTab(panel.tab)) return;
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
  panel.onUiStateSync = options && options.onUiStateSync;
  init();
}

export const DEFAULTS_FOR_TESTS = {
  get RESERVED() {
    return panel.reserved;
  },
};

export const THEME_FOR_TESTS = {
  saveThemeSelection,
  mountThemeStylesheet,
  themeStylesheetHref,
  buildThemeManage,
  refreshThemeList,
  installThemeZip,
  uninstallTheme,
  reloadThemesAndSync,
  syncCurrentTheme,
  normalizeFontScale,
  currentFontScale,
  applyFontScaleToDocument,
  saveFontScale,
  renderFontScaleSettings,
};
