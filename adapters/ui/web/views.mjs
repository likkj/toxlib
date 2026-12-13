/* 视图与上下文纯函数（b-388）：菜单禁用矩阵、设计视图行、运行摘要。
 * 不碰 DOM，供 shell.js 与 node --test 共用。中文文案一律由 shell 按 labels.json 取。 */
import { term, msg } from './app.js';

import './views_all.mjs';
import { getView, hasView, registeredViews } from './view_registry.mjs';

/**
 * 标签页打开策略（b-432）：同类已开则切换；否则替换当前活动页；``forceNew`` 强制新开。
 * b-485：``key`` 给同一视图内的多个对象做身份区分（单次运行详情按 run id 去重）；
 * 不传 key 时沿用「同类视图即同一页」的旧语义。
 * @returns {{mode: 'switch'|'replace'|'new', index: number}}
 *   switch 用已有同类页的 index；replace 用当前活动页 index；new 时 index=-1（插到活动页后）。
 */
export function chooseTab(tabs, activeId, view, forceNew, key) {
  const list = tabs || [];
  const identity = key || null;
  if (!forceNew) {
    const existing = list.findIndex(
      (tab) => tab.view === view && (tab.key || null) === identity,
    );
    if (existing >= 0) return { mode: 'switch', index: existing };
  }
  if (forceNew) return { mode: 'new', index: -1 };
  const active = list.findIndex((tab) => tab.id === activeId);
  if (active < 0) return { mode: 'new', index: -1 };
  return { mode: 'replace', index: active };
}

/**
 * 欢迎页工具卡的就绪判定（b-432）：有当前项目/实验就直接用，缺什么才弹什么选择器。
 * ``needsProject`` / ``needsExperiment`` 来自工具目录；返回 'ready' / 'project' / 'experiment'。
 */
export function toolGate(tool, ctx) {
  const c = ctx || {};
  if (tool && tool.needsProject && !c.project) return 'project';
  if (tool && tool.needsExperiment && !c.exp) return 'experiment';
  return 'ready';
}

/**
 * 按组复制能否套用（b-432）：跨板拦截优先，其次选区与孔数。
 * 返回 null 表示可套用，否则返回原因码：'plate' / 'no_selection' / 'count'。
 */
export function copyBlockReason(copied, plate, wells) {
  if (!copied) return 'none';
  if (copied.plate && plate && copied.plate !== plate) return 'plate';
  const selected = wells || [];
  if (!selected.length) return 'no_selection';
  if (copied.twoLevel && selected.length !== copied.replicateCount) return 'count';
  return null;
}

/**
 * 试剂计划页的 count 三框（处理数 / 生物学重复数 / 技术重复数）是否显示（b-473）：
 * qPCR 走独立配液段，不读这三框，整块隐藏而不是禁用。
 * b-522：该差异由 qPCR 视图描述符的 ``reagentCountFields: false`` 声明。
 */
export function reagentCountFieldsVisible(goal) {
  return !(hasView(goal) && getView(goal).reagentCountFields === false);
}

/** 禁用的原因码；shell 映射到 shell.disabled.<reason>。 */
export const DISABLED_REASONS = [
  'no_project',
  'no_experiment',
  'no_calculator',
  'no_plan',
  'no_plate',
  'no_groups',
  'no_selection',
];

const OK = () => ({ enabled: true, reason: null });
const FAIL = (reason) => ({ enabled: false, reason });

/**
 * 菜单项 / 工具条按钮的上下文判定。
 * token 来自 DOM 的 data-context；ctx 由 shell 的 buildContext() 提供。
 */
export function evaluateContext(token, ctx) {
  const c = ctx || {};
  const project = Boolean(c.project);
  const exp = Boolean(c.exp);
  if (token === 'always') return OK();
  if (token === 'project') return project ? OK() : FAIL('no_project');
  if (!project) return FAIL('no_project');
  if (token === 'experiment') return exp ? OK() : FAIL('no_experiment');
  if (token === 'calculator') {
    if (!exp) return FAIL('no_experiment');
    return c.hasCalculator ? OK() : FAIL('no_calculator');
  }
  if (token === 'plan') {
    if (!exp) return FAIL('no_experiment');
    return c.planReady ? OK() : FAIL('no_plan');
  }
  if (token === 'plate') return c.plate ? OK() : FAIL('no_plate');
  if (token === 'plate_groups') {
    if (!c.plate) return FAIL('no_plate');
    return c.plateHasGroups ? OK() : FAIL('no_groups');
  }
  if (token === 'selected') return c.selected ? OK() : FAIL('no_selection');
  return OK();
}

