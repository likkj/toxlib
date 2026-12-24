/* agent-panel 上下文关联与本地 slash 命令（1.6.0 / b-1280）。
 *
 * 本模块不依赖 DOM / 宿主 /plugin_api.mjs，可离线导入。
 * 只从宿主 getUiState() 快照按白名单派生 linkedContext：
 *   - 绝不读取 drafts/editing/dialogs/overlays/window/tree.filter/layout/shell/board/**；
 *   - 上限：compact JSON UTF-8 ≤ 4096 字节、字符串 ≤512、wells ≤96（单项≤32）、
 *     analysis.activeTableSelection ≤64（单项≤128）；超限裁剪并标 truncated。
 * 所有动态文本只作为纯数据返回，由调用方用 textContent 写入 DOM。
 */

export const LINKED_CONTEXT_SCHEMA_VERSION = 1;
export const LINKED_CONTEXT_MAX_BYTES = 4096;
export const LINKED_CONTEXT_MAX_STRING = 512;
export const LINKED_CONTEXT_MAX_WELLS = 96;
export const LINKED_CONTEXT_MAX_WELL_LEN = 32;
export const LINKED_CONTEXT_MAX_ANALYSIS_ITEMS = 64;
export const LINKED_CONTEXT_MAX_ANALYSIS_ITEM_LEN = 128;
export const LINKED_CONTEXT_MAX_PHOTOS = 16;
export const LINKED_CONTEXT_MAX_ASSETS = 32;

const TAB_KEYS = ['id', 'title', 'view', 'key', 'exp', 'plate', 'recordKind', 'analysisId'];
const TOP_KEYS = ['project', 'view', 'tab', 'exp', 'plate', 'selection', 'analysis', 'records', 'assets', 'quote'];
const BASE_TAB_KEYS = ['id', 'title', 'view', 'key'];

/** b-1303：严格按当前视图白名单派生 linkedContext（禁止全局 snapshot.exp/plate 回退泄漏）。 */
export const VIEW_LINKED_CONTEXT_POLICY = (() => {
  const base = { exp: false, plate: false, selection: false, analysis: false, records: false, tabKeys: BASE_TAB_KEYS };
  const experimental = {
    exp: true, plate: false, selection: false, analysis: false, records: false,
    tabKeys: [...BASE_TAB_KEYS, 'exp'],
  };
  return {
    default: base,
    overview: base,
    design: base,
    board: {
      exp: true, plate: true, selection: true, analysis: false, records: false,
      tabKeys: [...BASE_TAB_KEYS, 'exp', 'plate'],
    },
    analysis: {
      exp: true, plate: false, selection: false, analysis: true, records: false,
      tabKeys: [...BASE_TAB_KEYS, 'exp', 'analysisId'],
    },
    'analysis-result': {
      exp: true, plate: false, selection: false, analysis: true, records: false,
      tabKeys: [...BASE_TAB_KEYS, 'exp', 'analysisId'],
    },
    records: {
      exp: true, plate: false, selection: false, analysis: false, records: true,
      tabKeys: [...BASE_TAB_KEYS, 'exp', 'recordKind'],
    },
    run: experimental,
    qpcr: experimental,
    rna: experimental,
    acute: experimental,
    exposure: experimental,
    'exposure-convert': experimental,
    'exposure-reference': experimental,
    'exposure-register': experimental,
    solution: experimental,
    reagent: experimental,
    reagents: experimental,
  };
})();

/** 取视图策略；未知视图回落到 default（不带 exp/plate/selection/analysis/records）。 */
export function linkedContextPolicyFor(viewId) {
  const key = typeof viewId === 'string' ? viewId.trim() : '';
  if (key && Object.prototype.hasOwnProperty.call(VIEW_LINKED_CONTEXT_POLICY, key)) {
    return VIEW_LINKED_CONTEXT_POLICY[key];
  }
  return VIEW_LINKED_CONTEXT_POLICY.default;
}

function cleanText(value, limit = LINKED_CONTEXT_MAX_STRING) {
  if (typeof value !== 'string') return '';
  const normalized = value.replace(/[\x00-\x1f\x7f]+/g, ' ').replace(/^[ \t]+|[ \t]+$/g, '');
  if (!normalized) return '';
  const chars = Array.from(normalized);
  return chars.length > limit ? chars.slice(0, limit).join('') : normalized;
}

