/* 选区纯函数：无 DOM、无副作用，供 app.js 绑定与 node --test 断言。
 * 手势语义见 docs/architecture/16_界面验收清单.md 与 b-375 selection_semantics。 */

export const ROWS = 'ABCDEFGH';
export const COLS = 12;

export function parseWell(well) {
  if (typeof well !== 'string') return null;
  const match = /^([A-H])(1[0-2]|[1-9])$/.exec(well);
  if (!match) return null;
  return { row: ROWS.indexOf(match[1]), col: Number(match[2]) - 1 };
}

export function wellName(row, col) {
  if (!Number.isInteger(row) || !Number.isInteger(col)) return null;
  if (row < 0 || row >= ROWS.length || col < 0 || col >= COLS) return null;
  return `${ROWS[row]}${col + 1}`;
}

export function sortWells(wells) {
  const unique = Array.from(new Set(wells)).filter((well) => parseWell(well) !== null);
  return unique.sort((a, b) => {
    const pa = parseWell(a);
    const pb = parseWell(b);
    return pa.row - pb.row || pa.col - pb.col;
  });
}

/** 两孔的行列闭区间矩形（含端点），按行优先排序。任一孔非法 → 空数组。 */
export function rectWells(a, b) {
  const start = parseWell(a);
  const end = parseWell(b);
  if (!start || !end) return [];
  const wells = [];
  for (let row = Math.min(start.row, end.row); row <= Math.max(start.row, end.row); row += 1) {
    for (let col = Math.min(start.col, end.col); col <= Math.max(start.col, end.col); col += 1) {
      wells.push(wellName(row, col));
    }
  }
  return wells;
}

/** Shift+单击的扩选范围：锚点到目标孔的矩形。 */
export function rangeWells(anchor, target) {
  return rectWells(anchor, target);
}

/** 点行头 / 列头：整行或整列（index 从 0 起）。 */
export function headerWells(axis, index) {
  const i = Number(index);
  if (!Number.isInteger(i)) return [];
  if (axis === 'row') {
    if (i < 0 || i >= ROWS.length) return [];
    return Array.from({ length: COLS }, (_, col) => wellName(i, col));
  }
  if (axis === 'column') {
    if (i < 0 || i >= COLS) return [];
    return Array.from({ length: ROWS.length }, (_, row) => wellName(row, i));
  }
  return [];
}

/** Ctrl+单击：翻转单个孔，返回新 Set。 */
export function toggleWell(selection, well) {
  const next = new Set(selection || []);
  if (parseWell(well) === null) return next;
  if (next.has(well)) next.delete(well);
  else next.add(well);
  return next;
}

/** 合并模式：replace（替换）/ union（并入）/ toggle（逐孔翻转）。返回新 Set。 */
export function mergeSelection(current, incoming, mode = 'replace') {
  const base = new Set(current || []);
  const wells = sortWells(incoming || []);
  if (mode === 'replace') return new Set(wells);
  if (mode === 'union') {
    wells.forEach((well) => base.add(well));
    return base;
  }
  if (mode === 'toggle') {
    wells.forEach((well) => {
      if (base.has(well)) base.delete(well);
      else base.add(well);
    });
    return base;
  }
  throw new Error(`未知合并模式：${mode}`);
}

export function selectionCount(selection) {
  return selection ? selection.size : 0;
}

/** Ctrl / Cmd 归一（b-954）：Mac 的 Cmd 走 ``metaKey``，与 Ctrl 落同一分支。
 *  手势判定只认这个结果（调用方把它存进 ``drag.ctrl``），不再判断平台。 */
export function ctrlLike(event) {
  return Boolean(event && (event.ctrlKey || event.metaKey));
}

/** Delete / Backspace 的批量删除目标（b-954）：
 *  - 两层组（``bio`` 与 ``tech`` 均有值，即板视图的 ``two_level``）被**部分选中**时，
 *    扩成该组全部成员再删——两层组少一个孔就凑不齐 bio×tech，整批会被校验拒绝；
 *  - 单层 / 旧式组仍只删选中的孔；未相交的组不受影响。
 *  返回排序去重后的孔数组；无交集时原样返回选区。 */
export function deleteTargetWells(groups, selection) {
  const selected = selection instanceof Set ? selection : new Set(selection || []);
  const target = new Set(selected);
  (groups || []).forEach((group) => {
    if (!group) return;
    const twoLevel =
      group.two_level === true ||
      (group.bio != null &&
        group.tech != null &&
        Number(group.bio) > 0 &&
        Number(group.tech) > 0);
    if (!twoLevel) return;
    const members = Array.isArray(group.members) ? group.members : [];
    if (!members.some((well) => selected.has(well))) return;
    members.forEach((well) => target.add(well));
  });
  return sortWells(Array.from(target));
}

