/* live-follow 插件前端入口（b-1187）。
 *
 * 通过宿主 plugin_api 的公开接口接线（不 import 宿主内部模块、不占宿主内置 DOM id）：
 *   - getUiState() / subscribeUiEvents()：读当前视图、编辑态（草稿 / 浮层 / 选区）与
 *     宿主自身写入事件（用于回声抑制）；
 *   - refreshCurrentView({areas, force, skipView}) / refreshView(viewId, {force})：
 *     宿主带 seq 防乱序的公开刷新接口；本插件按变化区与编辑态决定刷新或提示；
 *   - 事件流只连插件自有路由 /api/plugins/live-follow/events；任务 UI 与提示条都在
 *     插件自建 DOM（id 以 live-follow- 开头）。
 *
 * 停用本插件（重启后）：入口不加载、SSE 路由不注册、无前端订阅 / 刷新 / 任务 UI。
 */

import {
  getUiState,
  refreshCurrentView,
  refreshView,
  subscribeUiEvents,
  term as hostTerm,
} from '/plugin_api.mjs';

import {
  connectLive,
  decideLiveRefresh,
  disconnectLive,
  hideLiveNotice,
  initLive,
  liveState,
  noteSelfWrite,
  reconnectLive,
  showLiveNotice,
} from './live_client.mjs';
import { dismissTaskPanel, initTaskPanel, updateTaskPanel } from './task_panel.mjs';

const STATUS_CODES = {
  idle: '实时：未连接',
  connecting: '实时：连接中',
  connected: '实时：跟随中',
  reconnecting: '实时：重连中',
  paused: '实时：已暂停',
  error: '实时：重连中',
};

const NOTICE_TEXT = '外部有修改，点击重新载入（当前编辑内容不会被自动覆盖）';
const NOTICE_RELOADED = '已重新载入';

const LIVE_VIEW_AREAS = {
  board: ['board', 'design', 'tree'],
  overview: ['design', 'board', 'runs', 'records', 'tree'],
  design: ['design', 'tree'],
  records: ['records', 'tree'],
  analysis: ['analysis', 'records', 'tree', 'design'],
  'analysis-result': ['analysis'],
  project: ['tree', 'library'],
  run: ['runs'],
  reagents: ['library', 'tree'],
  entities: ['library', 'tree'],
  trash: ['tree', 'records', 'analysis', 'board', 'design', 'runs'],
  assets: ['tree'],
};

/* 宿主自身写请求 → 变化区（由 subscribeUiEvents 的 api.write 事件驱动）。 */
const SELF_WRITE_AREAS = [
  ['/api/experiment/design', ['design', 'tree']],
  ['/api/experiment', ['design', 'tree', 'board']],
  ['/api/plate', ['board', 'tree']],
  ['/api/project', ['tree', 'library']],
  ['/api/records', ['records']],
  ['/api/record', ['records']],
  ['/api/analysis', ['analysis']],
  ['/api/reagent', ['library']],
  ['/api/entity', ['library']],
  ['/api/compound', ['library']],
  ['/api/solution', ['library']],
  ['/api/run', ['runs', 'tree']],
  ['/api/qpcr', ['records', 'runs', 'analysis', 'tree']],
  ['/api/trash', ['tree', 'records', 'analysis', 'board', 'design', 'runs']],
];

const plugin = {
  project: null,
  chain: Promise.resolve(),
  pendingAreas: new Set(),
  statusText: '',
};

function $(id) {
  return typeof document !== 'undefined' ? document.getElementById(id) : null;
}

function make(tag, props, text) {
  const el = document.createElement(tag);
  Object.assign(el, props || {});
  if (text !== undefined) el.textContent = text;
  return el;
}