function cleanStringList(value, maxItems, maxItemLen) {
  if (!Array.isArray(value)) return { items: [], truncated: false };
  const items = [];
  let truncated = false;
  for (let i = 0; i < value.length; i += 1) {
    if (typeof value[i] !== 'string') continue;
    const rawChars = Array.from(value[i]);
    const text = cleanText(value[i], maxItemLen);
    if (!text) continue;
    if (rawChars.length > maxItemLen) truncated = true;
    if (items.length >= maxItems) {
      truncated = true;
      continue;
    }
    items.push(text);
  }
  if (value.length > maxItems) truncated = true;
  return { items, truncated };
}

function cleanPathList(value, maxItems) {
  if (!Array.isArray(value)) return { items: [], truncated: false };
  const paths = [];
  value.forEach((entry) => {
    if (typeof entry === 'string') paths.push(entry);
    else if (entry && typeof entry === 'object' && typeof entry.path === 'string') paths.push(entry.path);
  });
  const parsed = cleanStringList(paths, maxItems, LINKED_CONTEXT_MAX_STRING);
  if (paths.length > maxItems) parsed.truncated = true;
  return parsed;
}

function utf8Bytes(text) {
  const str = String(text == null ? '' : text);
  if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(str).length;
  let bytes = 0;
  for (let i = 0; i < str.length; i += 1) {
    const code = str.charCodeAt(i);
    if (code < 0x80) bytes += 1;
    else if (code < 0x800) bytes += 2;
    else if (code >= 0xd800 && code <= 0xdbff && i + 1 < str.length) {
      const low = str.charCodeAt(i + 1);
      if (low >= 0xdc00 && low <= 0xdfff) {
        bytes += 4;
        i += 1;
      } else {
        bytes += 3;
      }
    } else bytes += 3;
  }
  return bytes;
}

function compactSize(ctx) {
  try {
    return utf8Bytes(JSON.stringify(ctx));
  } catch (_) {
    return LINKED_CONTEXT_MAX_BYTES + 1;
  }
}

function shrinkTexts(ctx, limit) {
  ['project', 'view', 'exp', 'plate', 'quote'].forEach((key) => {
    if (typeof ctx[key] === 'string' && Array.from(ctx[key]).length > limit) {
      ctx[key] = Array.from(ctx[key]).slice(0, limit).join('');
    }
  });
  ['tab', 'selection', 'analysis', 'records'].forEach((sect) => {
    const block = ctx[sect];
    if (!block || typeof block !== 'object') return;
    Object.keys(block).forEach((key) => {
      const value = block[key];
      if (typeof value === 'string' && Array.from(value).length > limit) {
        block[key] = Array.from(value).slice(0, limit).join('');
      } else if (Array.isArray(value)) {
        block[key] = value.map((item) => (
          typeof item === 'string' && Array.from(item).length > limit
            ? Array.from(item).slice(0, limit).join('')
            : item
        ));
      }
    });
  });
  if (Array.isArray(ctx.assets)) {
    ctx.assets = ctx.assets.map((item) => (
      typeof item === 'string' && Array.from(item).length > limit
        ? Array.from(item).slice(0, limit).join('')
        : item
    ));
  }
}

