/* b-1234：板编辑器输入草稿采集（ui-inspector state.drafts.board）。
 *
 * 只读当前板视图 / 打开中的逐位编辑弹窗 / 复制别名浮层里的实际输入控件：
 *   #group-name（组别前缀）、#group-bio、#group-tech、#copy-alias-input、
 *   逐位统一编辑 #group-info-segments .segment-input（含只读位）。
 * 不在板视图且没有相关弹层时返回 null（不采集、不报错）；任何 DOM 异常也不拖垮状态读取。
 * 纯函数式读取 DOM，不 import app/shell，便于 node 单测与宿主 provider 复用。
 */

function hasClass(el, name) {
  return Boolean(el && el.classList && typeof el.classList.contains === 'function'
    && el.classList.contains(name));
}

/** 当前是否有板编辑器输入需要采集：板视图激活、逐位编辑弹窗打开或复制别名浮层显示。 */
export function boardDraftActive(doc) {
  if (!doc || typeof doc.getElementById !== 'function') return false;
  const view = doc.getElementById('view-board');
  const dialog = doc.getElementById('group-info-dialog');
  const panel = doc.getElementById('copy-alias-panel');
  return Boolean(
    hasClass(view, 'active')
      || (dialog && dialog.open === true)
      || (panel && panel.hidden === false),
  );
}

/** 读取板编辑器输入草稿；无对应控件 / 非板视图返回 null。结果只含普通 JSON 值。 */
export function collectBoardDraft(doc) {
  try {
    if (!boardDraftActive(doc)) return null;
    const readValue = (id) => {
      const el = doc.getElementById(id);
      return el && typeof el.value === 'string' ? el.value : null;
    };
    const segmentInputs = [];
    if (typeof doc.querySelectorAll === 'function') {
      const inputs = doc.querySelectorAll('#group-info-segments .segment-input');
      Array.from(inputs || []).forEach((input) => {
        const raw = input && input.dataset ? input.dataset.segmentIndex : null;
        const index = Number(raw);
        if (!Number.isInteger(index)) return;
        segmentInputs.push({
          index,
          value: String(input.value == null ? '' : input.value),
          readOnly: Boolean(input.readOnly),
        });
      });
    }
    segmentInputs.sort((a, b) => a.index - b.index);
    return {
      groupName: readValue('group-name'),
      groupBio: readValue('group-bio'),
      groupTech: readValue('group-tech'),
      copyAlias: readValue('copy-alias-input'),
      segmentInputs,
    };
  } catch (_) {
    return null;
  }
}
