/* ui-inspector 草稿写回响应桥（b-1452）。
 *
 * report 响应里按 window_id 捎带 pending_apply 命令：
 *   - 每条未见过的 command_id 派发宿主 DOM 事件 toxlib:records-draft-apply（detail 同步
 *     回填 response）；records.js 监听后校验并写入当前打开的表单（只填不保存）；
 *   - 把 detail.response 归一成 ack，经 POST /api/plugin-action
 *     ui-inspector.draft.ack 回传给阻塞等待的 apply 调用；
 *   - 同一 command_id 只处理一次（防重复派发 / 重复 ack）。
 * 纯逻辑、不依赖宿主模块，node --test 可直接 import。
 */

export const DRAFT_APPLY_EVENT = 'toxlib:records-draft-apply';
export const MAX_SEEN_COMMANDS = 128;

export function normalizeAck(response, commandId, windowId) {
  const base = {
    command_id: String(commandId || ''),
    window_id: typeof windowId === 'string' ? windowId : '',
  };
  if (!response || typeof response !== 'object') {
    return {
      ...base,
      ok: false,
      applied: false,
      code: 'E_FORM_NOT_OPEN',
      message: '界面没有处理这次草稿写回',
    };
  }
  if (response.ok === true) {
    const ack = { ...base, ok: true, applied: response.applied !== false };
    if (response.window_id) ack.window_id = String(response.window_id);
    if (response.editing_id === null || typeof response.editing_id === 'string') {
      ack.editing_id = response.editing_id;
    }
    if (Array.isArray(response.changed)) {
      ack.changed = response.changed.map((item) => String(item));
    }
    return ack;
  }
  const details = response.details && typeof response.details === 'object' && !Array.isArray(response.details)
    ? response.details
    : {};
  return {
    ...base,
    ok: false,
    applied: false,
    code: typeof response.code === 'string' && response.code ? response.code : 'E_PATCH_INVALID',
    message: typeof response.message === 'string' ? response.message : '',
    details,
  };
}

export function createDraftBridge(options = {}) {
  const {
    dispatchDetail = () => {},
    postAck = null,
    seenLimit = MAX_SEEN_COMMANDS,
  } = options;
  const seen = new Set();

  function remember(commandId) {
    if (seen.size >= seenLimit) {
      const oldest = seen.values().next().value;
      if (oldest !== undefined) seen.delete(oldest);
    }
    seen.add(commandId);
  }

  async function handleReportResponse(response) {
    const data = response && response.data ? response.data : null;
    const pending = data && Array.isArray(data.pending_apply) ? data.pending_apply : [];
    if (!pending.length) return [];
    const acks = [];
    for (const command of pending) {
      if (!command || typeof command !== 'object') continue;
      const commandId = typeof command.command_id === 'string' ? command.command_id : '';
      if (!commandId || seen.has(commandId)) continue;
      remember(commandId);
      const detail = {
        command_id: commandId,
        window_id: typeof data.window_id === 'string' ? data.window_id : '',
        patch: command.patch,
        base: command.base,
        expected: command.expected,
        response: null,
      };
      try {
        dispatchDetail(detail);
      } catch (_) {
        /* 宿主监听抛错时不阻断后续命令；response 为空会按 E_FORM_NOT_OPEN 回传。 */
      }
      acks.push(normalizeAck(detail.response, commandId, detail.window_id));
    }
    for (const ack of acks) {
      if (typeof postAck !== 'function') break;
      try {
        await postAck(ack);
      } catch (_) {
        /* ack 失败时后台 apply 会按 wait_ms 超时反馈。 */
      }
    }
    return acks;
  }

  return { handleReportResponse, seen };
}