function trimToByteLimit(ctx) {
  if (compactSize(ctx) <= LINKED_CONTEXT_MAX_BYTES) return ctx;
  const caps = [48, 24, 12, 6, 3, 1];
  for (let i = 0; i < caps.length; i += 1) {
    if (compactSize(ctx) <= LINKED_CONTEXT_MAX_BYTES) return ctx;
    const cap = caps[i];
    if (ctx.selection && Array.isArray(ctx.selection.wells) && ctx.selection.wells.length > cap) {
      ctx.selection.wells = ctx.selection.wells.slice(0, cap);
      ctx.selection.truncated = true;
    }
    const analysis = ctx.analysis;
    if (analysis && Array.isArray(analysis.activeTableSelection)
      && analysis.activeTableSelection.length > cap) {
      analysis.activeTableSelection = analysis.activeTableSelection.slice(0, cap);
      analysis.truncated = true;
    }
    if (ctx.records && Array.isArray(ctx.records.photos) && ctx.records.photos.length > cap) {
      ctx.records.photos = ctx.records.photos.slice(0, cap);
      ctx.records.truncated = true;
    }
    if (Array.isArray(ctx.assets) && ctx.assets.length > cap) {
      ctx.assets = ctx.assets.slice(0, cap);
    }
  }
  if (compactSize(ctx) > LINKED_CONTEXT_MAX_BYTES && ctx.selection && ctx.selection.wells) {
    delete ctx.selection.wells;
    ctx.selection.truncated = true;
  }
  if (compactSize(ctx) > LINKED_CONTEXT_MAX_BYTES && ctx.analysis && ctx.analysis.activeTableSelection) {
    delete ctx.analysis.activeTableSelection;
    ctx.analysis.truncated = true;
  }
  const textLimits = [256, 128, 64, 32, 16, 8];
  for (let i = 0; i < textLimits.length; i += 1) {
    if (compactSize(ctx) <= LINKED_CONTEXT_MAX_BYTES) return ctx;
    shrinkTexts(ctx, textLimits[i]);
  }
  /* b-1432：quote 追加在丢弃顺序中、基础上下文（project/view/tab 等）之前，
   * 超限时先牺牲引用文本，保护页面身份等基础上下文。 */
  const dropOrder = ['assets', 'records', 'analysis', 'selection', 'quote', 'tab', 'plate', 'exp', 'view'];
  for (let i = 0; i < dropOrder.length; i += 1) {
    if (compactSize(ctx) <= LINKED_CONTEXT_MAX_BYTES) return ctx;
    delete ctx[dropOrder[i]];
  }
  const projectLimits = [128, 64, 32, 16];
  for (let i = 0; i < projectLimits.length && typeof ctx.project === 'string'; i += 1) {
    if (compactSize(ctx) <= LINKED_CONTEXT_MAX_BYTES) break;
    ctx.project = Array.from(ctx.project).slice(0, projectLimits[i]).join('');
  }
  return ctx;
}

/** 按白名单归一/裁剪 linkedContext；非对象 / schemaVersion!=1 返回 null。 */
export function clampLinkedContext(raw) {
  if (raw === null || raw === undefined || typeof raw !== 'object' || Array.isArray(raw)) {
    return null;
  }
  if (raw.schemaVersion !== LINKED_CONTEXT_SCHEMA_VERSION) return null;
  const out = { schemaVersion: LINKED_CONTEXT_SCHEMA_VERSION };
  ['project', 'view', 'exp', 'plate'].forEach((key) => {
    const text = cleanText(raw[key]);
    if (text) out[key] = text;
  });
  if (raw.tab && typeof raw.tab === 'object' && !Array.isArray(raw.tab)) {
    const tab = {};
    TAB_KEYS.forEach((key) => {
      const text = cleanText(raw.tab[key]);
      if (text) tab[key] = text;
    });
    if (Object.keys(tab).length) out.tab = tab;
  }
  if (raw.selection && typeof raw.selection === 'object' && !Array.isArray(raw.selection)) {
    const selection = {};
    ['plateId', 'anchor'].forEach((key) => {
      const text = cleanText(raw.selection[key]);
      if (text) selection[key] = text;
    });
    if (Array.isArray(raw.selection.wells)) {
      const parsed = cleanStringList(
        raw.selection.wells, LINKED_CONTEXT_MAX_WELLS, LINKED_CONTEXT_MAX_WELL_LEN,
      );
      if (parsed.items.length) selection.wells = parsed.items;
      if (parsed.truncated) selection.truncated = true;
    }
    if (typeof raw.selection.count === 'number' && Number.isInteger(raw.selection.count)
      && raw.selection.count >= 0) {
      selection.count = raw.selection.count;
    }
    if (raw.selection.truncated === true) selection.truncated = true;
    if (Object.keys(selection).length) out.selection = selection;
  }
  if (raw.analysis && typeof raw.analysis === 'object' && !Array.isArray(raw.analysis)) {
    const analysis = {};
    ['analysisId', 'activeTableId', 'activeTableShape'].forEach((key) => {
      const value = raw.analysis[key];
      let text = '';
      if (typeof value === 'string') text = cleanText(value);
      else if (typeof value === 'number' || typeof value === 'boolean') text = cleanText(String(value));
      if (text) analysis[key] = text;
    });
    if (Array.isArray(raw.analysis.activeTableSelection)) {
      const parsed = cleanStringList(
        raw.analysis.activeTableSelection,
        LINKED_CONTEXT_MAX_ANALYSIS_ITEMS,
        LINKED_CONTEXT_MAX_ANALYSIS_ITEM_LEN,
      );
      if (parsed.items.length) analysis.activeTableSelection = parsed.items;
      if (parsed.truncated) analysis.truncated = true;
    }
    if (raw.analysis.truncated === true) analysis.truncated = true;
    if (Object.keys(analysis).length) out.analysis = analysis;
  }
  if (raw.records && typeof raw.records === 'object' && !Array.isArray(raw.records)) {
    const records = {};
    const detailId = cleanText(raw.records.detailId);
    if (detailId) records.detailId = detailId;
    if (Array.isArray(raw.records.photos)) {
      const parsed = cleanStringList(raw.records.photos, LINKED_CONTEXT_MAX_PHOTOS, LINKED_CONTEXT_MAX_STRING);
      if (parsed.items.length) records.photos = parsed.items;
      if (parsed.truncated) records.truncated = true;
    }
    if (raw.records.truncated === true) records.truncated = true;
    if (Object.keys(records).length) out.records = records;
  }
  if (Array.isArray(raw.assets)) {
    const parsed = cleanStringList(raw.assets, LINKED_CONTEXT_MAX_ASSETS, LINKED_CONTEXT_MAX_STRING);
    if (parsed.items.length) out.assets = parsed.items;
  }
  /* b-1432：引用选中文本（仅点「引用到 Agent」时由 tab.mjs 显式传入，实时派生不带）。 */
  if (raw.quote !== undefined && raw.quote !== null) {
    const quote = cleanText(raw.quote);
    if (quote) out.quote = quote;
  }
  const ordered = { schemaVersion: LINKED_CONTEXT_SCHEMA_VERSION };
  TOP_KEYS.forEach((key) => {
    if (out[key] !== undefined) ordered[key] = out[key];
  });
  return trimToByteLimit(ordered);
}

