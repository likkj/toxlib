/* live-follow 插件任务进度浮层（b-1187；由 b-1185 live_tasks.js 迁入）。
 *
 * 渲染到插件自有 DOM `#live-follow-tasks`：运行中常驻（label/kind/step/进度/耗时
 * 每秒刷新）、done/failed 短暂显示（30s）、stale 忽略、可关闭、新事件重新显示。
 * 不依赖宿主 shell.js；DOM 由插件入口创建，id 全部属于本插件命名空间。
 */

const TASK_TTL_MS = 30000;
const TASK_STALE_MS = 300000;

const panel = {
  tasks: [],
  dismissed: false,
  timer: null,
  termFn: null,
};

function $(id) {
  return typeof document !== 'undefined' ? document.getElementById(id) : null;
}

/** 任务显示状态：running / stale / done / failed（stale 来自后端或本地超时）。 */
export function taskDisplayStatus(task, now = Date.now()) {
  if (!task) return 'done';
  if (task.status === 'running') {
    if (task.stale) return 'stale';
    const updated = taskTimeMs(task);
    if (updated && now - updated > TASK_STALE_MS) return 'stale';
    return 'running';
  }
  if (task.status === 'failed') return 'failed';
  return 'done';
}

export function taskTimeMs(task) {
  if (!task) return 0;
  const value = Date.parse(task.updated_at || task.started_at || '');
  return Number.isFinite(value) ? value : 0;
}

export function taskElapsedSeconds(task) {
  const start = taskTimeMs({ updated_at: task.started_at || task.updated_at });
  if (!start) return 0;
  const status = taskDisplayStatus(task, start + TASK_STALE_MS + 1);
  const end = status === 'running' ? Date.now() : (taskTimeMs(task) || Date.now());
  return Math.max(0, Math.round((end - start) / 1000));
}

/** 过滤出应显示的任务：运行中 + 30s 内结束的 done/failed；stale 忽略。 */
export function visibleLiveTasks(tasks, now = Date.now()) {
  const out = [];
  (tasks || []).forEach((task) => {
    if (!task) return;
    const status = taskDisplayStatus(task, now);
    if (status === 'stale') return;
    if (status === 'running') {
      out.push(task);
      return;
    }
    const updated = taskTimeMs(task);
    if (!updated || now - updated <= TASK_TTL_MS) out.push(task);
  });
  return out.slice(0, 6);
}

function labelOf(code, fallback) {
  if (typeof panel.termFn === 'function') {
    const value = panel.termFn(code);
    if (value) return value;
  }
  return fallback;
}

export function taskStatusLabel(status) {
  if (status === 'running') return labelOf('shell.live.task.running', '运行中');
  if (status === 'done') return labelOf('shell.live.task.done', '已完成');
  if (status === 'failed') return labelOf('shell.live.task.failed', '失败');
  return labelOf('shell.live.task.stale', '已过期');
}

function buildRow(task, status) {
  const doc = document;
  const row = doc.createElement('li');
  row.className = 'live-follow-task-row';
  row.dataset.status = status;
  row.dataset.taskId = String(task.id || '');
  const line = doc.createElement('div');
  line.className = 'live-follow-task-line';
  const label = doc.createElement('strong');
  label.textContent = String(task.label || task.kind || '');
  const badge = doc.createElement('span');
  badge.className = 'live-follow-task-badge';
  badge.textContent = taskStatusLabel(status);
  line.appendChild(label);
  line.appendChild(badge);
  row.appendChild(line);
  const meta = doc.createElement('div');
  meta.className = 'live-follow-task-meta';
  const parts = [];
  if (task.kind) parts.push(String(task.kind));
  if (task.step) parts.push(String(task.step));
  const total = Number(task.total) || 0;
  if (total > 0) parts.push(`${Number(task.current) || 0}/${total}`);
  parts.push(`${taskElapsedSeconds(task)}s`);
  meta.textContent = parts.join(' · ');
  row.appendChild(meta);
  if (task.message) {
    const note = doc.createElement('div');
    note.className = 'live-follow-task-meta';
    note.textContent = String(task.message);
    row.appendChild(note);
  }
  return row;
}

/** 按当前状态重绘浮层（内部用；每秒计时器调用以刷新耗时）。 */
export function paintTaskPanel() {
  const box = $('live-follow-tasks');
  const list = $('live-follow-tasks-list');
  if (!box || !list) return;
  if (panel.dismissed) {
    box.hidden = true;
    list.textContent = '';
    return;
  }
  const tasks = visibleLiveTasks(panel.tasks);
  if (!tasks.length) {
    box.hidden = true;
    list.textContent = '';
    return;
  }
  box.hidden = false;
  list.textContent = '';
  tasks.forEach((task) => {
    list.appendChild(buildRow(task, taskDisplayStatus(task)));
  });
}

export function updateTaskPanel(tasks) {
  panel.tasks = Array.isArray(tasks) ? tasks.slice() : [];
  panel.dismissed = false;
  paintTaskPanel();
}

export function dismissTaskPanel() {
  panel.dismissed = true;
  paintTaskPanel();
}

/** 初始化：注入术语读取函数并启动每秒刷新耗时的计时器（浏览器里调用一次）。 */
export function initTaskPanel(options = {}) {
  if (typeof options.termFn === 'function') panel.termFn = options.termFn;
  panel.dismissed = false;
  paintTaskPanel();
  if (panel.timer === null && typeof setInterval === 'function') {
    panel.timer = setInterval(() => {
      if (panel.tasks.length) paintTaskPanel();
    }, 1000);
  }
}

export function currentTaskPanelTasks() {
  return panel.tasks.slice();
}
