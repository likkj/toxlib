/* 工作台打开 / 关闭 / 重开桥（b-1611 方案 B：宿主 SSE `/api/ui/events` + `POST /api/ui/open-tab/ack`；
 * b-1657 扩 action=close-tab / reopen-tab）。
 *
 * 纯函数 + 可注入依赖；**不 import shell.js**（避免循环依赖），由 shell.js 在 boot 末尾
 * 注入宿主 opener（activateView / openBoard / openRecordTab / openRunTabById /
 * openAnalysisResultById / activateExperiment）、标签关闭 / 重开（closeTab /
 * closeOtherTabs / closeRightTabs / reopenClosedTab / canReopen）与只读草稿检查（getTabDraft）。
 *
 * 用户拍板语义：
 *   - 同一 view + key 已开 → 切换（switched）；未开 → 总是新开标签（forceNew = !exists）；
 *     `new:true`（--new）→ 即使已存在也强制新开。
 *   - 跨项目：目标项目与界面当前项目不同，或界面未打开项目 → 拒绝 E_PROJECT_MISMATCH
 *     （不自动切换项目）。
 *   - 未知视图 → E_VIEW_UNKNOWN；opener 异常 → ack error（E_OPEN_FAILED / 透传具体码）。
 *   - close-tab：mode=tab|current|view|others|right；先按 getTabDraft 查目标标签草稿，
 *     任一目标含未保存草稿且 force 不为真 → 整单拒绝 E_UNSAVED_DRAFT（details.blocked），
 *     不动任何标签；force=true 才按 GUI 不保存关闭；无命中标签 E_TAB_NOT_FOUND。
 *   - reopen-tab：对应 shell reopenClosedTab；无已关闭标签 → E_NO_CLOSED_TAB。
 * 不新增静态 DOM id；不直接读写项目数据。
 */

/** 25 个内置视图 → 参数类别（与 Python `adapters/ui/workbench_views.py` 一一对应）。 */
export const VIEW_PARAMS = Object.freeze({
  board: 'board',
  run: 'run',
  records: 'records',
  'analysis-result': 'analysis-result',
  design: 'exp',
  overview: 'exp',
  acute: 'exp',
  analysis: 'exp',
  qpcr: 'exp',
  rna: 'exp',
  reagent: 'exp',
  project: 'global',
  welcome: 'global',
  solution: 'global',
  reagents: 'global',
  assets: 'global',
  entities: 'global',
  reference: 'global',
  settings: 'global',
  trash: 'global',
  exposure: 'global',
  'exposure-register': 'global',
  'exposure-convert': 'global',
  'exposure-reference': 'global',
  empty: 'global',
});

export const OPENABLE_VIEWS = Object.freeze(Object.keys(VIEW_PARAMS).sort());

/** 项目路径归一：反斜杠→正斜杠、去尾斜杠、小写（Windows 大小写不敏感）。 */
export function normalizeProjectPath(value) {
  const text = String(value == null ? '' : value).trim().replace(/\\/g, '/');
  const trimmed = text.length > 1 ? text.replace(/\/+$/, '') : text;
  return trimmed.toLowerCase();
}

/** 错误对象 → 稳定错误码（app.api 错误把服务端信封挂在 `error.body`）。 */
export function errorCodeOf(error) {
  if (!error) return '';
  if (error.body && error.body.error && error.body.error.code) {
    return String(error.body.error.code);
  }
  if (error.code) return String(error.code);
  return '';
}

/**
 * 把 open-tab 指令解析为执行计划（纯函数）。
 * @returns {{kind:'board'|'run'|'records'|'analysis-result'|'exp-view'|'view', view:string,
 *   category:string, key:string|null, title:string|null, new:boolean, exp?:string|null,
 *   plate?:string, recordId?:string, runId?:string, analysisId?:string}
 *   | {error:{code:string, message:string}}}
 */