function injectStyle() {
  if (document.getElementById('live-follow-style')) return;
  const style = make('style', { id: 'live-follow-style' });
  style.textContent = `
.live-follow-notice { position: fixed; top: 46px; left: 50%; transform: translateX(-50%);
  z-index: 45; display: flex; align-items: center; gap: 8px; max-width: min(720px, 92vw);
  padding: 6px 10px; border: 1px solid var(--tox-color-warning-line); background: var(--tox-color-warning-bg);
  color: var(--tox-color-warning-fg); border-radius: var(--tox-radius-control);
  box-shadow: var(--tox-shadow-md); font-size: 12px; }
.live-follow-notice[hidden] { display: none; }
.live-follow-notice span { flex: 1; min-width: 0; }
.live-follow-status-button { border: 0; background: transparent; color: inherit; padding: 0;
  font: inherit; text-decoration: underline; cursor: pointer; }
.live-follow-status-button:hover { color: var(--tox-color-on-accent); }
.live-follow-status[data-state="connected"] { color: var(--tox-color-on-accent); }
.live-follow-status[data-state="reconnecting"],
.live-follow-status[data-state="error"] { color: var(--tox-color-on-accent-danger); }
.live-follow-tasks { position: fixed; right: 14px; bottom: 40px; z-index: 40;
  width: min(360px, 92vw); max-height: 46vh; overflow: auto; padding: 8px 10px;
  border: 1px solid var(--tox-color-line-soft); border-radius: var(--tox-radius-card);
  background: var(--tox-color-surface-raised); color: var(--tox-color-fg);
  box-shadow: var(--tox-shadow-popover); font-size: 12px; }
.live-follow-tasks[hidden] { display: none; }
.live-follow-tasks-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.live-follow-tasks-list { list-style: none; margin: 6px 0 0; padding: 0; display: flex;
  flex-direction: column; gap: 6px; }
.live-follow-task-row { border-top: 1px solid var(--tox-color-line-soft); padding-top: 6px; }
.live-follow-task-row:first-child { border-top: 0; padding-top: 0; }
.live-follow-task-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.live-follow-task-badge { border-radius: var(--tox-radius-option); padding: 0 5px; font-size: 11px;
  background: var(--tox-color-surface-muted); color: var(--tox-color-muted); }
.live-follow-task-row[data-status="running"] .live-follow-task-badge {
  background: var(--tox-color-accent-soft); color: var(--tox-color-accent-strong); }
.live-follow-task-row[data-status="done"] .live-follow-task-badge {
  background: var(--tox-color-success-soft); color: var(--tox-color-success-fg); }
.live-follow-task-row[data-status="failed"] .live-follow-task-badge {
  background: var(--tox-color-danger-bg); color: var(--tox-color-danger); }
.live-follow-task-row[data-status="stale"] .live-follow-task-badge {
  background: var(--tox-color-surface-muted); color: var(--tox-color-muted); }
.live-follow-task-meta { color: var(--tox-color-muted); font-size: 11px; }
  `;
  document.head.appendChild(style);
}

function ensureDom() {
  if (typeof document === 'undefined' || !document.body) return;
  injectStyle();
  if (!document.getElementById('live-follow-notice')) {
    const notice = make('div', {
      id: 'live-follow-notice',
      className: 'live-follow-notice',
      role: 'status',
    });
    notice.setAttribute('aria-live', 'polite');
    notice.hidden = true;
    notice.appendChild(make('span', { id: 'live-follow-notice-text' }));
    notice.appendChild(make('button', {
      id: 'live-follow-notice-reload', type: 'button', className: 'secondary mini-btn',
    }, '重新载入'));
    const dismiss = make('button', {
      id: 'live-follow-notice-dismiss', type: 'button', className: 'secondary mini-btn',
    }, '×');
    dismiss.setAttribute('aria-label', '关闭');
    notice.appendChild(dismiss);
    const host = document.querySelector('.editor-area') || document.body;
    host.appendChild(notice);
  }
  if (!document.getElementById('live-follow-status')) {
    const holder = document.querySelector('#status-bar .status-right') || document.getElementById('status-bar') || document.body;
    const status = make('span', {
      id: 'live-follow-status', className: 'status-item live-follow-status',
    });
    status.dataset.state = 'idle';
    const refresh = make('button', {
      id: 'live-follow-refresh', type: 'button',
      className: 'status-item live-follow-status-button',
    }, '重新载入');
    holder.appendChild(status);
    holder.appendChild(refresh);
  }
  if (!document.getElementById('live-follow-tasks')) {
    const aside = make('aside', {
      id: 'live-follow-tasks', className: 'live-follow-tasks', hidden: true,
    });
    aside.setAttribute('aria-label', '任务进度');
    const head = make('div', { className: 'live-follow-tasks-head' });
    head.appendChild(make('strong', { id: 'live-follow-tasks-title' }, '任务进度'));
    const close = make('button', {
      id: 'live-follow-tasks-close', type: 'button', className: 'secondary mini-btn',
    }, '×');
    close.setAttribute('aria-label', '关闭');
    head.appendChild(close);
    aside.appendChild(head);
    aside.appendChild(make('ul', { id: 'live-follow-tasks-list', className: 'live-follow-tasks-list' }));
    document.body.appendChild(aside);
  }
}

function renderStatus(kind) {
  const el = $('live-follow-status');
  if (!el) return;
  const state = kind || 'idle';
  el.dataset.state = state;
  el.textContent = STATUS_CODES[state] || STATUS_CODES.idle;
  /* b-1512：状态栏极简——connected 常态隐藏，仅异常 / 重连时显示（保留 dataset/textContent）。 */
  el.hidden = state === 'connected';
  const refresh = $('live-follow-refresh');
  if (refresh) refresh.hidden = state === 'connected';
}

function statusBarMessage(text) {
  const el = $('status');
  if (el && text) el.textContent = text;
}

