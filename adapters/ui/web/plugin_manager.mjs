/* 设置页「插件」区的数据操作与渲染（b-538 / P6c）。
 *
 * 装卸语义（用户 2026-12-05 拍板）：安装 / 启停 / 卸载都只改磁盘与清单，
 * **重启后生效**；同进程不热重载。所以数据操作与渲染分开：
 *   - 数据操作（loadPlugins / setPluginEnabled / installPlugin / uninstallPlugin /
 *     restartServer）只经宿主 API，可在 node 里用假 api 断言请求 URL 与形状；
 *   - 渲染（renderPluginPanel）只读记录、只调回调，不自己发请求。
 *
 * 轮询：重启后只用 ``/api/health`` 探活。``GET /api/plugins`` 每次都会对每个插件
 * 目录做全量文件哈希（≤50MB/插件，P6a 的指纹语义），**绝不能拿来轮询**
 * （b-537 低影响项 ⑤）。
 *
 * 信任模型：插件 = 完全信任（同进程同 DOM）。UI 如实说明，不假装有沙箱。
 */
import { term, msg } from './app.js';

export const HEALTH_URL = '/api/health';
export const PLUGIN_INSTALL_URL = '/api/plugins/install';
export const PLUGIN_RESTART_URL = '/api/plugins/restart';

function postJson(api, url, payload) {
  return api(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload || {}),
  });
}

function pluginUrl(pluginId, action) {
  return `/api/plugins/${encodeURIComponent(pluginId)}/${action}`;
}

/** ``GET /api/plugins`` → 记录数组（含 frontend_url / pending_restart / error）。 */
export async function loadPlugins(api) {
  const body = await api('/api/plugins');
  return (body && body.data && body.data.plugins) || [];
}

/* ---------------- 最近一次 /api/plugins 快照（b-1289） ----------------
 * 设置页左栏插件分组 / 启用过滤复用 boot 与刷新时已拉取的记录，不新增轮询或
 * 渲染期网络请求。``rememberPluginRecords`` 以最近一次刷新替换快照；未加载过
 * 快照时 ``pluginEnabledOf`` 返回 true（兼容旧行为：面板保持可见）。 */
const pluginRecords = new Map();
let pluginRecordsLoaded = false;

function rememberRecord(record) {
  if (!record || typeof record !== 'object' || typeof record.plugin_id !== 'string') return;
  if (!record.plugin_id) return;
  pluginRecords.set(record.plugin_id, {
    source: typeof record.source === 'string' ? record.source : '',
    name: typeof record.name === 'string' ? record.name : '',
    enabled: record.enabled !== false,
    manifest_error: record.manifest_error || '',
  });
}

export function rememberPluginRecords(records) {
  if (!Array.isArray(records)) return;
  pluginRecords.clear();
  records.forEach(rememberRecord);
  pluginRecordsLoaded = true;
}

/** 插件在最近一次快照里的 source（builtin / user / ''；缺记录或未加载返回 ''）。 */
export function pluginSourceOf(pluginId) {
  const record = pluginRecords.get(pluginId);
  return record ? record.source : '';
}

/** 插件显示名（/api/plugins 的 name；缺失回落 ''）。 */
export function pluginNameOf(pluginId) {
  const record = pluginRecords.get(pluginId);
  return record ? record.name : '';
}

/**
 * 插件是否可见（未加载过快照 → true 兼容；已加载后缺失=卸载隐藏，
 * enabled===false 或 manifest_error 也隐藏）。
 */
export function pluginEnabledOf(pluginId) {
  if (!pluginRecordsLoaded) return true;
  const record = pluginRecords.get(pluginId);
  return Boolean(record && record.enabled !== false && !record.manifest_error);
}

export function setPluginEnabled(api, pluginId, enabled) {
  return postJson(api, pluginUrl(pluginId, enabled ? 'enable' : 'disable'));
}

export function uninstallPlugin(api, pluginId) {
  return postJson(api, pluginUrl(pluginId, 'uninstall'));
}

/** 原始 zip 字节上传；服务端复用 ``install_zip`` 的全部校验。 */
export function installPlugin(api, file) {
  return api(PLUGIN_INSTALL_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/zip' },
    body: file,
  });
}

/**
 * 轮询轻量端点直到服务回来。默认打 ``/api/health``（固定 JSON，不做任何哈希），
 * 不用 ``/api/plugins``——那会对每个插件目录做全量指纹。
 */
export async function waitForServer(api, options = {}) {
  const attempts = options.attempts == null ? 60 : options.attempts;
  const interval = options.interval == null ? 500 : options.interval;
  const sleep =
    options.sleep || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
  const url = options.healthUrl || HEALTH_URL;
  let lastError = null;
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    try {
      const body = await api(url);
      if (!body || body.ok !== false) return true;
    } catch (error) {
      lastError = error;
    }
    if (attempt < attempts - 1) await sleep(interval);
  }
  throw lastError || new Error(msg('plugin_manager.l75_0'));
}

/** 发重启请求 → 探活 → 重载页面（新进程才会加载新副本）。 */
export async function restartServer(api, options = {}) {
  await postJson(api, PLUGIN_RESTART_URL);
  await waitForServer(api, options);
  const reload =
    options.reload ||
    (() => {
      if (typeof window !== 'undefined' && window.location) window.location.reload();
    });
  reload();
  return true;
}

/* ---------------- 渲染 ---------------- */