export function resolveOpenPlan(cmd, ctx) {
  const c = cmd || {};
  const context = ctx || {};
  const rawView = c.view == null ? '' : String(c.view).trim();
  if (!rawView || !Object.prototype.hasOwnProperty.call(VIEW_PARAMS, rawView)) {
    return {
      error: { code: 'E_VIEW_UNKNOWN', message: `未知视图：${rawView || String(c.view || '')}` },
    };
  }
  if (typeof context.hasView === 'function' && !context.hasView(rawView)) {
    return { error: { code: 'E_VIEW_UNKNOWN', message: `视图未注册：${rawView}` } };
  }
  const targetProject = c.project == null ? '' : String(c.project).trim();
  if (targetProject && normalizeProjectPath(targetProject) !== normalizeProjectPath(context.project)) {
    return {
      error: {
        code: 'E_PROJECT_MISMATCH',
        message: `界面当前项目 ${context.project || '（未打开项目）'} 与目标项目 ${targetProject} 不一致；请先在 GUI 中打开该项目后重试`,
      },
    };
  }
  const category = VIEW_PARAMS[rawView];
  const key = c.key == null || c.key === '' ? null : String(c.key);
  const title = c.title == null || c.title === '' ? null : String(c.title);
  const base = { view: rawView, category, title, new: Boolean(c.new) };
  if (category === 'board') {
    const exp = c.exp == null ? '' : String(c.exp).trim();
    const plate = c.plate == null ? '' : String(c.plate).trim();
    if (!exp || !plate) {
      return { error: { code: 'E_USAGE', message: 'view=board 需要 exp 与 plate' } };
    }
    return { ...base, kind: 'board', key: null, exp, plate };
  }
  if (category === 'run') {
    const runId = c.runId == null ? '' : String(c.runId).trim();
    if (!runId) return { error: { code: 'E_USAGE', message: 'view=run 需要 runId' } };
    return { ...base, kind: 'run', key: runId, runId };
  }
  if (category === 'records') {
    const recordId = c.recordId == null ? '' : String(c.recordId).trim();
    if (recordId) {
      return { ...base, kind: 'records', key: `record:${recordId}`, recordId };
    }
    return { ...base, kind: 'view', key };
  }
  if (category === 'analysis-result') {
    const analysisId = c.analysisId == null ? '' : String(c.analysisId).trim();
    if (!analysisId) {
      return { error: { code: 'E_USAGE', message: 'view=analysis-result 需要 analysisId' } };
    }
    return { ...base, kind: 'analysis-result', key: null, analysisId };
  }
  if (category === 'exp') {
    const exp = c.exp == null ? '' : String(c.exp).trim();
    return { ...base, kind: 'exp-view', key, exp: exp || null };
  }
  return { ...base, kind: 'view', key };
}

/** 同一 view + key 的标签是否已存在（与 views.mjs chooseTab 的身份口径一致）。 */
export function tabExists(tabs, view, key) {
  const identity = key || null;
  return (tabs || []).some(
    (tab) => tab && tab.view === view && (tab.key || null) === identity,
  );
}

/** b-1657：关闭模式（与 server.py `_UI_CLOSE_MODES` 一一对应）。 */
export const CLOSE_MODES = Object.freeze(['tab', 'current', 'view', 'others', 'right']);

/**
 * 把 close-tab / reopen-tab 指令解析为执行计划（纯函数）。
 * @returns {{kind:'close-tab', action:'close-tab', mode:string, tabId?:string,
 *   view?:string, key?:string|null, force:boolean, project:string|null}
 *   | {kind:'reopen-tab', action:'reopen-tab', project:string|null}
 *   | {error:{code:string, message:string}}}
 */