function areasForWrite(url) {
  const path = String(url || '').split('?')[0];
  for (const [prefix, areas] of SELF_WRITE_AREAS) {
    if (path === prefix || path.startsWith(`${prefix}/`)) return areas;
  }
  return null;
}

function viewEditing(view, editing, state) {
  if (!editing) return false;
  if (view === 'design') return Boolean(editing.design);
  if (view === 'board') return Boolean(editing.board);
  if (view === 'records') return Boolean(editing.records);
  if (view === 'analysis') return Boolean(editing.analysis);
  return false;
}

function viewAffected(view, areas) {
  const wanted = LIVE_VIEW_AREAS[view];
  if (!wanted) return false;
  return wanted.some((area) => areas.includes(area));
}

function normalizeProject(value) {
  return String(value || '').replace(/\//g, '\\').toLowerCase();
}

function enqueue(task) {
  plugin.chain = plugin.chain.then(task).catch(() => {});
  return plugin.chain;
}

function showDeferredNotice(areas) {
  areas.forEach((area) => plugin.pendingAreas.add(area));
  showLiveNotice(NOTICE_TEXT, () => {
    const pending = Array.from(plugin.pendingAreas);
    plugin.pendingAreas.clear();
    enqueue(() => refreshCurrentView({ areas: pending, force: true }))
      .then(() => statusBarMessage(NOTICE_RELOADED));
  });
}

async function refreshFromPayload(payload) {
  const state = getUiState();
  if (!state.project || !payload) return;
  if (payload.project && normalizeProject(payload.project) !== normalizeProject(state.project)) return;
  const areas = (payload.areas || []).map(String).filter((area) => area !== 'task');
  if (!areas.length) return;
  const view = state.activeView;
  const editing = state.editing || {};
  const affected = viewAffected(view, areas);
  const overlay = Boolean(editing.overlay);
  /* 项目信息页脏表单：沿用宿主既有确认询问（不静默覆盖），不弹插件提示条。 */
  if (affected && view === 'project' && !overlay && editing.projectDirty) {
    await refreshCurrentView({ areas });
    return;
  }
  const decision = decideLiveRefresh({
    affected,
    overlay,
    editing: viewEditing(view, editing, state),
  });
  if (decision === 'defer') {
    await refreshCurrentView({ areas, skipView: true });
    showDeferredNotice(areas);
    return;
  }
  await refreshCurrentView({ areas });
}

function syncProject(project) {
  const target = project ? String(project) : '';
  if (target === plugin.project) return;
  plugin.project = target || null;
  plugin.pendingAreas.clear();
  hideLiveNotice();
  if (target) connectLive(target);
  else disconnectLive();
}

function manualReload() {
  if (!plugin.project) return;
  hideLiveNotice();
  plugin.pendingAreas.clear();
  const status = liveState();
  if (!status.connected && !status.paused) reconnectLive();
  enqueue(async () => {
    await refreshCurrentView({ force: true });
    statusBarMessage(NOTICE_RELOADED);
  });
}

function init() {
  ensureDom();
  const initial = getUiState();
  syncProject(initial.project);
  initLive({
    onChange: (payload) => {
      enqueue(() => refreshFromPayload(payload));
    },
    onTasks: (tasks) => updateTaskPanel(tasks),
    onStatus: (kind) => renderStatus(kind),
    onSync: () => {
      enqueue(() => refreshCurrentView({}));
    },
  });
  initTaskPanel({ termFn: (code) => hostTerm(code, '') || undefined });
  renderStatus(liveState().status);
  const refreshButton = $('live-follow-refresh');
  if (refreshButton) refreshButton.addEventListener('click', () => manualReload());
  const closeButton = $('live-follow-tasks-close');
  if (closeButton) closeButton.addEventListener('click', () => dismissTaskPanel());
  subscribeUiEvents((event) => {
    if (!event || !event.kind) return;
    if (event.kind === 'project.changed') {
      syncProject(event.project);
      return;
    }
    if (event.kind === 'api.write') {
      const areas = areasForWrite(event.url);
      if (areas) noteSelfWrite(areas);
      return;
    }
    if (event.kind === 'view.changed') {
      /* 视图切换时若有待处理提示，保留；无需重连。 */
      return;
    }
    if (event.kind === 'window.changed') {
      /* live_client 自己监听 visibilitychange；这里只刷新状态文案。 */
      renderStatus(liveState().status);
    }
  });
}

export {
  // 供 node / 调试读取（不改宿主状态）
  refreshFromPayload,
};

if (typeof document !== 'undefined' && document.body) {
  init();
} else if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
  document.addEventListener('DOMContentLoaded', init, { once: true });
}

/* 供测试与排障：导出当前插件自有刷新决策映射（纯数据）。 */
export const LIVE_VIEW_AREA_MAP = LIVE_VIEW_AREAS;