/** 锚点规则：单击 / Ctrl 单击 / 拖拽终点更新锚点；Shift 单击保留原锚点。 */
export function nextAnchor(previous, kind, well = null) {
  if (kind === 'clear') return null;
  if (kind === 'shift') return previous || well || null;
  return well || null;
}

/* ---------------- 逐位统一编辑（b-944） ----------------
 * 选区里的组参与逐位比较：空白孔忽略；旧单层组（无 alias / 无前缀位）排除。
 * 所有函数无 DOM、无副作用，供 app.js 与 node --test 共用。 */

/** 组别前缀按 ``-`` 拆位；空串 → []。 */
export function splitAlias(alias) {
  const text = String(alias == null ? '' : alias).trim();
  return text ? text.split('-') : [];
}

/** 选区 → 逐位编辑计划。
 *
 * ``groups`` 用 ``/api/board`` 的组字典（带 ``alias`` / ``prefix_segments`` / ``members``）。
 * 返回 ``{participants, excluded, digits}``：
 * - ``participants``：与选区有交集、且有前缀位的组（按 group.id 去重）；
 * - ``excluded``：与选区有交集、但没有前缀位的旧单层组；
 * - ``digits``：``[{index, uniform, value, values}]``，位数取参与组的最长前缀（不硬编码 3）。
 *   空白孔不属于任何组，天然不进任何一个列表。
 */
export function segmentEditPlan(groups, selection) {
  const selected = selection instanceof Set ? selection : new Set(selection || []);
  const seen = new Set();
  const participants = [];
  const excluded = [];
  (groups || []).forEach((group) => {
    if (!group || seen.has(group.id)) return;
    const members = Array.isArray(group.members) ? group.members : [];
    if (!members.some((well) => selected.has(well))) return;
    seen.add(group.id);
    const alias = group.alias == null ? '' : String(group.alias);
    const segments =
      Array.isArray(group.prefix_segments) && group.prefix_segments.length
        ? group.prefix_segments.slice()
        : splitAlias(alias);
    if (!segments.length) {
      excluded.push({ id: group.id, name: group.name || alias || group.id });
      return;
    }
    participants.push({ id: group.id, name: group.name || alias, alias, members: members.slice(), segments });
  });

  const count = participants.reduce((max, item) => Math.max(max, item.segments.length), 0);
  const digits = [];
  for (let index = 0; index < count; index += 1) {
    const values = participants.map((item) =>
      index < item.segments.length ? item.segments[index] : null,
    );
    const uniform =
      values.length > 0 && values.every((value) => value !== null && value === values[0]);
    digits.push({
      index,
      uniform,
      value: uniform ? values[0] : '',
      values: Array.from(new Set(values.filter((value) => value !== null))),
    });
  }
  return { participants, excluded, digits };
}

/** 按位改动 → 每组新别名。``edits`` 形如 ``{0: 'C', 2: '2'}``；
 *  没被改的位（尤其不一致只读位）保留各组自己的原值。 */
export function applySegmentEdits(plan, edits) {
  const changes = edits || {};
  return (plan && plan.participants ? plan.participants : []).map((item) => {
    const segments = item.segments.slice();
    Object.keys(changes).forEach((key) => {
      const index = Number(key);
      if (Number.isInteger(index) && index >= 0 && index < segments.length) {
        segments[index] = String(changes[key]);
      }
    });
    return { id: item.id, alias: segments.join('-'), members: item.members.slice() };
  });
}

/** 批量改名的增量重名预判（与后端 ``duplicate_alias_regressions`` 同口径）：
 *  ``updates`` 是 ``[{id, alias}]``，其余组按现别名参与计数；
 *  只有某别名的组数**变多**且 >1 才返回 ``{alias, before, after}``，否则 null。 */
export function batchAliasRegression(groups, updates) {
  const next = new Map(
    (updates || []).map((item) => [item.id, String(item.alias == null ? '' : item.alias).trim()]),
  );
  const before = new Map();
  const after = new Map();
  (groups || []).forEach((group) => {
    const oldAlias = String(group.alias == null ? group.name || '' : group.alias).trim();
    const newAlias = next.has(group.id) ? next.get(group.id) : oldAlias;
    if (oldAlias) before.set(oldAlias, (before.get(oldAlias) || 0) + 1);
    if (newAlias) after.set(newAlias, (after.get(newAlias) || 0) + 1);
  });
  for (const [alias, count] of after) {
    const previous = before.get(alias) || 0;
    if (count > 1 && count > previous) return { alias, before: previous, after: count };
  }
  return null;
}
