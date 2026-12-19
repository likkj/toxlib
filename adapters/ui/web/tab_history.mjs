/* 标签页导航历史纯函数（b-1203）。
 *
 * 语义（用户拍板「历史只记被覆盖」）：
 *   - 只记被覆盖：仅当 openTab 走 replace（覆盖当前活动标签）时，把被覆盖的旧标签快照
 *     压入 back；forceNew（Ctrl+左键 / 中键 / Ctrl+T / 拖动）与 switch、点击标签切换
 *     都不入 back。
 *   - 任何新导航（replace / new / switch / 点击标签 / 关闭 / 重开）清空 forward；
 *     back / forward 自身保留对侧栈。
 *   - back：back 弹出目标 → 把当前活动标签快照压入 forward → 恢复目标（宿主恢复时
 *     抑制再次入栈）；forward 对称。
 *   - closed 栈独立维护，仅用于「重新打开关闭的标签页」；关闭任意 closable 标签入
 *     closed，reopen 弹出并恢复，不参与 back / forward。
 *   - 快照只存 { view, key, title, exp, plate, analysisId }，不含 tab id 与一次性
 *     recordKind；未注册视图（canRestore 返回 false）在弹出时直接丢弃。
 *   - 三栈均以 limit（默认 50）封顶，超出丢弃最旧条目；仅内存不持久化。
 *
 * 本文件纯数据 / 纯函数，不碰 DOM，可被 node --test 直接 import。
 */

export const TAB_HISTORY_LIMIT = 50;

export function createTabHistory(limit = TAB_HISTORY_LIMIT) {
  const size = Number.isFinite(limit) && limit > 0 ? Math.floor(limit) : TAB_HISTORY_LIMIT;
  return { back: [], forward: [], closed: [], limit: size };
}

function pushLimited(stack, entry, limit) {
  stack.push(entry);
  while (stack.length > limit) stack.shift();
}

/** 标签 → 历史快照（不含 id 与一次性 recordKind）。 */
export function snapshotTab(tab) {
  if (!tab || typeof tab !== 'object' || !tab.view) return null;
  return {
    view: String(tab.view),
    key: tab.key || null,
    title: typeof tab.title === 'string' ? tab.title : '',
    exp: tab.exp || null,
    plate: tab.plate || null,
    analysisId: tab.analysisId || null,
  };
}

/**
 * 两个快照是否指向同一标签身份：view + key；板视图额外比较 exp / plate
 * （板标签 key 恒为 null，仅按 view + key 会把不同板误当同一标签）。
 */
export function sameEntry(a, b) {
  if (!a || !b) return false;
  if (String(a.view || '') !== String(b.view || '')) return false;
  if ((a.key || null) !== (b.key || null)) return false;
  if (String(a.view || '') === 'board') {
    return (a.exp || null) === (b.exp || null) && (a.plate || null) === (b.plate || null);
  }
  return true;
}

export function clearForward(history) {
  if (!history) return;
  history.forward.length = 0;
}

/** openTab 走 replace：记录被覆盖的旧标签并清空 forward。 */
export function recordReplace(history, overwrittenTab) {
  if (!history) return null;
  const entry = snapshotTab(overwrittenTab);
  if (entry) pushLimited(history.back, entry, history.limit);
  clearForward(history);
  return entry;
}

/** 非 replace 的新导航（new / switch / 点击标签）：只清空 forward，不入 back。 */
export function recordNavigation(history) {
  if (!history) return;
  clearForward(history);
}

/** 关闭可关闭标签：进入独立的 closed 栈并清空 forward。 */
export function recordClosed(history, tab) {
  if (!history || !tab || tab.closable === false) return null;
  const entry = snapshotTab(tab);
  if (entry) pushLimited(history.closed, entry, history.limit);
  clearForward(history);
  return entry;
}

function popRestorable(stack, canRestore) {
  while (stack.length) {
    const entry = stack.pop();
    if (typeof canRestore !== 'function' || canRestore(entry)) return entry;
  }
  return null;
}

/** 返回上一标签页：弹出最近一个可恢复条目，并把当前标签压入 forward。 */
export function stepBack(history, currentTab, options = {}) {
  if (!history) return null;
  const entry = popRestorable(history.back, options && options.canRestore);
  if (!entry) return null;
  const current = snapshotTab(currentTab);
  if (current) pushLimited(history.forward, current, history.limit);
  return entry;
}

/** 前进到下一标签页：对称于 stepBack。 */
export function stepForward(history, currentTab, options = {}) {
  if (!history) return null;
  const entry = popRestorable(history.forward, options && options.canRestore);
  if (!entry) return null;
  const current = snapshotTab(currentTab);
  if (current) pushLimited(history.back, current, history.limit);
  return entry;
}

/** 重新打开关闭的标签页：弹出最近一个可恢复的已关闭条目并清空 forward。 */
export function reopenClosed(history, options = {}) {
  if (!history) return null;
  const entry = popRestorable(history.closed, options && options.canRestore);
  if (!entry) return null;
  clearForward(history);
  return entry;
}

/** 项目切换 / 欢迎页 / 关闭项目时清空全部历史。 */
export function resetHistory(history) {
  if (!history) return;
  history.back.length = 0;
  history.forward.length = 0;
  history.closed.length = 0;
}

export function canBack(history) {
  return Boolean(history && history.back.length > 0);
}

export function canForward(history) {
  return Boolean(history && history.forward.length > 0);
}

export function canReopen(history) {
  return Boolean(history && history.closed.length > 0);
}

export function historyDepth(history) {
  return {
    back: history ? history.back.length : 0,
    forward: history ? history.forward.length : 0,
    closed: history ? history.closed.length : 0,
  };
}
