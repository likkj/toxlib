/* b-1671：GUI 关闭标签前的草稿确认 —— 纯逻辑（不碰 DOM / 不 import 宿主模块）。
 *
 * 分层：shell.js 的底层 closeTab / closeOtherTabs / closeRightTabs 保持同步立即关闭，
 * CLI `ui close` 桥接继续直接调用它们；GUI 人工入口（×、Ctrl+W/tab-close、其他选项
 * 菜单、tabHeaderContext.actions、记录表单「关闭标签」）先经 planTabClose() 计算目标
 * 草稿与可保存性，有脏标签时用 createTabCloseGuard() 驱动确认弹窗的三条路径：
 *   - 取消：零副作用；
 *   - 不保存关闭：cleanup(plan) → close(plan)；
 *   - 保存并关闭：await save(kind, plan)，成功才 cleanup → close，失败保持标签。
 *
 * node 单测：tests/ui/tab_close_confirm.test.mjs。
 */

/** 能程序化「保存并关闭」的标签种类（活动 records 表单 / project / design）。 */
export const SAVABLE_TAB_CLOSE_KINDS = Object.freeze(['records', 'project', 'design']);

/** 不可保存标签的弹窗原因文案 key（messages.json）。 */
export const UNSAVABLE_REASON_KEYS = Object.freeze({
  records: 'shell.tab_close.reason.records_background',
  records_background: 'shell.tab_close.reason.records_background',
  analysis: 'shell.tab_close.reason.analysis',
  board: 'shell.tab_close.reason.board',
  generic: 'shell.tab_close.reason.generic',
});

function unsavableReasonKey(tab) {
  const view = tab && tab.view ? String(tab.view) : '';
  if (view === 'records') return UNSAVABLE_REASON_KEYS.records_background;
  if (view === 'analysis') return UNSAVABLE_REASON_KEYS.analysis;
  if (view === 'board') return UNSAVABLE_REASON_KEYS.board;
  return UNSAVABLE_REASON_KEYS.generic;
}

/**
 * 计算一次关闭请求的计划。
 * @param {Array<{id:string, view:string, key?:string, title?:string}>} targets 待关闭标签
 * @param {{getDraft?: (tab)=> ({dirty:boolean, reason?:string, kind?:string}),
 *          canSave?: (tab)=> string}} opts
 *   canSave 返回 'records' | 'project' | 'design' 表示该标签可保存，'' 表示不可保存。
 * @returns {object} plan：
 *   action: 'close'（无脏标签，直接底层关闭）| 'confirm'（弹确认弹窗）
 *   targets / dirty[{id, view, title, reason, kind, saveKind, reasonKey}]
 *   single: 是否单标签关闭；savable: 单标签且可保存；saveKind
 *   reasonKey: 单标签不可保存时展示的原因文案 key
 *   counts: {total, dirty}；dirtyTitles: 脏标签标题列表
 *   buttons: ['save','discard','cancel'] 或 ['discard','cancel']
 */
export function planTabClose(targets, opts) {
  const list = Array.isArray(targets) ? targets.filter(Boolean) : [];
  const getDraft = opts && typeof opts.getDraft === 'function' ? opts.getDraft : null;
  const canSave = opts && typeof opts.canSave === 'function' ? opts.canSave : null;
  const dirty = [];
  list.forEach((tab) => {
    let draft = null;
    if (getDraft) {
      try {
        draft = getDraft(tab);
      } catch (_) {
        draft = null;
      }
    }
    if (!draft || !draft.dirty) return;
    let saveKind = '';
    if (canSave) {
      try {
        saveKind = String(canSave(tab) || '');
      } catch (_) {
        saveKind = '';
      }
    }
    if (saveKind && !SAVABLE_TAB_CLOSE_KINDS.includes(saveKind)) saveKind = '';
    dirty.push({
      id: tab.id || '',
      view: tab.view || '',
      title: String(tab.title || tab.id || ''),
      reason: String(draft.reason || ''),
      kind: String(draft.kind || ''),
      saveKind,
      reasonKey: saveKind ? '' : unsavableReasonKey(tab),
    });
  });
  const counts = { total: list.length, dirty: dirty.length };
  if (!dirty.length) {
    return {
      action: 'close',
      targets: list,
      dirty: [],
      single: list.length === 1,
      savable: false,
      saveKind: '',
      reasonKey: '',
      counts,
      dirtyTitles: [],
      buttons: [],
    };
  }
  const single = list.length === 1;
  const saveKind = single && dirty.length === 1 ? dirty[0].saveKind : '';
  return {
    action: 'confirm',
    targets: list,
    dirty,
    single,
    savable: Boolean(saveKind),
    saveKind,
    reasonKey: single && !saveKind ? dirty[0].reasonKey : '',
    counts,
    dirtyTitles: dirty.map((item) => item.title),
    buttons: saveKind ? ['save', 'discard', 'cancel'] : ['discard', 'cancel'],
  };
}