export function resolveClosePlan(cmd, ctx) {
  const c = cmd || {};
  const context = ctx || {};
  const action = c.action == null ? '' : String(c.action).trim();
  if (action !== 'close-tab' && action !== 'reopen-tab') {
    return { error: { code: 'E_USAGE', message: `未知动作：${action || String(c.action || '')}` } };
  }
  const targetProject = c.project == null ? '' : String(c.project).trim();
  if (targetProject && normalizeProjectPath(targetProject) !== normalizeProjectPath(context.project)) {
    return {
      error: {
        code: 'E_PROJECT_MISMATCH',
        message: `界面当前项目 ${context.project || '（未打开项目）'} 与目标项目 ${targetProject} 不一致；请先在 GUI 中打开该项目后重试`,
      },
    };
  }
  if (action === 'reopen-tab') {
    return { action, kind: 'reopen-tab', project: targetProject || null };
  }
  const mode = c.mode == null ? '' : String(c.mode).trim();
  if (!CLOSE_MODES.includes(mode)) {
    return {
      error: { code: 'E_USAGE', message: `未知关闭模式：${mode || String(c.mode || '')}` },
    };
  }
  const force = Boolean(c.force);
  if (mode === 'tab') {
    const tabId = c.tabId == null ? '' : String(c.tabId).trim();
    if (!tabId) return { error: { code: 'E_USAGE', message: 'mode=tab 需要 tabId' } };
    return { action, kind: 'close-tab', mode, tabId, force, project: targetProject || null };
  }
  if (mode === 'view') {
    const rawView = c.view == null ? '' : String(c.view).trim();
    if (!rawView || !Object.prototype.hasOwnProperty.call(VIEW_PARAMS, rawView)) {
      return {
        error: { code: 'E_VIEW_UNKNOWN', message: `未知视图：${rawView || String(c.view || '')}` },
      };
    }
    if (typeof context.hasView === 'function' && !context.hasView(rawView)) {
      return { error: { code: 'E_VIEW_UNKNOWN', message: `视图未注册：${rawView}` } };
    }
    const key = c.key == null || c.key === '' ? null : String(c.key);
    return {
      action, kind: 'close-tab', mode, view: rawView, key, force,
      project: targetProject || null,
    };
  }
  return { action, kind: 'close-tab', mode, force, project: targetProject || null };
}

/** 按 action 分派：缺省 / open-tab 走 resolveOpenPlan，close-tab / reopen-tab 走 resolveClosePlan。 */
export function resolveCommandPlan(cmd, ctx) {
  const raw = cmd && cmd.action != null ? String(cmd.action).trim() : '';
  if (!raw || raw === 'open-tab') return resolveOpenPlan(cmd, ctx);
  return resolveClosePlan(cmd, ctx);
}

/** 用户拍板：已开默认切换，未开总是新开（forceNew=!exists）；--new 强制新开。 */
export function forceNewFor(tabs, view, key, isNew) {
  return Boolean(isNew) || !tabExists(tabs, view, key);
}

/** ack 的动作标签：switched / new / opened。 */
export function actionFor(exists, isNew) {
  if (isNew) return 'new';
  return exists ? 'switched' : 'opened';
}

/** 从页面取本地令牌 meta（index.html 由服务端注入）。 */
export function readWorkbenchToken(doc) {
  try {
    const node = doc && typeof doc.querySelector === 'function'
      ? doc.querySelector('meta[name="toxlib-ui-token"]')
      : null;
    return node && node.content ? String(node.content) : '';
  } catch (_) {
    return '';
  }
}

function tabSnapshot(tab, plan) {
  if (tab) {
    return {
      id: tab.id || null,
      view: tab.view || plan.view,
      key: tab.key || null,
      title: tab.title || null,
    };
  }
  return { id: null, view: plan.view, key: plan.key || null, title: plan.title || null };
}

function tabSnapOrEmpty(tab) {
  if (!tab) return { id: null, view: null, key: null, title: null };
  return {
    id: tab.id || null,
    view: tab.view || null,
    key: tab.key || null,
    title: tab.title || null,
  };
}

function tabSnapStrict(tab) {
  return {
    id: tab && tab.id ? tab.id : null,
    view: tab && tab.view ? tab.view : null,
    key: tab && tab.key ? tab.key : null,
    title: tab && tab.title ? tab.title : null,
  };
}