/** 从宿主 getUiState() 快照派生 linkedContext（按视图白名单；welcome/empty 返回 null）。
 * b-1432：可选第二参数 opts.quote 显式带入被引用文本；实时派生（不传）不带 quote，
 * 保证「只有点引用到 Agent 才填入」。 */
export function deriveLinkedContext(snapshot, opts) {
  if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) return null;
  const project = cleanText(snapshot.project);
  if (!project) return null;
  const view = snapshot.view && typeof snapshot.view === 'object' ? snapshot.view : {};
  const snapshotViewId = cleanText(view.id || snapshot.activeView || '');
  const activeTabId = cleanText(snapshot.activeTabId || '');
  let tabSource = snapshot.activeTab && typeof snapshot.activeTab === 'object'
    ? snapshot.activeTab
    : null;
  if (!tabSource && activeTabId && Array.isArray(snapshot.tabs)) {
    const found = snapshot.tabs.find((item) => item && typeof item === 'object'
      && cleanText(item.id) === activeTabId);
    if (found) tabSource = found;
  }
  if (!tabSource) return null;
  const effectiveView = snapshotViewId || cleanText(tabSource.view);
  if (effectiveView === 'welcome' || effectiveView === 'empty') return null;
  const policy = linkedContextPolicyFor(effectiveView);
  const tab = {};
  const allowedTabKeys = Array.isArray(policy.tabKeys) && policy.tabKeys.length
    ? policy.tabKeys
    : BASE_TAB_KEYS;
  allowedTabKeys.forEach((key) => {
    const text = cleanText(tabSource[key]);
    if (text) tab[key] = text;
  });
  if (!Object.keys(tab).length) return null;
  const raw = {
    schemaVersion: LINKED_CONTEXT_SCHEMA_VERSION,
    project,
  };
  if (effectiveView) raw.view = effectiveView;
  raw.tab = tab;
  if (policy.exp) {
    const exp = cleanText(snapshot.exp || tabSource.exp);
    if (exp) raw.exp = exp;
  }
  if (policy.plate) {
    const plate = cleanText(snapshot.plate || tabSource.plate);
    if (plate) raw.plate = plate;
  }
  const selection = policy.selection ? snapshot.selection : null;
  if (selection && typeof selection === 'object' && !Array.isArray(selection)) {
    raw.selection = {};
    const plateId = cleanText(selection.plateId);
    if (plateId) raw.selection.plateId = plateId;
    if (Array.isArray(selection.wells)) raw.selection.wells = selection.wells;
    if (typeof selection.count === 'number' && Number.isInteger(selection.count)
      && selection.count >= 0) {
      raw.selection.count = selection.count;
    }
    const anchor = cleanText(selection.anchor);
    if (anchor) raw.selection.anchor = anchor;
    if (selection.truncated === true) raw.selection.truncated = true;
  }
  const analysis = policy.analysis ? snapshot.analysis : null;
  if (analysis && typeof analysis === 'object' && !Array.isArray(analysis)) {
    raw.analysis = {};
    ['analysisId', 'activeTableId', 'activeTableShape'].forEach((key) => {
      const value = analysis[key];
      const text = typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean'
        ? cleanText(String(value))
        : '';
      if (text) raw.analysis[key] = text;
    });
    if (Array.isArray(analysis.activeTableSelection)) {
      raw.analysis.activeTableSelection = analysis.activeTableSelection;
    }
    if (analysis.truncated === true) raw.analysis.truncated = true;
  }
  const records = policy.records ? snapshot.records : null;
  if (records && typeof records === 'object' && !Array.isArray(records)) {
    const rec = {};
    const detailId = cleanText(records.detailId);
    if (detailId) rec.detailId = detailId;
    let photoSource = null;
    /* b-1405（C3）：真实 records provider 有当前记录/表单照片时优先；空数组回落到 draft.photos。 */
    if (Array.isArray(records.photos) && records.photos.length) photoSource = records.photos;
    else if (records.draft && typeof records.draft === 'object' && Array.isArray(records.draft.photos)) {
      photoSource = records.draft.photos;
    }
    if (photoSource) {
      const parsed = cleanPathList(photoSource, LINKED_CONTEXT_MAX_PHOTOS);
      if (parsed.items.length) rec.photos = parsed.items;
      if (parsed.truncated) rec.truncated = true;
    }
    if (records.truncated === true) rec.truncated = true;
    if (Object.keys(rec).length) raw.records = rec;
  }
  if (policy.records) {
    /* b-1405（C3）：真实 shell provider 在快照顶层暴露 study.assets 路径。 */
    let assetsSource = null;
    if (Array.isArray(snapshot.assets)) assetsSource = snapshot.assets;
    else if (snapshot.study && typeof snapshot.study === 'object' && Array.isArray(snapshot.study.assets)) {
      assetsSource = snapshot.study.assets;
    } else if (records && typeof records === 'object' && Array.isArray(records.assets)) {
      assetsSource = records.assets;
    }
    if (assetsSource) {
      const parsed = cleanPathList(assetsSource, LINKED_CONTEXT_MAX_ASSETS);
      if (parsed.items.length) raw.assets = parsed.items;
    }
  }
  const explicitQuote = opts && typeof opts.quote === 'string' ? opts.quote : '';
  if (explicitQuote) raw.quote = explicitQuote;
  return clampLinkedContext(raw);
}