/**
 * b-1674：本次关闭里真正被确认丢弃草稿的标签——只取 plan.dirty 点名的目标。
 * 干净目标（如 records 概览 key=null）不参与任何 cleanup，避免误清未关闭标签的状态。
 */
export function dirtyCloseTargets(plan) {
  if (!plan || !Array.isArray(plan.targets) || !Array.isArray(plan.dirty)) return [];
  const ids = new Set();
  plan.dirty.forEach((item) => {
    if (item && item.id) ids.add(item.id);
  });
  if (!ids.size) return [];
  return plan.targets.filter((tab) => tab && ids.has(tab.id));
}

/**
 * b-1674：记录标签「不保存关闭」时该删哪些 tabCache 键、要不要收起已载入的表单。
 * 空 key 不再等价于活动表单：
 *   - key 非空且等于当前已载入表单的 formTabKey（state.tabKey）→ 收起表单并清该 key；
 *   - 显式 active（关闭的是当前活动记录标签）→ 收起表单（含新建未保存记录表单 key 为空/False 的合法情形）；
 *   - 其它情况只按 key 删 tabCache 快照；空 key 且非 active → 零副作用。
 * @param {string} tabKey 被关闭记录标签的 key（可为空）
 * @param {{active?: boolean}} [opts] active=该标签是当前活动标签（由调用方按 tab 身份判定）
 * @param {{formOpen?: boolean, tabKey?: string}} [current] 记录模块当前表单状态
 * @returns {{deleteKeys: string[], closeForm: boolean}}
 */
export function planRecordDraftDiscard(tabKey, opts, current) {
  const key = String(tabKey || '');
  const active = Boolean(opts && opts.active);
  const formOpen = Boolean(current && current.formOpen);
  const formKey = String((current && current.tabKey) || '');
  const deleteKeys = [];
  if (key && !deleteKeys.includes(key)) deleteKeys.push(key);
  let closeForm = false;
  if (formOpen && (active || (key && formKey === key))) {
    closeForm = true;
    if (formKey && !deleteKeys.includes(formKey)) deleteKeys.push(formKey);
  }
  return { deleteKeys, closeForm };
}

/**
 * 确认弹窗状态机。
 * @param {{save?: (kind:string, plan:object)=>Promise<boolean>|boolean,
 *          cleanup?: (plan:object)=>void,
 *          close?: (plan:object)=>void}} handlers
 *   save：执行对应页的保存（可 await），返回是否成功；
 *   cleanup：GUI 路径清理草稿状态（records 清 tabCache/表单态、design 清定时器与 queued）；
 *   close：调用底层立即关闭函数。
 */
export function createTabCloseGuard(handlers) {
  const save = handlers && typeof handlers.save === 'function' ? handlers.save : null;
  const cleanup = handlers && typeof handlers.cleanup === 'function' ? handlers.cleanup : null;
  const close = handlers && typeof handlers.close === 'function' ? handlers.close : null;
  const state = { phase: 'idle', plan: null };

  function finish(plan) {
    state.phase = 'idle';
    state.plan = null;
    if (cleanup) cleanup(plan);
    if (close) close(plan);
  }

  return {
    get phase() { return state.phase; },
    get plan() { return state.plan; },
    /** 弹窗开着或保存中：GUI 关闭入口必须忽略二次触发（不叠层）。 */
    isOpen() { return state.phase !== 'idle'; },
    isSaving() { return state.phase === 'saving'; },
    /** 开始确认；已有弹窗打开 / 保存中返回 false（忽略二次触发）。 */
    request(plan) {
      if (state.phase !== 'idle') return false;
      if (!plan || plan.action !== 'confirm' || !Array.isArray(plan.dirty) || !plan.dirty.length) {
        return false;
      }
      state.phase = 'asking';
      state.plan = plan;
      return true;
    },
    /** 取消：零副作用（不 cleanup、不 close）。保存中忽略。 */
    cancel() {
      if (state.phase !== 'asking') return false;
      state.phase = 'idle';
      state.plan = null;
      return true;
    },
    /** 不保存关闭：cleanup → close。保存中忽略。 */
    discard() {
      if (state.phase !== 'asking') return false;
      finish(state.plan);
      return true;
    },
    /** 保存并关闭：仅单标签可保存；保存成功才 cleanup → close，失败保持标签并回到 idle。 */
    async saveAndClose() {
      if (state.phase !== 'asking') return false;
      const plan = state.plan;
      if (!plan || !plan.savable || !save) return false;
      state.phase = 'saving';
      let ok = false;
      try {
        ok = Boolean(await save(plan.saveKind, plan));
      } catch (_) {
        ok = false;
      }
      if (!ok) {
        state.phase = 'idle';
        state.plan = null;
        return false;
      }
      finish(plan);
      return true;
    },
  };
}