function closeError(code, message, extra) {
  const err = new Error(message);
  err.code = code;
  if (extra) {
    if (extra.hint) err.hint = extra.hint;
    if (extra.details) err.details = extra.details;
  }
  return err;
}

/** 按关闭模式从当前标签表选目标标签；无命中抛 E_TAB_NOT_FOUND / E_NO_ACTIVE_TAB。 */
function selectCloseTargets(plan, tabs, active) {
  const list = Array.isArray(tabs) ? tabs.filter(Boolean) : [];
  if (plan.mode === 'tab') {
    const target = list.find((tab) => tab.id === plan.tabId);
    if (!target) throw closeError('E_TAB_NOT_FOUND', `标签不存在：${plan.tabId}`);
    if (target.closable === false) throw closeError('E_TAB_NOT_CLOSABLE', `标签不可关闭：${plan.tabId}`);
    return [target];
  }
  if (plan.mode === 'current') {
    if (!active || !active.id) throw closeError('E_NO_ACTIVE_TAB', '当前没有活动标签可关闭');
    return [active];
  }
  if (plan.mode === 'view') {
    const targets = list.filter(
      (tab) => tab.view === plan.view && (tab.key || null) === (plan.key || null),
    );
    if (!targets.length) {
      throw closeError(
        'E_TAB_NOT_FOUND',
        `没有找到匹配的标签：view=${plan.view}${plan.key ? ` key=${plan.key}` : ''}`,
      );
    }
    if (targets.some((tab) => tab.closable === false)) {
      throw closeError('E_TAB_NOT_CLOSABLE', `匹配的标签不可关闭：view=${plan.view}`);
    }
    return targets;
  }
  if (plan.mode === 'others') {
    /* 与 shell.closeOtherTabs 同口径：保留活动标签与欢迎页。 */
    const activeId = active && active.id ? active.id : null;
    return list.filter(
      (tab) => tab.id !== activeId && tab.view !== 'welcome' && tab.closable !== false,
    );
  }
  if (plan.mode === 'right') {
    if (!active || !active.id) throw closeError('E_NO_ACTIVE_TAB', '当前没有活动标签，无法关闭右侧标签');
    const at = list.findIndex((tab) => tab.id === active.id);
    if (at < 0) throw closeError('E_NO_ACTIVE_TAB', '当前活动标签不在标签表中');
    /* 与 shell.closeRightTabs 同口径：关闭活动标签右侧全部可关闭标签。 */
    return list.slice(at + 1).filter((tab) => tab.closable !== false);
  }
  return [];
}

/**
 * 创建前端桥：start() 连 SSE，handleEvent(cmd) 解析 → 调宿主 opener → postAck。
 * 依赖全部可注入（node --test 用假依赖断言调用参数与 ack 形状）。
 */