/** chip 文案（只返回纯文本；调用方用 textContent 写入）。 */
export function linkedContextSummary(ctx) {
  if (!ctx || typeof ctx !== 'object') return '';
  const parts = [];
  if (ctx.project) parts.push(`项目 ${ctx.project}`);
  const view = ctx.view || (ctx.tab && ctx.tab.view) || '';
  if (view) parts.push(`视图 ${view}`);
  if (ctx.tab && ctx.tab.title) parts.push(`标签 ${ctx.tab.title}`);
  else if (ctx.tab && ctx.tab.id) parts.push(`标签 ${ctx.tab.id}`);
  if (ctx.exp) parts.push(`实验 ${ctx.exp}`);
  if (ctx.plate) parts.push(`板 ${ctx.plate}`);
  if (ctx.selection && typeof ctx.selection === 'object') {
    const count = typeof ctx.selection.count === 'number'
      ? ctx.selection.count
      : (Array.isArray(ctx.selection.wells) ? ctx.selection.wells.length : 0);
    if (count || ctx.selection.plateId || ctx.selection.anchor) {
      const bits = [];
      if (ctx.selection.plateId) bits.push(`板 ${ctx.selection.plateId}`);
      if (count) bits.push(`选区 ${count} 项`);
      if (ctx.selection.anchor) bits.push(`锚点 ${ctx.selection.anchor}`);
      if (ctx.selection.truncated) bits.push('已裁剪');
      parts.push(bits.join(' '));
    }
  }
  if (ctx.analysis && typeof ctx.analysis === 'object') {
    const bits = [];
    if (ctx.analysis.analysisId) bits.push(`分析 ${ctx.analysis.analysisId}`);
    if (ctx.analysis.activeTableId) bits.push(`表 ${ctx.analysis.activeTableId}`);
    if (ctx.analysis.activeTableShape) bits.push(`形状 ${ctx.analysis.activeTableShape}`);
    if (Array.isArray(ctx.analysis.activeTableSelection) && !ctx.analysis.activeTableSelection.length) {
      /* 空选择不展示 */
    } else if (Array.isArray(ctx.analysis.activeTableSelection)) {
      bits.push(`表选区 ${ctx.analysis.activeTableSelection.length} 项`);
    }
    if (ctx.analysis.truncated) bits.push('已裁剪');
    if (bits.length) parts.push(bits.join(' '));
  }
  if (ctx.records && ctx.records.detailId) parts.push(`记录 ${ctx.records.detailId}`);
  if (ctx.records && Array.isArray(ctx.records.photos) && ctx.records.photos.length) {
    parts.push(`照片 ${ctx.records.photos.length} 张`);
  }
  if (Array.isArray(ctx.assets) && ctx.assets.length) parts.push(`素材 ${ctx.assets.length} 项`);
  if (ctx.quote) {
    const excerpt = Array.from(String(ctx.quote)).slice(0, 32).join('');
    parts.push(`引用 ${excerpt}`);
  }
  return parts.join(' · ');
}