/** 选中实验的目的是否注册了计算器（服务端 has_calculator）。 */
export function hasCalculator(experiments, expId) {
  const exp = (experiments || []).find((item) => item.exp_id === expId);
  return Boolean(exp && exp.has_calculator);
}

/** 运行记录摘要：{count, latest, calc}；无运行时为 null。 */
export function runSummary(items) {
  const runs = items || [];
  if (!runs.length) return null;
  const latest = runs.reduce((best, run) => {
    const at = String((run && run.created_at) || '');
    return at > best.at ? { at, run } : best;
  }, { at: '', run: runs[0] }).run;
  const calc = latest.calc_version;
  let calcText = '';
  if (calc && typeof calc === 'object') {
    calcText = Object.values(calc).filter(Boolean).join(' / ');
  } else if (calc) {
    calcText = String(calc);
  }
  return { count: runs.length, latest: latest.created_at || '', calc: calcText || '—' };
}

/** 实验设计视图的行（只取 experiment.toxj 的 design 实际字段）。 */
export function designRows(design) {
  const d = design || {};
  const groups = (d.groups || []).map((group) => ({
    id: group.id,
    label: group.label,
    animalsPerGroup: group.animals_per_group,
    role: group.role,
    dose: group.dose,
    doseUnit: group.dose_unit,
  }));
  const replicates = d.replicates || {};
  return {
    groups,
    biological: replicates.biological,
    technical: replicates.technical,
    nPerGroup: d.n_per_group,
    route: d.route,
    duration: d.duration_days,
    phase: d.phase,
    observationHours: d.observation_hours,
    vehicle: d.vehicle || null,
    observation: d.observation || [],
    protocol: d.protocol || [],
    sparse: groups.length === 0 || !d.replicates,
  };
}

/**
 * 急性判据提示分组（b-431，L-10 范式）：按 rule_id 分组、保持服务端顺序。
 * 每条带「用户值 / 参考值 / 倍数或差值」；``deferred`` 表示无法判定，不是违规。
 */
export function acuteFindingGroups(findings) {
  const order = [];
  const byRule = new Map();
  (findings || []).forEach((item) => {
    const ruleId = (item && item.rule_id) || 'UNKNOWN';
    if (!byRule.has(ruleId)) {
      byRule.set(ruleId, []);
      order.push(ruleId);
    }
    byRule.get(ruleId).push(item);
  });
  return order.map((ruleId) => {
    const items = byRule.get(ruleId);
    return {
      ruleId,
      deferred: items.every((item) => Boolean(item.deferred)),
      notApplicable: items.every((item) => item && item.applicable === false),
      items,
    };
  });
}

/** 急性检查汇总：提示总数 / 可核实 / 无法判定 / 不适用。 */
export function acuteSummary(findings) {
  const items = findings || [];
  const deferred = items.filter((item) => item && item.deferred).length;
  const notApplicable = items.filter((item) => item && item.applicable === false).length;
  return {
    total: items.length,
    active: items.length - deferred - notApplicable,
    deferred,
    notApplicable,
  };
}

/**
 * 名词索引（b-441 / b-485 / b-522）：右栏「名词索引」页签按当前视图列哪些术语。
 * 由视图描述符的 ``glossary`` 字段派生——唯一源在 view_<id>.mjs，本文件不再抄一份。
 * 只是 labels.json 条目的引用（code），定义 / 英文 / 同义曾用名一律从 labels 条目读取。
 */
export const GLOSSARY_BY_VIEW = Object.fromEntries(
  registeredViews()
    .filter((desc) => Array.isArray(desc.glossary) && desc.glossary.length)
    .map((desc) => [desc.id, desc.glossary]),
);