/** 记录 → 一句人话状态。``pending_restart`` 是「磁盘副本变了」，不是「坏了」。 */
export function pluginStateText(record) {
  if (record.manifest_error) return msg('plugin_manager.l100_0', { manifest_error: record.manifest_error });
  if (record.error) return msg('plugin_manager.l101_0', { error: record.error });
  if (record.pending_restart) return msg('plugin_manager.l102_0');
  if (!record.enabled) {
    return record.loaded ? msg('plugin_manager.l104_0') : msg('plugin_manager.l104_1');
  }
  if (!record.loaded) return msg('plugin_manager.l106_0');
  return term('plugin_manager.l107_0');
}

function make(doc, tag, props) {
  const node = doc.createElement(tag);
  Object.assign(node, props || {});
  return node;
}

/**
 * 把插件列表画进 ``container``（新建时清空）。``options``:
 *   records / term(code, fallback) / status(text, isError) / restartPending(bool) /
 *   confirm(text, onOk)（复用宿主已有的确认对话框；不传则直接执行）/
 *   actions: {toggle(id, enabled), uninstall(id), install(file), restart()} / document。
 * 返回 container。
 */
export function renderPluginPanel(container, options) {
  const doc = options.document || document;
  const term = options.term || ((code, fallback) => fallback || code);
  /* b-908：来源显示名走 options.json 的 ``plugin.source``，由调用方传入 opt 回调。 */
  const opt = options.opt || ((table, code, fallback) => (fallback === undefined ? code : fallback));
  const confirm = options.confirm || ((_text, onOk) => onOk());
  const records = options.records || [];
  const actions = options.actions || {};
  container.innerHTML = '';

  const head = make(doc, 'div', { className: 'row plugin-manager-head' });
  const installInput = make(doc, 'input', { type: 'file', accept: '.zip,application/zip' });
  installInput.hidden = true;
  installInput.id = 'plugin-install-file';
  const installButton = make(doc, 'button', {
    type: 'button',
    className: 'secondary',
    textContent: msg('plugin_manager.l138_0'),
  });
  installButton.id = 'plugin-install-button';
  installButton.addEventListener('click', () => installInput.click());
  installInput.addEventListener('change', () => {
    const file = installInput.files && installInput.files[0];
    if (file && actions.install) actions.install(file);
    installInput.value = '';
  });
  const restartButton = make(doc, 'button', {
    type: 'button',
    textContent: options.restartPending ? term('plugin_manager.l149_0') : term('plugin_manager.l149_1'),
  });
  restartButton.id = 'plugin-restart-button';
  restartButton.disabled = Boolean(options.restartPending);
  restartButton.addEventListener('click', () => {
    if (actions.restart) actions.restart();
  });
  head.appendChild(installButton);
  head.appendChild(installInput);
  head.appendChild(restartButton);
  container.appendChild(head);

  container.appendChild(
    make(doc, 'p', {
      className: 'hint plugin-trust-note',
      textContent:
        msg('plugin_manager.l165_0')
        + msg('plugin_manager.l166_0'),
    }),
  );

  if (!records.length) {
    container.appendChild(
      make(doc, 'p', { className: 'hint', textContent: msg('plugin_manager.l172_0') }),
    );
    return container;
  }

  const table = make(doc, 'table', { className: 'data-table plugin-table' });
  const thead = make(doc, 'thead');
  const headRow = make(doc, 'tr');
  ['plugin', 'version', 'source', 'status', 'actions'].forEach((key) => {
    headRow.appendChild(make(doc, 'th', { textContent: opt('plugin_manager.table.headers', key) }));
  });
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = make(doc, 'tbody');

  records.forEach((record) => {
    const row = make(doc, 'tr', { className: 'plugin-row' });
    row.dataset.pluginId = record.plugin_id;
    const nameCell = make(doc, 'td');
    nameCell.appendChild(make(doc, 'strong', { textContent: record.name || record.plugin_id }));
    nameCell.appendChild(make(doc, 'span', { className: 'hint', textContent: record.plugin_id }));
    row.appendChild(nameCell);
    row.appendChild(make(doc, 'td', { textContent: record.version || '—' }));
    row.appendChild(
      make(doc, 'td', {
        textContent: opt('plugin_manager.source', record.source, record.source),
      }),
    );
    const state = make(doc, 'td', { className: 'plugin-state', textContent: pluginStateText(record) });
    row.appendChild(state);

    const cell = make(doc, 'td', { className: 'plugin-actions' });
    const toggle = make(doc, 'button', {
      type: 'button',
      className: 'mini-btn',
      textContent: record.enabled ? term('plugin_manager.l207_0') : term('plugin_manager.l207_1'),
    });
    toggle.dataset.pluginAction = 'toggle';
    toggle.addEventListener('click', () => {
      if (actions.toggle) actions.toggle(record.plugin_id, !record.enabled);
    });
    cell.appendChild(toggle);

    const remove = make(doc, 'button', {
      type: 'button',
      className: 'mini-btn',
      textContent: term('plugin_manager.l218_0'),
    });
    remove.dataset.pluginAction = 'uninstall';
    const removable = record.source === 'user';
    remove.disabled = !removable;
    if (!removable) {
      remove.title = msg('plugin_manager.l224_0');
    }
    remove.addEventListener('click', () => {
      if (!removable || !actions.uninstall) return;
      // 卸载 = 删目录 + 清清单，不可恢复：先确认，取消时不发请求（b-541）。
      const proceed = () => actions.uninstall(record.plugin_id);
      confirm(
        msg('plugin_manager.l231_0', { plugin_id: record.name || record.plugin_id, plugin_id1: record.plugin_id })
          + msg('plugin_manager.l232_0'),
        proceed,
      );
    });
    cell.appendChild(remove);
    row.appendChild(cell);
    tbody.appendChild(row);
  });

  table.appendChild(tbody);
  container.appendChild(table);
  return container;
}