/** b-1380：界面上下文芯片单行紧凑摘要（项目末级目录名 + 视图 + 标签）；完整摘要见 linkedContextSummary。 */
export function linkedContextChipSummary(ctx) {
  if (!ctx || typeof ctx !== 'object') return '';
  const parts = [];
  if (ctx.project) {
    const raw = String(ctx.project).replace(/[\\/]+$/, '');
    const seg = raw.split(/[\\/]/).filter(Boolean).pop() || raw;
    parts.push(`项目 ${seg}`);
  }
  const view = ctx.view || (ctx.tab && ctx.tab.view) || '';
  if (view) parts.push(`视图 ${view}`);
  if (ctx.tab && (ctx.tab.title || ctx.tab.id)) {
    parts.push(`标签 ${ctx.tab.title || ctx.tab.id}`);
  }
  return parts.join(' · ');
}

/** 本地精确 slash 命令解析：只识别 /context [summary|full]、/compact、/fork。 */
export function parseSlashCommand(text) {
  const trimmed = String(text == null ? '' : text).trim();
  if (!trimmed.startsWith('/')) return null;
  const match = trimmed.match(/^\/([^\s]+)(?:\s+([\s\S]*))?$/);
  if (!match) return null;
  const name = match[1];
  if (!['context', 'compact', 'fork'].includes(name)) return null;
  const rawArgs = match[2] === undefined ? '' : match[2].trim();
  if (name === 'context') {
    if (!rawArgs) return { name, args: '', detail: 'summary', raw: trimmed };
    const parts = rawArgs.split(/\s+/);
    if (parts.length !== 1 || !['summary', 'full'].includes(parts[0])) {
      return { name, args: rawArgs, detail: '', error: '用法：/context [summary|full]', raw: trimmed };
    }
    return { name, args: rawArgs, detail: parts[0], raw: trimmed };
  }
  if (rawArgs) {
    return {
      name,
      args: rawArgs,
      error: name === 'compact' ? '用法：/compact（不接受参数）' : '用法：/fork（不接受参数）',
      raw: trimmed,
    };
  }
  return { name, args: '', raw: trimmed };
}