export function createWorkbenchOpenBridge(deps) {
  const d = deps || {};
  let source = null;
  let stopped = false;
  let lifecycleTarget = null;
  let windowId = String(typeof d.getWindowId === 'function' ? d.getWindowId() || '' : '');

  const currentWindowId = () => windowId
    || String(typeof d.getWindowId === 'function' ? d.getWindowId() || '' : '');

  function onPageHide() {
    /* b-1635：页面卸载/导航前关闭宿主 SSE，避免卸载后 EventSource 重连并留下中断日志。 */
    stop();
  }

  function bindLifecycle() {
    if (lifecycleTarget) return;
    const target = d.lifecycleTarget
      || (typeof window !== 'undefined' ? window : null);
    if (!target || typeof target.addEventListener !== 'function') return;
    target.addEventListener('pagehide', onPageHide);
    target.addEventListener('beforeunload', onPageHide);
    lifecycleTarget = target;
  }

  function unbindLifecycle() {
    if (!lifecycleTarget) return;
    const target = lifecycleTarget;
    lifecycleTarget = null;
    try {
      if (typeof target.removeEventListener === 'function') {
        target.removeEventListener('pagehide', onPageHide);
        target.removeEventListener('beforeunload', onPageHide);
      }
    } catch (_) {
      /* ignore */
    }
  }

  async function postAck(payload) {
    if (typeof d.postAck !== 'function') return;
    try {
      await d.postAck(payload);
    } catch (_) {
      /* ack 失败不抛出：服务端会按 E_APPLY_TIMEOUT 收尾 */
    }
  }

  function currentContext() {
    const state = typeof d.getState === 'function' ? (d.getState() || {}) : {};
    return {
      hasView: d.hasView,
      project: typeof d.getProject === 'function'
        ? (d.getProject() || '')
        : (state.project || ''),
      state,
    };
  }

  function tabDraftInfo(tab) {
    if (typeof d.getTabDraft !== 'function') return { dirty: false, reason: '' };
    try {
      const info = d.getTabDraft(tab);
      if (info && typeof info === 'object') {
        return { dirty: Boolean(info.dirty), reason: info.reason ? String(info.reason) : '' };
      }
      return { dirty: Boolean(info), reason: '' };
    } catch (_) {
      return { dirty: false, reason: '' };
    }
  }

  async function handleCloseEvent(cmd, commandId, win, context) {
    const plan = resolveClosePlan(cmd, { hasView: context.hasView, project: context.project });
    if (plan.error) {
      const payload = {
        command_id: commandId,
        window_id: win,
        status: 'error',
        error: { code: plan.error.code, message: plan.error.message },
      };
      await postAck(payload);
      return { plan, ack: payload };
    }
    try {
      const tabs = typeof d.getTabs === 'function' ? (d.getTabs() || []) : [];
      const active = typeof d.getActiveTab === 'function' ? d.getActiveTab() : null;
      if (plan.kind === 'reopen-tab') {
        if (typeof d.reopenClosedTab !== 'function') {
          throw closeError('E_REOPEN_FAILED', '界面不支持重新打开已关闭的标签');
        }
        if (typeof d.canReopen === 'function' && !d.canReopen()) {
          throw closeError('E_NO_CLOSED_TAB', '没有可重新打开的已关闭标签');
        }
        const entry = await d.reopenClosedTab();
        if (!entry) throw closeError('E_NO_CLOSED_TAB', '没有可重新打开的已关闭标签');
        const after = typeof d.getActiveTab === 'function' ? d.getActiveTab() : null;
        const sameAsActive = Boolean(after && after.view === entry.view
          && (after.key || null) === (entry.key || null));
        const reopened = {
          id: sameAsActive ? (after.id || null) : null,
          view: entry.view || null,
          key: entry.key || null,
          title: entry.title || (sameAsActive ? after.title : null) || null,
        };
        /* closed / reopened 放进 result.tab 载体，经共享 UiCommandHub 透传给 server。 */
        const payload = {
          command_id: commandId,
          window_id: win,
          status: 'ok',
          result: {
            action: 'reopened',
            tab: { ...tabSnapOrEmpty(after), reopened },
            switched_project: false,
            project: context.project || null,
          },
        };
        await postAck(payload);
        return { plan, ack: payload };
      }
      const targets = selectCloseTargets(plan, tabs, active);
      const blocked = [];
      for (const tab of targets) {
        const info = tabDraftInfo(tab);
        if (info.dirty) {
          blocked.push({
            id: tab.id || null,
            view: tab.view || null,
            key: tab.key || null,
            title: tab.title || null,
            reason: info.reason || '',
          });
        }
      }
      if (blocked.length && !plan.force) {
        const names = blocked.map((item) => item.title || item.view || item.id || '').join('、');
        throw closeError(
          'E_UNSAVED_DRAFT',
          `目标标签含未保存草稿或编辑中的内容，已拒绝关闭（${blocked.length} 个）：${names}；保存草稿后重试，或加 --force 强制关闭`,
          {
            hint: '保存草稿后重试，或显式 --force 丢弃草稿关闭（同 GUI 不保存关闭）',
            details: { blocked, mode: plan.mode },
          },
        );
      }
      const closed = targets.map(tabSnapStrict);
      if (plan.mode === 'others' && typeof d.closeOtherTabs === 'function') {
        await d.closeOtherTabs();
      } else if (plan.mode === 'right' && typeof d.closeRightTabs === 'function') {
        await d.closeRightTabs();
      } else if (typeof d.closeTab === 'function') {
        for (const tab of targets) await d.closeTab(tab.id);
      } else {
        throw closeError('E_CLOSE_FAILED', '界面不支持关闭标签');
      }
      const after = typeof d.getActiveTab === 'function' ? d.getActiveTab() : null;
      const payload = {
        command_id: commandId,
        window_id: win,
        status: 'ok',
        result: {
          action: 'closed',
          tab: { ...tabSnapOrEmpty(after), closed },
          switched_project: false,
          project: context.project || null,
        },
      };
      await postAck(payload);
      return { plan, ack: payload };
    } catch (err) {
      const fallback = plan.kind === 'reopen-tab' ? 'E_REOPEN_FAILED' : 'E_CLOSE_FAILED';
      const error = {
        code: errorCodeOf(err) || fallback,
        message: (err && err.message) ? String(err.message) : String(err || '关闭失败'),
      };
      if (err && err.hint) error.hint = String(err.hint);
      if (err && err.details && typeof err.details === 'object') error.details = err.details;
      const payload = {
        command_id: commandId,
        window_id: win,
        status: 'error',
        error,
      };
      await postAck(payload);
      return { plan, ack: payload };
    }
  }

  async function handleEvent(cmd) {
    const commandId = cmd && cmd.command_id ? String(cmd.command_id) : '';
    if (!commandId) return null;
    const win = currentWindowId();
    const context = currentContext();
    const action = cmd && cmd.action != null ? String(cmd.action).trim() : '';
    if (action && action !== 'open-tab') {
      return handleCloseEvent(cmd, commandId, win, context);
    }
    const plan = resolveOpenPlan(cmd, { hasView: context.hasView, project: context.project });
    if (plan.error) {
      const payload = {
        command_id: commandId,
        window_id: win,
        status: 'error',
        error: { code: plan.error.code, message: plan.error.message },
      };
      await postAck(payload);
      return { plan, ack: payload };
    }
    const state = context.state;
    try {
      const tabs = typeof d.getTabs === 'function' ? (d.getTabs() || []) : [];
      let exists = false;
      let action = 'opened';
      if (plan.kind === 'board') {
        const exps = Array.isArray(state.exps) ? state.exps : [];
        if (exps.length && !exps.some((item) => item && item.exp_id === plan.exp)) {
          const err = new Error(`实验不存在：${plan.exp}`);
          err.code = 'E_EXP_NOT_FOUND';
          throw err;
        }
        if (typeof d.hasPlate === 'function') {
          const known = await d.hasPlate(plan.exp, plan.plate);
          if (known === false) {
            const err = new Error(`板不存在：${plan.plate}`);
            err.code = 'E_PLATE_NOT_FOUND';
            throw err;
          }
        }
        exists = tabExists(tabs, 'board', null);
        action = actionFor(exists, plan.new);
        await d.openBoard(plan.exp, plan.plate, { forceNew: action !== 'switched' });
      } else if (plan.kind === 'run') {
        exists = tabExists(tabs, 'run', plan.runId);
        action = actionFor(exists, plan.new);
        await d.openRunTabById(plan.runId, {
          forceNew: action !== 'switched',
          title: plan.title || null,
        });
      } else if (plan.kind === 'records') {
        exists = tabExists(tabs, 'records', plan.key);
        action = actionFor(exists, plan.new);
        await d.openRecordTab(plan.recordId, {
          forceNew: action !== 'switched',
          title: plan.title || null,
        });
      } else if (plan.kind === 'analysis-result') {
        const result = await d.openAnalysisResultById(plan.analysisId, {
          forceNew: plan.new,
          title: plan.title || null,
        });
        if (result && result.action) action = String(result.action);
        exists = action === 'switched';
        if (result && result.key) plan.key = result.key;
      } else if (plan.kind === 'exp-view') {
        if (plan.exp && state.exp !== plan.exp) {
          const exps = Array.isArray(state.exps) ? state.exps : [];
          if (exps.length && !exps.some((item) => item && item.exp_id === plan.exp)) {
            const err = new Error(`实验不存在：${plan.exp}`);
            err.code = 'E_EXP_NOT_FOUND';
            throw err;
          }
          if (typeof d.activateExperiment === 'function') {
            await d.activateExperiment(plan.exp, null);
          }
        }
        exists = tabExists(tabs, plan.view, plan.key);
        action = actionFor(exists, plan.new);
        d.activateView(plan.view, {
          forceNew: action !== 'switched',
          key: plan.key,
          title: plan.title || undefined,
        });
      } else {
        exists = tabExists(tabs, plan.view, plan.key);
        action = actionFor(exists, plan.new);
        d.activateView(plan.view, {
          forceNew: action !== 'switched',
          key: plan.key,
          title: plan.title || undefined,
        });
      }
      const active = typeof d.getActiveTab === 'function' ? d.getActiveTab() : null;
      const payload = {
        command_id: commandId,
        window_id: win,
        status: 'ok',
        result: {
          action,
          tab: tabSnapshot(active, plan),
          switched_project: false,
          project: context.project || null,
        },
      };
      await postAck(payload);
      return { plan, ack: payload };
    } catch (err) {
      const payload = {
        command_id: commandId,
        window_id: win,
        status: 'error',
        error: {
          code: errorCodeOf(err) || 'E_OPEN_FAILED',
          message: (err && err.message) ? String(err.message) : String(err || '打开失败'),
        },
      };
      await postAck(payload);
      return { plan, ack: payload };
    }
  }

  function start() {
    if (stopped || source) return false;
    const Ctor = d.EventSourceCtor
      || (typeof EventSource !== 'undefined' ? EventSource : null);
    if (!Ctor) return false;
    const token = typeof d.getToken === 'function' ? String(d.getToken() || '') : '';
    if (!token) return false;
    const base = typeof d.getEventUrl === 'function' ? d.getEventUrl() : '/api/ui/events';
    const params = new URLSearchParams();
    params.set('token', token);
    if (windowId) params.set('window_id', windowId);
    const url = `${base}?${params.toString()}`;
    source = new Ctor(url);
    bindLifecycle();
    source.addEventListener('hello', (event) => {
      try {
        const data = JSON.parse((event && event.data) || '{}');
        if (data && data.window_id && !windowId) windowId = String(data.window_id);
      } catch (_) {
        /* ignore malformed hello */
      }
    });
    source.addEventListener('open-tab', (event) => {
      let cmd = null;
      try {
        cmd = JSON.parse((event && event.data) || '{}');
      } catch (_) {
        return;
      }
      if (cmd && typeof cmd === 'object') handleEvent(cmd);
    });
    return true;
  }

  function stop() {
    stopped = true;
    unbindLifecycle();
    if (source) {
      try {
        source.close();
      } catch (_) {
        /* ignore */
      }
      source = null;
    }
  }

  return {
    start,
    stop,
    handleEvent,
    getSource: () => source,
    getWindowId: currentWindowId,
  };
}

export default {
  VIEW_PARAMS,
  OPENABLE_VIEWS,
  CLOSE_MODES,
  normalizeProjectPath,
  errorCodeOf,
  resolveOpenPlan,
  resolveClosePlan,
  resolveCommandPlan,
  tabExists,
  forceNewFor,
  actionFor,
  readWorkbenchToken,
  createWorkbenchOpenBridge,
};