function glossaryEscape(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/**
 * 渲染某视图右栏的「名词索引」折叠区（b-441 / b-710）。
 * 纯函数：输入视图 id + labels 数据，输出 HTML 片段；不碰 DOM、不读文件。
 * b-710：**默认展开**（`<details ... open>`，翻转 b-441 的默认收起口径）；
 * 术语区顶部带关键词过滤框（纯前端过滤，由 shell.js 绑定 input / 清空按钮）。
 * 没有可用术语时返回空串，不留空壳。
 *
 * @param {string} view 视图 id（board / overview / solution ...）
 * @param {Object} labelsByCode labels.json 的 code → 条目
 * @param {string[]} [excludeCodes] 不重复列出的 code（试剂计划页传 plan-glossary 的列表）
 * @returns {string}
 */
export function glossaryHtml(view, labelsByCode, excludeCodes = []) {
  /* 运行时注册的视图（b-522）优先查描述符；静态派生表留给已有消费者。 */
  const desc = hasView(view) ? getView(view) : null;
  const codes = (desc && desc.glossary) || GLOSSARY_BY_VIEW[view] || [];
  const excluded = new Set(excludeCodes || []);
  const labels = labelsByCode || {};
  const uiText = (code, field, fallback) => {
    const entry = labels[code];
    return (entry && String(entry[field] || '').trim()) || fallback;
  };
  const placeholder = uiText('shell.glossary.search', 'definition', '输入关键词过滤术语');
  const searchLabel = uiText('shell.glossary.search', 'zh', '搜索术语');
  const clearLabel = uiText('shell.glossary.clear', 'zh', '清空');
  const emptyLabel = uiText('shell.glossary.empty', 'definition');
  const seen = new Set();
  const rows = [];
  codes.forEach((code) => {
    if (excluded.has(code) || seen.has(code)) return;
    seen.add(code);
    const entry = labels[code];
    const definition = entry && String(entry.definition || '').trim();
    if (!definition) return;
    const alt = [entry.en || '']
      .concat(Array.isArray(entry.aliases) ? entry.aliases : [])
      .filter(Boolean)
      .join(' / ');
    const altHtml = alt ? ` <span class="glossary-alt">（${glossaryEscape(alt)}）</span>` : '';
    /* b-710：把术语名 / 英文别名 / 释义一起放进 data 属性，供前端子串过滤。 */
    const searchText = [entry.zh || code, alt, definition].filter(Boolean).join(' ');
    rows.push(
      `<dt data-glossary-text="${glossaryEscape(searchText.toLowerCase())}">` +
        `${glossaryEscape(entry.zh || code)}${altHtml}</dt>` +
        `<dd>${glossaryEscape(definition)}</dd>`,
    );
  });
  if (!rows.length) return '';
  return (
    `<details class="view-glossary" data-glossary-view="${glossaryEscape(view)}" open>` +
    msg('views.l265_0', { length: rows.length }) +
    '<div class="glossary-filter" style="display:flex;gap:4px;margin:4px 0">' +
    `<input type="search" class="glossary-search" data-glossary-search ` +
    `placeholder="${glossaryEscape(placeholder)}" aria-label="${glossaryEscape(searchLabel)}">` +
    `<button type="button" class="glossary-clear secondary" data-glossary-clear hidden>` +
    `${glossaryEscape(clearLabel)}</button>` +
    '</div>' +
    `<dl class="meta-list">${rows.join('')}</dl>` +
    `<p class="glossary-empty muted" data-glossary-empty hidden>` +
    `${glossaryEscape(emptyLabel)}</p>` +
    '</details>'
  );
}

/**
 * 历史运行只读计划里的引物工作液体积来源（b-478）。
 * 只读那次运行自己的产物字段，**不读当前视图状态**；旧产物没记录来源时如实返回「未记录」。
 * @param {Object} primer 运行产物里的 primer_dilution
 * @returns {string}
 */
export function primerVolumeSourceLabel(primer) {
  const data = primer || {};
  const source = String(data.volume_source || '');
  if (source === 'auto') {
    if (data.wells != null) {
      return msg('views.l290_0', { per_well_ul: data.per_well_ul, wells: data.wells, overage_wells: data.overage_wells });
    }
    return term('views.l292_0');
  }
  if (source === 'manual') return term('views.l294_0');
  if (source === 'default') return msg('views.l295_0');
  return term('views.l296_0');
}
