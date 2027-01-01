/* 分析视图的宿主交互（b-596 / b-611 / b-613）。
 *
 * 主区是一张 **Prism 式的数据表**（可切列表 / XY / 分组三种表型），「分析…」按钮
 * 弹出**模态对话框**（左侧分析库列表 + 右侧「设计假设 / 报告选项」两个选项卡），
 * 运行结果开在**新标签页**。数据表由服务端投影（`/api/analysis/table` 复用
 * `core/presentation/adapters/stats_inputs` 的投影函数），前端只负责渲染网格。
 *
 * 请求契约不变：POST /api/analysis/run 仍是 {path, method, record_ids, exp?, params}，
 * method / params 原样转交。
 *
 * b-611 的纯函数继续复用：confidenceToAlpha / pStars / renderSummaryHtml /
 * buildParams / PURPOSE_GROUPS / designAssumptionsHtml / reportOptionsHtml /
 * 右栏「本页信息」。四段式内联布局（ANALYSIS_SECTIONS）已作废。
 */

import { setViewContext } from './view_context.mjs';
import { interpretationHtml } from './analysis_interpretations.mjs';
import { term, msg, opt, state as appState } from './app.js';
import { emitUiEvent, registerUiStateProvider } from './ui_host.mjs';
import {
  formatP,
  pStars as pStarsPure,
  pFormatOptions,
  normalizePStyle,
  normalizePDigits,
} from './p_format.mjs';
import { glossaryCodesHtml, renderReferenceHtml } from './glossary_render.mjs';
import { ANALYSIS_DIALOG_SCHEMA } from './analysis_dialog_schema.mjs';
import { GRAPH_META_SCHEMA } from './graph_meta_schema.mjs';

const state = {
  built: false,
  exp: null,
  records: null,
  methodsLoaded: false,
  method: '',
  mcQuestion: 'all',
  //: b-1112：ANOVA「假设方差相等」开关（多重比较选项随它联动）。
  equalVar: true,
  availableMethods: [],
  methodsMessage: '',
  methodFilter: '',
  paramTab: 'design',
  tables: [],
  activeTable: 0,
  tableSeq: 0,
  seriesSeq: 0,
  //: 当前分析页所属实验最近一次打开/运行的分析 id（发布给插件，用于导出图）。
  analysisId: null,
  //: 该分析自己的 record_ids（与 analysisId 配套发布；导出只用这一批，别混当前勾选）。
  analysisRecordIds: null,
  //: b-1128：对话框当前控件的原始值（按 schema 的 key 存），页签 / 摘要 / 术语抽屉都读它。
  dialogValues: {},
  //: b-1138：用户在对话框里改动过的控件 key（判别「默认勾选」与「显式选择」，旧请求不写新键）。
  dialogTouched: {},
  //: b-1128：最近使用的方法 key（localStorage，最多 3 项）与折叠的分析库分组。
  recentMethods: [],
  collapsedGroups: {},
  //: b-1128：对话框术语抽屉是否展开。
  termsOpen: false,
  //: b-1430：分析运行中（单飞守卫）与当前运行方法（重渲染时不清空忙文案）。
  running: false,
  runningMethod: '',
};

//: 分析页的三种表型（与后端 `ANALYSIS_TABLE_SHAPES` 一一对应）。
export const TABLE_SHAPES = [
  { id: 'wide', get label() { return term('analysis.shape.list'); } },
  { id: 'xy', label: 'XY' },
  { id: 'grouped', get label() { return term('analysis.shape.grouped'); } },
];

//: 每种分析可选的检验子参数（与 adapters/analysis/backends.py 的 params.test 一一对应）。
/* b-908：只存机器码；显示名在渲染期从 options.json 的 ``analysis.test.<键>`` 取，
 * 模块求值期 state.options 还没加载，不能把显示名写死在常量里。 */
export const TESTS = {
  t_test: [
    'student', 'welch', 'paired',
    'lognormal_welch', 'lognormal_t', 'ratio_paired',
    'mannwhitney', 'wilcoxon', 'kolmogorov_smirnov',
  ],
  one_sample_test: ['t', 'wilcoxon'],
  rank_test: ['mannwhitney', 'kruskal'],
  variance_homogeneity: ['levene', 'bartlett', 'fligner'],
  normality: ['shapiro', 'normaltest', 'anderson'],
  multiple_comparison: ['tukey', 'dunn', 'games_howell', 'dunnett'],
};

/** 某检验的可选项 ``[机器码, 显示名]``（显示名懒取）。 */
export function testOptions(key) {
  return (TESTS[key] || []).map((code) => [code, opt('analysis.test.' + key, code)]);
}

//: Prism 的默认检验习惯：t 检验默认 Welch（许多统计学家建议用它当默认）。
export const DEFAULT_TEST = { t_test: 'welch' };

//: 分析库的分组顺序与标题。**方法归属不在这里硬编码**：每个分析后端在注册时
//: 带 ``purpose``（compare / inspect / dose / curve / qpcr），UI 直接按注册表给的
//: purpose 归组；注册表里有、但 purpose 不在本表里的方法（如插件方法）落到「其他」。
//: 这样新增一个插件分析后端即可见可选，不需要改本文件的白名单。
export const PURPOSE_GROUPS = [
  { id: 'inspect', get label() { return term('analysis.purpose.inspect'); } },
  { id: 'compare', get label() { return term('analysis.purpose.compare'); } },
  { id: 'dose', get label() { return opt('analysis.purpose.dose', 'dose'); } },
  { id: 'curve', get label() { return term('analysis.purpose.curve'); } },
  // b-754：qPCR 三图也在分析注册表里（含 formula）；入口在 qPCR 分析视图，这里只保证
  // 前端分组与后端注册表逐个对齐，不额外做页面入口。
  { id: 'qpcr', get label() { return term('analysis.purpose.qpcr'); } },
];

//: 注册表里 ``purpose`` 不在 PURPOSE_GROUPS 的方法归到这里（插件方法默认落点）。
const OTHER_PURPOSE_ID = 'other';

//: 多重比较第一段「要回答什么问题」（b-1134 增预选配对；b-1112 起含线性趋势）。
export const MC_QUESTIONS = ['none', 'all', 'control', 'pairs', 'trend'];

/** 多重比较第一段的 ``[机器码, 显示名]``（显示名懒取）。 */
export function mcQuestionOptions() {
  return MC_QUESTIONS.map((code) => [code, opt('analysis.mc.question', code)]);
}

const MC_TESTS = {
  all: ['tukey', 'dunn', 'games_howell'],
  control: ['dunnett'],
};

//: b-1134：ANOVA 内嵌多重比较的目标×等方差矩阵（与 schema options_when /
//: adapters/analysis/__init__.py 同口径；顺序 = 下拉顺序，首个为缺省）。
const ANOVA_MC_TESTS = {
  all: {
    true: ['tukey', 'bonferroni', 'sidak', 'holm_sidak', 'newman_keuls', 'dunn'],
    false: ['games_howell', 'dunnett_t3', 'tamhane_t2', 'dunn'],
  },
  control: {
    true: ['dunnett', 'bonferroni', 'sidak', 'holm_sidak'],
    false: ['dunnett_t3', 'tamhane_t2'],
  },
  pairs: {
    true: ['bonferroni', 'sidak', 'holm_sidak'],
    false: ['games_howell', 'dunnett_t3', 'tamhane_t2'],
  },
  trend: { true: [], false: [] },
};

//: R drc 的剂量效应模型（与 adapters/analysis/r_engine.py 的 ALLOWED_MODELS 一致）。
const MODELS = ['LL.4', 'LL.3', 'W1.4', 'BC.5'];

function byId(id) {
  return document.getElementById(id);
}

function escapeHtml(value) {
  // b-764：先判空再转义。旧实现 String(undefined) === 'undefined'，让「先转义后判空」
  // 的守卫失效，字段缺失时反而渲染出「对照组 undefined」一行。
  if (value === null || value === undefined) return '';
  const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  return String(value).replace(/[&<>"']/g, (ch) => map[ch]);
}

function setMessage(host, text, isError) {
  const el = byId('analysis-message');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'muted' + (isError ? ' error' : '');
}

/** b-1430：分析参数对话框内的提示（运行中忙文案 / 校验与运行失败错误）。 */
function setDialogMessage(text, isError) {
  const el = byId('analysis-dialog-message');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'muted' + (isError ? ' error' : '');
}

/** b-838/b-839：公式核心文案的旧提取器（兼容旧测试 / 旧响应）。
 *  产品路径**不再用它剥字符串**：分析面板走 analysisErrorText 的结构化 details；
 *  没有 details 时回退到通用错误前缀，直接显示服务端原文。 */
function formulaErrorText(error) {
  const text = String((error && error.message) || '');
  if (!text.startsWith('公式算不出来：')) return '';
  return text
    .replace(/（记录 [^）]*）/g, '')
    .split('。可以这样处理：')[0];
}

/** b-839：分析面板的错误文案。公式错误优先用服务端 `error.details`
 *  （record_id / record_name / reason）拼出「核心 + 记录定位」，不再猜字符串；
 *  没有结构化字段时返回空，让调用方走原来的「分析失败 / 读取数据表失败」前缀。 */
function analysisErrorText(error) {
  const bodyError = error && error.body && error.body.error;
  const details = (bodyError && bodyError.details) || {};
  const reason = String(details.reason || '').trim();
  if (!reason) return '';
  const name = String(details.record_name || '').trim();
  const recordId = String(details.record_id || '').trim();
  const label = name || recordId;
  const core = msg('analysis.l161_0', { reason: reason });
  return label ? msg('analysis.l162_0', { core: core, label: label }) : core;
}

/* ---------------- 纯函数（供测试与渲染共用） ---------------- */

/** 多重比较第一段 → 第二段可选的具体方法。
 *  b-1112：可选第二参 ``equalVar`` 供 ANOVA 内嵌时联动（不传时保持旧输出）。 */
export function mcTestOptions(question, equalVar) {
  let codes = MC_TESTS[question] || [];
  if (equalVar !== undefined) {
    const equal = equalVar !== false;
    const table = ANOVA_MC_TESTS[question];
    codes = table ? (table[equal ? 'true' : 'false'] || []) : [];
  }
  return codes.map(
    (code) => [code, opt('analysis.test.multiple_comparison', code)],
  );
}

/** 对照组输入是否出现：只跟随第一段「每组 vs 对照」。 */
export function mcShowsControl(question) {
  return question === 'control';
}

/** 独立 multiple_comparison 后端支持的比较问题（保持旧口径；ANOVA 内嵌另走矩阵）。 */
export function mcSupported(question) {
  return question === 'all' || question === 'control';
}

/** 默认选中哪个方法：优先 t_test，否则取清单里的第一个。
 *  入参可以是 key 数组，也可以是 ``/api/analysis/methods`` 的对象数组。 */
export function pickDefaultMethod(availableKeys) {
  const keys = (availableKeys || [])
    .map((item) => (typeof item === 'string' ? item : item && item.key))
    .filter(Boolean);
  if (keys.includes('t_test')) return 't_test';
  return keys[0] || '';
}

/** 某方法的默认检验（t 检验按 Prism 默认 Welch）。 */
export function defaultTestFor(key) {
  if (DEFAULT_TEST[key]) return DEFAULT_TEST[key];
  return TESTS[key] ? TESTS[key][0] : '';
}

/** 置信水平百分数 → α（95 → 0.05）；非法值回落到 0.05。 */
export function confidenceToAlpha(percent) {
  const value = Number(percent);
  if (!Number.isFinite(value) || value <= 0 || value >= 100) return 0.05;
  return Number(((100 - value) / 100).toFixed(4));
}

/** P 值星号（默认 GP；b-1128 走 p_format 纯函数，按原始数值判星）。 */
export function pStars(p, style, digits) {
  return pStarsPure(p, style, digits);
}

/** 非 P 值数值格式化：默认 4 位有效数字（Prism「Show this many significant digits」默认 4）。 */
function fmt(value, digits = 4) {
  if (value === null || value === undefined || value === '') return '—';
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  if (number !== 0 && (Math.abs(number) < 0.0001 || Math.abs(number) >= 1e6)) {
    return number.toExponential(3);
  }
  return String(Number(number.toPrecision(digits)));
}

/** 统计量 / p 值的呈现：null = 后端判为「不可计算」（原因见 warnings）。 */
function fmtStat(value, digits = 4) {
  if (value === null) return term('analysis.l227_0');
  return fmt(value, digits);
}

/** 按样式显示 P 值；null 显示不可计算，缺失显示占位。 */
function pStat(value, opts) {
  if (value === null) return term('analysis.l227_0');
  if (value === undefined || value === '') return '—';
  return formatP(value, opts.pStyle);
}

function formatOptions(options) {
  const source = options || {};
  return {
    pStyle: normalizePStyle(source.pStyle),
    pDigits: normalizePDigits(source.pDigits),
  };
}

function pickAt(value, index) {
  return Array.isArray(value) ? value[index] : null;
}

/** 分组摘要：后端有 summary 就用它，否则从 groups / n / mean / sd 平行数组拼。 */
export function summaryGroups(result) {
  const data = result || {};
  if (Array.isArray(data.summary) && data.summary.length) {
    return data.summary.map((item) => ({
      group: item.group,
      n: item.n,
      mean: item.mean,
      sd: item.sd,
    }));
  }
  const groups = data.groups;
  if (!Array.isArray(groups) || !groups.length) return [];
  if (typeof groups[0] === 'object') {
    return groups.map((item) => ({
      group: item.group,
      n: item.n,
      mean: item.mean,
      sd: item.sd,
    }));
  }
  return groups.map((name, index) => ({
    group: name,
    n: pickAt(data.n, index),
    mean: pickAt(data.mean, index),
    sd: pickAt(data.sd, index),
  }));
}

function tableHtml(headers, rows) {
  const head = `<tr>${headers.map((item) => `<th>${escapeHtml(item)}</th>`).join('')}</tr>`;
  const body = rows.map((row) =>
    `<tr>${row.map((cell) => `<td>${cell}</td>`).join('')}</tr>`).join('');
  return `<table class="analysis-summary-table">${head}${body}</table>`;
}

function ciText(lower, upper, digits = 4) {
  if (lower === null || lower === undefined || upper === null || upper === undefined) {
    return '—';
  }
  return `${fmt(lower, digits)} – ${fmt(upper, digits)}`;
}

function summaryShell(parts) {
  const body = parts.filter(Boolean).join('')
    || msg('analysis.l280_0');
  return msg('analysis.l281_0', { body: body });
}

/** 成对比较表（独立多重比较与 ANOVA 合并结果共用同一张表；b-1112 提取复用）。 */
function mcPairsTableHtml(pairs, options) {
  const opts = formatOptions(options);
  if (!Array.isArray(pairs) || !pairs.length) return '';
  const extended = pairs.some((item) => item && (
    item.raw_p !== undefined || item.adjusted_p !== undefined
    || item.q_value !== undefined || item.difference !== undefined
    || item.ci_low !== undefined || item.discovery !== undefined));
  if (!extended) {
    return tableHtml(
      [term('analysis.l463_0'), term('analysis.l463_1'), term('analysis.l463_2'), term('analysis.l463_3')],
      pairs.map((item) => [
        escapeHtml(item.group1),
        escapeHtml(item.group2),
        pStat(item.p_value, opts),
        `<span class="analysis-stars">${pStars(item.p_value, opts.pStyle)}</span>`,
      ]),
    );
  }
  const headers = [
    term('analysis.l463_0'), term('analysis.l463_1'), term('analysis.l463_4'),
    term('analysis.l463_5'), term('analysis.l463_2'), term('analysis.l463_6'),
    term('analysis.l463_7'), term('analysis.l463_8'), term('analysis.l463_9'),
  ];
  return tableHtml(headers, pairs.map((item) => [
    escapeHtml(item.group1),
    escapeHtml(item.group2),
    fmt(item.difference, opts.pDigits),
    pStat(item.raw_p, opts),
    pStat(item.p_value, opts),
    pStat(item.adjusted_p, opts),
    pStat(item.q_value, opts),
    ciText(item.ci_low, item.ci_high, opts.pDigits),
    item.discovery === null || item.discovery === undefined
      ? '—' : (item.discovery ? '是' : '否'),
  ]));
}

/** ANOVA 结果里的多重比较块（b-1112）：只看后端真实字段，不造列。 */
function multipleComparisonBlockHtml(mc, options) {
  const opts = formatOptions(options);
  if (!mc || typeof mc !== 'object' || Array.isArray(mc)) return '';
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  const testLabel = mc.test ? opt('analysis.test.multiple_comparison', mc.test, mc.test) : '';
  add(term('analysis.l410_0'), escapeHtml(testLabel));
  add('α', fmt(mc.alpha, opts.pDigits));
  add(term('analysis.l422_0'), escapeHtml(mc.control));
  if (mc.statistic !== undefined && mc.statistic !== null) {
    add(term('analysis.l411_0'), fmtStat(mc.statistic, opts.pDigits));
  }
  if (mc.p_value !== undefined && mc.p_value !== null && !Array.isArray(mc.pairs)) {
    add(term('analysis.l415_0'), pStat(mc.p_value, opts));
  } else if (mc.p_value !== undefined && mc.p_value !== null
      && Array.isArray(mc.pairs) && !mc.pairs.length) {
    add(term('analysis.l415_0'), `${pStat(mc.p_value, opts)} <span class="analysis-stars">${pStars(mc.p_value, opts.pStyle)}</span>`);
  }
  if (mc.approach === 'fdr') {
    const fdrLabel = opt('analysis.opt.fdr_method', mc.fdr_method, mc.fdr_method);
    add('FDR', escapeHtml(`${fdrLabel} / Q=${fmt(mc.fdr_q, opts.pDigits)}%`));
  }
  const pairs = mcPairsTableHtml(mc.pairs, opts);
  if (!meta.length && !pairs) return '';
  return '<section class="analysis-mc-result" id="analysis-mc-result">'
    + `<h3>${escapeHtml(term('stats.multiple_comparison'))}</h3>`
    + (meta.length ? `<table class="analysis-summary-table">${meta.join('')}</table>` : '')
    + pairs + '</section>';
}

function groupTableHtml(rows, options) {
  const opts = formatOptions(options);
  return tableHtml(
    ['group', 'n', 'mean', 'sd'].map((key) => opt('analysis.table.group_basic', key)),
    rows.map((item) => [
      escapeHtml(item.group),
      fmt(item.n, opts.pDigits),
      fmt(item.mean, opts.pDigits),
      fmt(item.sd, opts.pDigits),
    ]),
  );
}

/* b-1144：t 检验 / 单样本 / 重复测量的扩展结果块（差值 / CI / 效应量 / AICc / 诊断 / 残差）。 */
function differenceBlockHtml(data, options) {
  const opts = formatOptions(options);
  const diff = data && data.difference;
  if (!diff || typeof diff !== 'object') return '';
  const rows = [];
  rows.push([term('analysis.table.difference', '差值'), fmt(diff.estimate, opts.pDigits)]);
  rows.push([term('analysis.table.ci', '置信区间'), ciText(diff.lower, diff.upper, opts.pDigits)]);
  if (diff.se !== undefined && diff.se !== null) {
    rows.push([term('analysis.table.se', 'SE'), fmt(diff.se, opts.pDigits)]);
  }
  if (diff.df !== undefined && diff.df !== null) {
    rows.push(['df', fmt(diff.df, opts.pDigits)]);
  }
  if (diff.ratio !== undefined && diff.ratio !== null) {
    rows.push([term('analysis.table.ratio', '比值'), fmt(diff.ratio, opts.pDigits)]);
    rows.push([term('analysis.table.ratio_ci', '比值 CI'), ciText(diff.ratio_lower, diff.ratio_upper, opts.pDigits)]);
  }
  if (diff.approx === true) {
    rows.push([term('analysis.table.approx', '口径'), term('analysis.table.approx_value', '经验近似')]);
  }
  const body = rows.map(([key, value]) => (
    `<tr><th>${escapeHtml(key)}</th><td>${escapeHtml(value)}</td></tr>`
  )).join('');
  return `<table class="analysis-summary-table analysis-difference-table" data-role="difference">${body}</table>`;
}

function effectSizesBlockHtml(effect, options) {
  const opts = formatOptions(options);
  if (!effect || typeof effect !== 'object') return '';
  const rows = [];
  const push = (label, value) => {
    if (value === null || value === undefined) return;
    rows.push([label, fmt(value, opts.pDigits)]);
  };
  push('Cohen d', effect.cohens_d);
  push('Hedges g', effect.hedges_g);
  push('Glass Δ', effect.glass_delta);
  push('R²', effect.r_squared);
  push('η²', effect.eta_squared);
  if (!rows.length) {
    return effect.note
      ? `<p class="hint analysis-effect-note" data-role="effect-sizes">${escapeHtml(effect.note)}</p>`
      : '';
  }
  const table = tableHtml(
    [term('analysis.table.effect', '效应量'), term('analysis.table.value', '值')],
    rows.map(([key, value]) => [escapeHtml(key), escapeHtml(value)]),
  );
  const note = effect.note
    ? `<p class="hint analysis-effect-note">${escapeHtml(effect.note)}</p>`
    : '';
  return `<div class="analysis-effect-sizes" data-role="effect-sizes">${table}${note}</div>`;
}

function aiccBlockHtml(aicc, options) {
  const opts = formatOptions(options);
  if (!aicc || typeof aicc !== 'object') return '';
  const rows = [[
    term('analysis.table.aicc', 'AICc'),
    aicc.value === null || aicc.value === undefined
      ? term('analysis.l227_0')
      : fmt(aicc.value, opts.pDigits),
  ]];
  if (aicc.n !== undefined && aicc.n !== null) rows.push(['n', fmt(aicc.n, opts.pDigits)]);
  if (aicc.k !== undefined && aicc.k !== null) rows.push(['k', fmt(aicc.k, opts.pDigits)]);
  if (aicc.sse !== undefined && aicc.sse !== null) rows.push(['SSE', fmt(aicc.sse, opts.pDigits)]);
  const table = tableHtml(
    ['', ''],
    rows.map(([key, value]) => [escapeHtml(key), escapeHtml(value)]),
  );
  const note = aicc.note
    ? `<p class="hint analysis-aicc-note">${escapeHtml(aicc.note)}</p>`
    : '';
  return `<div class="analysis-aicc" data-role="aicc">${table}${note}</div>`;
}

function diagnosticsBlockHtml(diag, options) {
  const opts = formatOptions(options);
  if (!diag || typeof diag !== 'object') return '';
  const rows = [];
  const push = (label, item) => {
    if (!item || typeof item !== 'object') return;
    const stat = item.statistic === null || item.statistic === undefined
      ? '—' : fmt(item.statistic, opts.pDigits);
    const p = item.p_value === null || item.p_value === undefined
      ? '—' : pStat(item.p_value, opts);
    rows.push([escapeHtml(label), escapeHtml(stat), p]);
  };
  const hetero = diag.heteroscedastic;
  if (hetero) {
    push('Brown-Forsythe (Levene)', hetero.brown_forsythe);
    push('Bartlett', hetero.bartlett);
  }
  const normal = diag.normality;
  if (normal) {
    push("D'Agostino K²", normal.dagostino);
    push('Anderson-Darling', normal.anderson_darling);
    push('Shapiro-Wilk', normal.shapiro_wilk);
    push('Kolmogorov-Smirnov', normal.kolmogorov_smirnov);
  }
  if (!rows.length) return '';
  const table = tableHtml(
    [
      term('analysis.table.diagnostic', '诊断'),
      term('analysis.table.statistic', '统计量'),
      term('analysis.table.p', 'p 值'),
    ],
    rows,
  );
  const note = diag.note
    ? `<p class="hint analysis-diagnostics-note">${escapeHtml(diag.note)}</p>`
    : '';
  return `<div class="analysis-diagnostics" data-role="diagnostics">${table}${note}</div>`;
}

function residualsBlockHtml(resid) {
  if (!resid || typeof resid !== 'object') return '';
  const pooled = Array.isArray(resid.pooled) ? resid.pooled.length : 0;
  const groups = Array.isArray(resid.groups) ? resid.groups.length : 0;
  const scale = resid.scale ? `（${resid.scale}）` : '';
  return `<p class="hint analysis-residuals-note" data-role="residuals">`
    + `残差数据：${groups} 组 / ${pooled} 个残差${escapeHtml(scale)}</p>`;
}

function rmPostHocTableHtml(rows, options) {
  const opts = formatOptions(options);
  if (!Array.isArray(rows) || !rows.length) return '';
  const body = rows.map((item) => {
    const first = item.group1 === undefined || item.group1 === null
      ? (item.contrast || '') : item.group1;
    const second = item.group2 === undefined || item.group2 === null ? '' : item.group2;
    const label = second ? `${first} − ${second}` : String(first);
    const diff = item.difference !== undefined ? item.difference : item.estimate;
    const se = item.se !== undefined ? item.se : item.std_error;
    const p = item.p_value;
    return [
      escapeHtml(label),
      fmt(diff, opts.pDigits),
      fmt(se, opts.pDigits),
      fmt(item.df, opts.pDigits),
      fmt(item.t_value, opts.pDigits),
      p === null || p === undefined
        ? '—'
        : `${pStat(p, opts)} <span class="analysis-stars">${pStars(p, opts.pStyle)}</span>`,
      ciText(item.ci_low, item.ci_high, opts.pDigits),
    ];
  });
  return tableHtml(['比较', '差值', 'SE', 'df', 't', 'p 值', 'CI'], body);
}

function tTestExtraHtml(data, method, options) {
  const opts = formatOptions(options);
  if (method !== 't_test' || !data || typeof data !== 'object') return '';
  const blocks = [];
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  if (data.design) add('实验设计', escapeHtml(opt('analysis.opt.design', data.design, data.design)));
  if (data.distribution) add('分布假设', escapeHtml(opt('analysis.opt.distribution', data.distribution, data.distribution)));
  if (data.alternative) add('尾数', escapeHtml(opt('analysis.opt.alternative', data.alternative, data.alternative)));
  if (data.difference_order) {
    add('差值方向', escapeHtml(opt('analysis.opt.difference_order', data.difference_order, data.difference_order)));
  }
  if (meta.length) blocks.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  const diff = differenceBlockHtml(data, opts);
  if (diff) blocks.push(diff);
  if (Array.isArray(data.geometric_means) && data.geometric_means.length) {
    blocks.push(tableHtml(
      ['组', 'n', '几何均值'],
      data.geometric_means.map((item) => [
        escapeHtml(item.group),
        fmt(item.n, opts.pDigits),
        fmt(item.geometric_mean, opts.pDigits),
      ]),
    ));
  }
  const eff = effectSizesBlockHtml(data.effect_sizes, opts);
  if (eff) blocks.push(eff);
  const aicc = aiccBlockHtml(data.aicc, opts);
  if (aicc) blocks.push(aicc);
  const diag = diagnosticsBlockHtml(data.diagnostics, opts);
  if (diag) blocks.push(diag);
  const resid = residualsBlockHtml(data.residuals);
  if (resid) blocks.push(resid);
  if (!blocks.length) return '';
  return `<div class="analysis-t-test-extended" data-role="t-test-extended">${blocks.join('')}</div>`;
}

function oneSampleSummaryHtml(data, options) {
  const opts = formatOptions(options);
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add('检验', escapeHtml(opt('analysis.test.one_sample_test', data.test, data.test)));
  add('假设值 μ₀', fmt(data.pop_mean, opts.pDigits));
  if (data.alternative) add('尾数', escapeHtml(opt('analysis.opt.alternative', data.alternative, data.alternative)));
  if (data.statistic !== undefined) {
    add('统计量', data.statistic === null ? term('analysis.l227_0') : fmt(data.statistic, opts.pDigits));
  }
  if (data.df !== undefined && data.df !== null) add('df', fmt(data.df, opts.pDigits));
  if (data.p_value !== undefined && data.p_value !== '') {
    add('p 值', data.p_value === null
      ? term('analysis.l310_0')
      : `${pStat(data.p_value, opts)} <span class="analysis-stars">${pStars(data.p_value, opts.pStyle)}</span>`);
  }
  add('α', fmt(data.alpha, opts.pDigits));
  const parts = [];
  if (meta.length) parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  const results = Array.isArray(data.results) && data.results.length ? data.results : [data];
  const rows = results.filter((row) => row && row.group !== undefined);
  if (rows.length) {
    parts.push(tableHtml(
      ['组', 'n', '均值', 'SD', '统计量', 'df', 'p 值', '星号', '差值', 'CI'],
      rows.map((row) => [
        escapeHtml(row.group),
        fmt(row.n, opts.pDigits),
        fmt(row.mean, opts.pDigits),
        fmt(row.sd, opts.pDigits),
        row.statistic === null || row.statistic === undefined ? '—' : fmt(row.statistic, opts.pDigits),
        row.df === null || row.df === undefined ? '—' : fmt(row.df, opts.pDigits),
        pStat(row.p_value, opts),
        `<span class="analysis-stars">${pStars(row.p_value, opts.pStyle)}</span>`,
        row.difference && row.difference.estimate !== undefined
          ? fmt(row.difference.estimate, opts.pDigits) : '—',
        row.difference
          ? ciText(row.difference.lower, row.difference.upper, opts.pDigits) : '—',
      ]),
    ));
  }
  const diff = differenceBlockHtml(data, opts);
  if (diff) parts.push(diff);
  const eff = effectSizesBlockHtml(data.effect_sizes, opts);
  if (eff) parts.push(eff);
  const aicc = aiccBlockHtml(data.aicc, opts);
  if (aicc) parts.push(aicc);
  const diag = diagnosticsBlockHtml(data.diagnostics, opts);
  if (diag) parts.push(diag);
  const resid = residualsBlockHtml(data.residuals);
  if (resid) parts.push(resid);
  return summaryShell(parts);
}

function rmAnovaSummaryHtml(data, options) {
  const opts = formatOptions(options);
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  const mixed = data.rm_method === 'mixed';
  add('方法', mixed ? '混合效应模型（REML）' : '重复测量 ANOVA（GLM）');
  add('实验设计', '配对 / 重复测量');
  add('F', fmtStat(data.statistic, opts.pDigits));
  add(term('analysis.l306_0'), fmt(data.df_between, opts.pDigits));
  add(term('analysis.l307_0'), fmt(data.df_within, opts.pDigits));
  if (data.p_value !== undefined && data.p_value !== '') {
    add(term('analysis.l309_0'), data.p_value === null
      ? term('analysis.l310_0')
      : `${pStat(data.p_value, opts)} <span class="analysis-stars">${pStars(data.p_value, opts.pStyle)}</span>`);
  }
  add('α', fmt(data.alpha, opts.pDigits));
  if (!mixed) {
    add('球形假设', data.assume_sphericity === false ? '不假设满足' : '假设满足');
    if (data.correction && data.correction !== 'none') {
      add('球形校正', data.correction === 'hf' ? 'Huynh-Feldt' : 'Greenhouse-Geisser');
      add('ε', fmt(data.epsilon, opts.pDigits));
    }
    const sp = data.sphericity && typeof data.sphericity === 'object' ? data.sphericity : {};
    const mw = sp.mauchly && typeof sp.mauchly === 'object' ? sp.mauchly : null;
    if (mw && mw.w !== null && mw.w !== undefined) add('Mauchly W', fmt(mw.w, opts.pDigits));
    if (mw && mw.chi_square !== null && mw.chi_square !== undefined) add('Mauchly χ²', fmt(mw.chi_square, opts.pDigits));
    if (mw && mw.df !== undefined && mw.df !== null) add('Mauchly df', fmt(mw.df, opts.pDigits));
    if (mw && mw.p_value !== null && mw.p_value !== undefined) add('Mauchly p', pStat(mw.p_value, opts));
    if (data.uncorrected && data.correction && data.correction !== 'none') {
      add('未校正 p', data.uncorrected.p_value === null ? term('analysis.l227_0') : pStat(data.uncorrected.p_value, opts));
    }
    if (sp.epsilon_gg !== undefined && sp.epsilon_gg !== null) add('GG ε', fmt(sp.epsilon_gg, opts.pDigits));
    if (sp.epsilon_hf !== undefined && sp.epsilon_hf !== null) add('HF ε', fmt(sp.epsilon_hf, opts.pDigits));
    add('口径', 'Mauchly / GG / HF 为手写公式（经验近似，非官方确认）');
  } else {
    if (data.df_method) add('自由度法', escapeHtml(String(data.df_method)));
    if (data.singular !== undefined) add('singular', data.singular ? '是' : '否');
    if (data.converged !== undefined) add('收敛', data.converged ? '是' : '否');
    if (data.packages && typeof data.packages === 'object') {
      const text = Object.entries(data.packages).map(([key, value]) => (
        `${key} ${value || '缺失'}`
      )).join('；');
      add('R 包版本（实际）', escapeHtml(text));
    }
    if (Array.isArray(data.variance_components) && data.variance_components.length) {
      const comp = data.variance_components.map((item) => (
        `${item.group}: ${fmt(item.variance, opts.pDigits)}`
      )).join('；');
      if (comp) add('随机效应方差', escapeHtml(comp));
    }
    if (data.residual_variance !== undefined && data.residual_variance !== null) {
      add('残差方差', fmt(data.residual_variance, opts.pDigits));
    }
  }
  const parts = [];
  if (meta.length) parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  if (Array.isArray(data.post_hoc) && data.post_hoc.length) {
    const adj = data.post_hoc_adjust || '';
    parts.push(`<h4>事后两两比较${adj ? `（${escapeHtml(adj)}）` : ''}</h4>`);
    parts.push(rmPostHocTableHtml(data.post_hoc, opts));
  }
  const rows = summaryGroups(data);
  if (rows.length) parts.push(groupTableHtml(rows, opts));
  const eff = effectSizesBlockHtml(data.effect_sizes, opts);
  if (eff) parts.push(eff);
  const aicc = aiccBlockHtml(data.aicc, opts);
  if (aicc) parts.push(aicc);
  const diag = diagnosticsBlockHtml(data.diagnostics, opts);
  if (diag) parts.push(diag);
  const resid = residualsBlockHtml(data.residuals);
  if (resid) parts.push(resid);
  return summaryShell(parts);
}

/** 单因素 ANOVA 摘要：F / 两组 df / p / 星号；不等方差时并列 Welch 与 Brown-Forsythe。 */
function anovaSummaryHtml(data, options) {
  if (data && (data.design === 'paired' || data.rm_method)) {
    return rmAnovaSummaryHtml(data, options);
  }
  const opts = formatOptions(options);
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add(term('analysis.l303_0'), msg('analysis.l303_1'));
  add(term('analysis.l304_0'), escapeHtml(data.test));
  add('F', fmtStat(data.statistic, opts.pDigits));
  add(term('analysis.l306_0'), fmt(data.df_between, opts.pDigits));
  add(term('analysis.l307_0'), fmt(data.df_within, opts.pDigits));
  if (data.p_value !== undefined && data.p_value !== '') {
    add(term('analysis.l309_0'), data.p_value === null
      ? term('analysis.l310_0')
      : `${pStat(data.p_value, opts)} <span class="analysis-stars">${pStars(data.p_value, opts.pStyle)}</span>`);
  }
  if (data.p_value_approx !== undefined && data.p_value_approx !== null
      && data.p_value_approx !== '') {
    add('p 值（渐近）', pStat(data.p_value_approx, opts));
  }
  add('α', fmt(data.alpha, opts.pDigits));
  add(term('analysis.l314_0'), data.equal_var ? msg('analysis.l314_1') : term('analysis.l314_2'));
  const parts = [];
  if (meta.length) {
    parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  }
  if (Array.isArray(data.variants) && data.variants.length) {
    const names = { welch: 'Welch ANOVA', brown_forsythe: 'Brown-Forsythe ANOVA' };
    parts.push(tableHtml(
      ['variant', 'f', 'df1', 'df2', 'p', 'stars'].map((key) => opt('analysis.table.variants', key)),
      data.variants.map((item) => [
        escapeHtml(names[item.test] || item.test || ''),
        fmtStat(item.statistic, opts.pDigits),
        fmt(item.df_between, opts.pDigits),
        fmt(item.df_within, opts.pDigits),
        pStat(item.p_value, opts),
        `<span class="analysis-stars">${pStars(item.p_value, opts.pStyle)}</span>`,
      ]),
    ));
  }
  const rows = summaryGroups(data);
  if (rows.length) parts.push(groupTableHtml(rows, opts));
  const mcBlock = multipleComparisonBlockHtml(data.multiple_comparisons, opts);
  if (mcBlock) parts.push(mcBlock);
  return summaryShell(parts);
}

/** 线性回归与标准曲线摘要：每曲线斜率 / 截距 / R² / F / p 与 95% CI；反推 X 的 CI。 */
function linearRegressionSummaryHtml(data, options) {
  const opts = formatOptions(options);
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add(term('analysis.l345_0'), term('analysis.l345_1'));
  add('R²', fmtStat(data.r_squared, opts.pDigits));
  add('F', fmtStat(data.statistic, opts.pDigits));
  if (data.p_value !== undefined && data.p_value !== '') {
    add(term('analysis.l349_0'), data.p_value === null
      ? term('analysis.l350_0')
      : `${pStat(data.p_value, opts)} <span class="analysis-stars">${pStars(data.p_value, opts.pStyle)}</span>`);
  }
  add('df', fmt(data.df, opts.pDigits));
  add(term('analysis.l354_0'), fmt(data.slope, opts.pDigits));
  add(term('analysis.l355_0'), fmt(data.intercept, opts.pDigits));
  add('α', fmt(data.alpha, opts.pDigits));
  const parts = [];
  if (meta.length) {
    parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  }
  const curves = Array.isArray(data.curves) ? data.curves : [];
  if (curves.length) {
    parts.push(tableHtml(
      ['curve', 'n', 'slope', 'slope_ci', 'intercept', 'intercept_ci', 'r2', 'f', 'p', 'stars'].map((key) => opt('analysis.table.curves', key)),
      curves.map((item) => [
        escapeHtml(item.sample || ''),
        fmt(item.n, opts.pDigits),
        fmt(item.slope, opts.pDigits),
        ciText(item.slope_lower, item.slope_upper, opts.pDigits),
        fmt(item.intercept, opts.pDigits),
        ciText(item.intercept_lower, item.intercept_upper, opts.pDigits),
        fmtStat(item.r_squared, opts.pDigits),
        fmtStat(item.f_stat, opts.pDigits),
        pStat(item.p_value, opts),
        `<span class="analysis-stars">${pStars(item.p_value, opts.pStyle)}</span>`,
      ]),
    ));
  }
  const inversions = Array.isArray(data.inversions) ? data.inversions : [];
  if (inversions.length) {
    parts.push(tableHtml(
      ['curve', 'given_y', 'x', 'x_ci'].map((key) => opt('analysis.table.inversions', key)),
      inversions.map((item) => [
        escapeHtml(item.sample || ''),
        fmt(item.y, opts.pDigits),
        fmt(item.x, opts.pDigits),
        ciText(item.x_lower, item.x_upper, opts.pDigits),
      ]),
    ));
  }
  return summaryShell(parts);
}

/* b-1595：P1 七个新方法的结果摘要（只渲染后端真实字段，不造数）。 */
function correlationSummaryHtml(data, options) {
  const opts = formatOptions(options);
  const parts = [];
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add('方法', escapeHtml(opt('analysis.test.correlation', data.method, data.method)));
  add('变量', escapeHtml((data.variables || []).join('、')));
  add('尾数', escapeHtml(opt('analysis.opt.alternative', data.alternative, data.alternative)));
  add('α', fmt(data.alpha, opts.pDigits));
  if (meta.length) parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  if (Array.isArray(data.pairs) && data.pairs.length) {
    parts.push(tableHtml(
      ['变量对', 'n', 'r', 'r²', 'p 值', 'CI'],
      data.pairs.map((item) => [
        escapeHtml(`${item.left} – ${item.right}`),
        fmt(item.n, opts.pDigits),
        fmt(item.r, opts.pDigits),
        fmt(item.r2, opts.pDigits),
        `${pStat(item.p_value, opts)} <span class="analysis-stars">${pStars(item.p_value, opts.pStyle)}</span>`,
        ciText(item.ci_low, item.ci_high, opts.pDigits),
      ]),
    ));
  }
  return summaryShell(parts);
}

function contingencySummaryHtml(data, options) {
  const opts = formatOptions(options);
  const parts = [];
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add('检验', escapeHtml(opt('analysis.test.contingency', data.test, data.test)));
  add('总计数', fmt(data.n, opts.pDigits));
  add('α', fmt(data.alpha, opts.pDigits));
  if (data.chi_square) {
    add('χ²', fmtStat(data.chi_square.statistic, opts.pDigits));
    add('df', fmt(data.chi_square.df, opts.pDigits));
    add('p 值', data.chi_square.p_value === null ? term('analysis.l227_0')
      : `${pStat(data.chi_square.p_value, opts)} <span class="analysis-stars">${pStars(data.chi_square.p_value, opts.pStyle)}</span>`);
  }
  if (data.fisher) {
    add('Fisher p 值', data.fisher.p_value === null ? term('analysis.l227_0')
      : `${pStat(data.fisher.p_value, opts)} <span class="analysis-stars">${pStars(data.fisher.p_value, opts.pStyle)}</span>`);
    if (data.fisher.odds_ratio !== null && data.fisher.odds_ratio !== undefined) {
      add('比值比（2×2）', fmt(data.fisher.odds_ratio, opts.pDigits));
    }
  }
  if (meta.length) parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  if (Array.isArray(data.observed) && data.observed.length) {
    parts.push(tableHtml(
      ['', ...(data.col_labels || [])],
      data.observed.map((row, index) => [
        escapeHtml((data.row_labels || [])[index] || ''),
        ...row.map((cell) => fmt(cell, opts.pDigits)),
      ]),
    ));
  }
  const eff = data.effect_sizes;
  if (eff && typeof eff === 'object') {
    const rows = [];
    const push = (label, item) => {
      if (!item || item.estimate === undefined || item.estimate === null) return;
      rows.push([
        escapeHtml(label),
        fmt(item.estimate, opts.pDigits),
        ciText(item.lower, item.upper, opts.pDigits),
      ]);
    };
    push('Odds ratio', eff.odds_ratio);
    push('Relative risk', eff.relative_risk);
    push('Risk difference', eff.risk_difference);
    push('Sensitivity', eff.sensitivity);
    push('Specificity', eff.specificity);
    push('PPV', eff.ppv);
    push('NPV', eff.npv);
    if (rows.length) {
      parts.push(tableHtml(['效应量', '估计', '区间'], rows));
      parts.push(`<p class="hint">效应量区间：比例用 Wilson，OR/RR 用 Woolf/log 近似（经验近似）</p>`);
    }
  }
  return summaryShell(parts);
}

function rocSummaryHtml(data, options) {
  const opts = formatOptions(options);
  const parts = [];
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add('阴性组', escapeHtml(data.negative_group));
  add('阳性组', escapeHtml(data.positive_group));
  add('AUC', fmt(data.area, opts.pDigits));
  add('SE', fmt(data.se, opts.pDigits));
  add('95% CI', ciText(data.ci_low, data.ci_high, opts.pDigits));
  add('p 值', data.p_value === null ? term('analysis.l227_0')
    : `${pStat(data.p_value, opts)} <span class="analysis-stars">${pStars(data.p_value, opts.pStyle)}</span>`);
  add('CI 方法', escapeHtml(data.ci_method));
  add('结果刻度', escapeHtml(data.report_results_as));
  if (meta.length) parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  if (data.youden_best) {
    parts.push(tableHtml(
      ['最佳阈值（Youden）', '敏感度', '特异度', 'Youden J'],
      [[
        fmt(data.youden_best.threshold, opts.pDigits),
        fmt(data.youden_best.sensitivity, opts.pDigits),
        fmt(data.youden_best.specificity, opts.pDigits),
        fmt(data.youden_best.youden, opts.pDigits),
      ]],
    ));
  }
  if (Array.isArray(data.thresholds) && data.thresholds.length) {
    parts.push(tableHtml(
      ['阈值', '敏感度（CI）', '特异度（CI）', 'LR+'],
      data.thresholds.map((row) => [
        fmt(row.threshold, opts.pDigits),
        `${fmt(row.sensitivity, opts.pDigits)}（${ciText(row.sensitivity_ci_lower, row.sensitivity_ci_upper, opts.pDigits)}）`,
        `${fmt(row.specificity, opts.pDigits)}（${ciText(row.specificity_ci_lower, row.specificity_ci_upper, opts.pDigits)}）`,
        fmt(row.likelihood_ratio, opts.pDigits),
      ]),
    ));
  }
  return summaryShell(parts);
}

function blandAltmanSummaryHtml(data, options) {
  const opts = formatOptions(options);
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add('方法 A', escapeHtml(data.method_a_series));
  add('方法 B', escapeHtml(data.method_b_series));
  add('差值方向', escapeHtml(opt('analysis.opt.diff_order', data.difference_order, data.difference_order)));
  add('n', fmt(data.n, opts.pDigits));
  add('Bias', fmt(data.bias, opts.pDigits));
  add('SD', fmt(data.sd, opts.pDigits));
  add('LoA 下限', fmt(data.lower, opts.pDigits));
  add('LoA 上限', fmt(data.upper, opts.pDigits));
  add('LoA 置信区间', ciText(data.ci_low, data.ci_high, opts.pDigits));
  if (data.bias_ci) add('Bias 的 t 区间', ciText(data.bias_ci.lower, data.bias_ci.upper, opts.pDigits));
  if (data.loa_ci) add('LoA 的近似区间', ciText(data.loa_ci.lower, data.loa_ci.upper, opts.pDigits));
  const parts = [];
  if (meta.length) parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  parts.push('<p class="hint">一致性限为 bias ± 1.96·SD（95%）；LoA 区间为经验近似</p>');
  return summaryShell(parts);
}

function outliersSummaryHtml(data, options) {
  const opts = formatOptions(options);
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add('方法', escapeHtml(data.method));
  add('α', fmt(data.alpha, opts.pDigits));
  if (data.method_key === 'rout') add('Q(%)', fmt(data.q, opts.pDigits));
  add('离群值总数', fmt(data.total_outlier_count, opts.pDigits));
  add('总点数', fmt(data.total_point_count, opts.pDigits));
  const parts = [];
  if (meta.length) parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  const groups = Array.isArray(data.groups) ? data.groups : [];
  if (groups.length) {
    parts.push(tableHtml(
      ['组', 'n', '离群数', '离群值（0 基索引）', 'G', 'G 临界值'],
      groups.map((item) => [
        escapeHtml(item.group),
        fmt(item.point_count, opts.pDigits),
        fmt(item.outlier_count, opts.pDigits),
        escapeHtml((item.outlier_indices || []).map((idx, pos) => (
          `${idx}: ${fmt((item.outlier_values || [])[pos], opts.pDigits)}`
        )).join('；')),
        fmt(item.grubbs_g, opts.pDigits),
        fmt(item.grubbs_critical, opts.pDigits),
      ]),
    ));
  }
  if (data.method_key === 'rout') {
    parts.push('<p class="hint">【经验近似】ROUT 用 statsmodels RLM（Tukey biweight）+ BH-FDR 近似；精确算法未核</p>');
  }
  return summaryShell(parts);
}

function logisticCurveSummaryHtml(data, options) {
  const opts = formatOptions(options);
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  if (data.sample) add('曲线', escapeHtml(data.sample));
  add('方程', escapeHtml(data.equation));
  add('α', fmt(data.alpha, opts.pDigits));
  if (data.x_when_y50) {
    add('X when Y=50%', fmt(data.x_when_y50.estimate, opts.pDigits));
    add('X50 SE', fmt(data.x_when_y50.se, opts.pDigits));
    add('X50 CI', ciText(data.x_when_y50.ci_lower, data.x_when_y50.ci_upper, opts.pDigits));
  }
  const parts = [];
  if (meta.length) parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  const coef = data.coefficients || {};
  const coefRows = [];
  const pushCoef = (name, item) => {
    if (!item) return;
    coefRows.push([
      escapeHtml(name),
      fmt(item.estimate, opts.pDigits),
      fmt(item.se, opts.pDigits),
      fmt(item.z, opts.pDigits),
      pStat(item.p_value_wald, opts),
      ciText(item.ci_lower, item.ci_upper, opts.pDigits),
    ]);
  };
  pushCoef('截距 β₀', coef.intercept);
  pushCoef('斜率 β₁', coef.slope);
  if (coefRows.length) parts.push(tableHtml(['系数', '估计', 'SE', 'z', 'p 值（Wald）', 'CI（profile）'], coefRows));
  const orRows = [];
  Object.entries(data.odds_ratios || {}).forEach(([name, item]) => {
    if (!item) return;
    orRows.push([
      escapeHtml(name),
      fmt(item.estimate, opts.pDigits),
      ciText(item.ci_lower, item.ci_upper, opts.pDigits),
    ]);
  });
  if (orRows.length) parts.push(tableHtml(['Odds ratio', '估计', 'CI'], orRows));
  const gof = data.goodness_of_fit || {};
  if (Object.keys(gof).length) {
    parts.push(tableHtml(
      ['deviance', 'r²(CS)', 'r²(TJ)', 'r²(N)', 'AIC'],
      [[
        fmt(gof.deviance, opts.pDigits),
        fmt(gof.r2_cs, opts.pDigits),
        fmt(gof.r2_tj, opts.pDigits),
        fmt(gof.r2_n, opts.pDigits),
        fmt(gof.aic, opts.pDigits),
      ]],
    ));
  }
  if (data.likelihood_ratio_test) {
    parts.push(tableHtml(
      ['似然比 χ²', 'df', 'p 值'],
      [[
        fmt(data.likelihood_ratio_test.statistic, opts.pDigits),
        fmt(data.likelihood_ratio_test.df, opts.pDigits),
        `${pStat(data.likelihood_ratio_test.p_value, opts)} <span class="analysis-stars">${pStars(data.likelihood_ratio_test.p_value, opts.pStyle)}</span>`,
      ]],
    ));
  }
  if (data.roc_analysis) {
    parts.push(tableHtml(
      ['ROC AUC', 'SE', '95% CI', 'p 值'],
      [[
        fmt(data.roc_analysis.area, opts.pDigits),
        fmt(data.roc_analysis.se, opts.pDigits),
        ciText(data.roc_analysis.ci && data.roc_analysis.ci.lower, data.roc_analysis.ci && data.roc_analysis.ci.upper, opts.pDigits),
        pStat(data.roc_analysis.p_value, opts),
      ]],
    ));
  }
  return summaryShell(parts);
}

function simpleLogisticSummaryHtml(data, options) {
  if (Array.isArray(data.curves) && data.curves.length && !data.coefficients) {
    const parts = [simpleLogisticSummaryHtml(curve, options)];
    return parts.join('');
  }
  return logisticCurveSummaryHtml(data, options);
}

function demingCurveSummaryHtml(data, options) {
  const opts = formatOptions(options);
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  if (data.sample) add('曲线', escapeHtml(data.sample));
  add('方程', escapeHtml(data.equation));
  add('n', fmt(data.n, opts.pDigits));
  add('SD 口径', escapeHtml(data.sd_type));
  add('λ', fmt(data.lambda, opts.pDigits));
  add('α', fmt(data.alpha, opts.pDigits));
  if (data.y_confidence_interval) {
    const yci = data.y_confidence_interval;
    add('Y 预测区间', `X=${fmt(yci.x, opts.pDigits)} → ${fmt(yci.estimate, opts.pDigits)}（${ciText(yci.ci_lower, yci.ci_upper, opts.pDigits)}，近似）`);
  }
  const parts = [];
  if (meta.length) parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  const rows = [];
  const slope = data.slope || {};
  if (slope.estimate !== undefined) {
    rows.push(['斜率', fmt(slope.estimate, opts.pDigits), fmt(slope.se, opts.pDigits), ciText(slope.ci_lower, slope.ci_upper, opts.pDigits)]);
  }
  const yint = data.y_intercept || {};
  if (yint.estimate !== undefined) {
    rows.push(['Y 截距', fmt(yint.estimate, opts.pDigits), fmt(yint.se, opts.pDigits), ciText(yint.ci_lower, yint.ci_upper, opts.pDigits)]);
  }
  const xint = data.x_intercept || {};
  if (xint.estimate !== undefined && xint.estimate !== null) {
    rows.push(['X 截距', fmt(xint.estimate, opts.pDigits), '—', '—']);
  }
  if (rows.length) parts.push(tableHtml(['参数', '估计', 'SE', 'CI'], rows));
  const gof = data.goodness_of_fit || {};
  if (Object.keys(gof).length) {
    parts.push(tableHtml(
      ['r²', 'syx', 'lfv', 'df'],
      [[
        fmt(gof.r2, opts.pDigits),
        fmt(gof.syx, opts.pDigits),
        fmt(gof.lfv, opts.pDigits),
        fmt(gof.df, opts.pDigits),
      ]],
    ));
  }
  if (slope.f_stat !== undefined && slope.f_stat !== null) {
    parts.push(tableHtml(
      ['F', 'df1', 'df2', 'p 值'],
      [[
        fmt(slope.f_stat, opts.pDigits),
        fmt(slope.df_numerator, opts.pDigits),
        fmt(slope.df_denominator, opts.pDigits),
        `${pStat(slope.p_value, opts)} <span class="analysis-stars">${pStars(slope.p_value, opts.pStyle)}</span>`,
      ]],
    ));
  }
  return summaryShell(parts);
}

function demingSummaryHtml(data, options) {
  if (Array.isArray(data.curves) && data.curves.length && !data.slope) {
    return data.curves.map((curve) => demingCurveSummaryHtml(curve, options)).join('');
  }
  return demingCurveSummaryHtml(data, options);
}

/**
 * 结果摘要表（纯函数，返回 HTML）。只显示后端 result 里真实存在的字段；
 * 没有的字段用「—」占位，不造数、不拿近似值顶替。
 * options: {pStyle, pDigits}（来自 manifest.params 的 p_style / p_digits，缺省 gp / 4）。
 */
export function renderSummaryHtml(result, methodKey, options) {
  const data = result || {};
  const opts = formatOptions(options);
  const method = methodKey || data.method || '';
  // b-614 的两个新方法各有专属摘要（F/df/p、曲线与反推浓度不是通用 meta 能装下的）。
  if (method === 'anova') return anovaSummaryHtml(data, opts);
  if (method === 'linear_regression') return linearRegressionSummaryHtml(data, opts);
  if (method === 'one_sample_test') return oneSampleSummaryHtml(data, opts);
  if (method === 'correlation') return correlationSummaryHtml(data, opts);
  if (method === 'contingency') return contingencySummaryHtml(data, opts);
  if (method === 'roc_curve') return rocSummaryHtml(data, opts);
  if (method === 'bland_altman') return blandAltmanSummaryHtml(data, opts);
  if (method === 'identify_outliers') return outliersSummaryHtml(data, opts);
  if (method === 'simple_logistic_regression') return simpleLogisticSummaryHtml(data, opts);
  if (method === 'deming_regression') return demingSummaryHtml(data, opts);
  const meta = [];
  const push = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  push(term('analysis.l409_0'), escapeHtml(methodKey || data.method || ''));
  push(term('analysis.l410_0'), escapeHtml(data.test));
  push(term('analysis.l411_0'), fmtStat(data.statistic, opts.pDigits));
  push('df', fmt(data.df, opts.pDigits));
  if (data.p_value !== undefined && data.p_value !== '') {
    push(
      term('analysis.l415_0'),
      data.p_value === null
        ? term('analysis.l417_0')
        : `${pStat(data.p_value, opts)} <span class="analysis-stars">${pStars(data.p_value, opts.pStyle)}</span>`,
    );
  }
  if (data.p_value_approx !== undefined && data.p_value_approx !== null
      && data.p_value_approx !== '') {
    push('p 值（渐近）', pStat(data.p_value_approx, opts));
  }
  push('α', fmt(data.alpha, opts.pDigits));
  push(term('analysis.l422_0'), escapeHtml(data.control));
  push(term('analysis.l423_0'), escapeHtml(data.model));

  const parts = [];
  if (meta.length) {
    parts.push(`<table class="analysis-summary-table">${meta.join('')}</table>`);
  }

  const groups = data.groups;
  const isNormality = Array.isArray(groups) && groups.length
    && typeof groups[0] === 'object'
    && ('p_value' in groups[0] || 'statistic' in groups[0]);

  if (isNormality) {
    parts.push(tableHtml(
      ['group', 'n', 'statistic', 'p', 'stars'].map((key) => opt('analysis.table.normality', key)),
      groups.map((item) => [
        escapeHtml(item.group),
        fmt(item.n, opts.pDigits),
        fmtStat(item.statistic, opts.pDigits),
        pStat(item.p_value, opts),
        `<span class="analysis-stars">${pStars(item.p_value, opts.pStyle)}</span>`,
      ]),
    ));
  } else {
    const rows = summaryGroups(data);
    if (rows.length) {
      parts.push(tableHtml(
        ['group', 'n', 'mean', 'sd'].map((key) => opt('analysis.table.group_basic', key)),
        rows.map((item) => [
          escapeHtml(item.group),
          fmt(item.n, opts.pDigits),
          fmt(item.mean, opts.pDigits),
          fmt(item.sd, opts.pDigits),
        ]),
      ));
    }
  }

  if (Array.isArray(data.pairs) && data.pairs.length) {
    parts.push(mcPairsTableHtml(data.pairs, opts));
  }
  const tTestExtra = tTestExtraHtml(data, method, opts);
  if (tTestExtra) parts.push(tTestExtra);

  if (Array.isArray(data.ed) && data.ed.length) {
    parts.push(tableHtml(
      ['curve', 'param', 'estimate', 'se', 'ci'].map((key) => opt('analysis.table.ed', key)),
      data.ed.map((item) => {
        const ci = item.lower !== null && item.lower !== undefined
          && item.upper !== null && item.upper !== undefined
          ? `${fmt(item.lower, opts.pDigits)} – ${fmt(item.upper, opts.pDigits)}`
          : '—';
        return [
          escapeHtml(item.curve || ''),
          escapeHtml(item.p || ''),
          fmt(item.estimate, opts.pDigits),
          fmt(item.se, opts.pDigits),
          ci,
        ];
      }),
    ));
  }

  if (Array.isArray(data.relative_potency) && data.relative_potency.length) {
    parts.push(tableHtml(
      ['curve', 'reference', 'ratio', 'log_ratio'].map((key) => opt('analysis.table.relative_potency', key)),
      data.relative_potency.map((item) => [
        escapeHtml(item.curve || ''),
        escapeHtml(item.reference || ''),
        fmt(item.ratio, opts.pDigits),
        fmt(item.log_ratio, opts.pDigits),
      ]),
    ));
  }

  const body = parts.length
    ? parts.join('')
    : msg('analysis.l506_0');
  return msg('analysis.l507_0', { body: body });
}

/** 结果页的格式选项：来自 manifest.params 的 p_style / p_digits（旧结果缺省 gp / 4）。 */
export function resultFormatOptions(source) {
  const params = source && source.manifest && source.manifest.params
    ? source.manifest.params
    : {};
  return pFormatOptions(params);
}

//: b-895：宿主组合出的图名 → labels.json 的术语 code（命名见 analysis.figure.*）。
const FIGURE_CAPTION_CODES = {
  method: 'analysis.figure.method',
  boxplot: 'analysis.figure.boxplot',
  line_chart: 'analysis.figure.line_chart',
  residual_plot: 'analysis.figure.residual_plot',
  qq_plot: 'analysis.figure.qq_plot',
  difference_ci: 'analysis.figure.difference_ci',
  regression_residuals: 'analysis.figure.regression_residuals',
};

function figureCaption(name) {
  const caption = opt('analysis.figure.captions', name, null);
  if (caption) return caption;
  const code = FIGURE_CAPTION_CODES[name];
  return code ? term(code, name) : name;
}

/** 图区：多图（figures 字典）优先；单图保持原来的 div 形态不变。 */
function figuresHtml(source) {
  const figures = source && source.figures;
  if (figures && typeof figures === 'object' && Object.keys(figures).length) {
    return Object.entries(figures).map(([name, svg]) => (
      '<figure class="analysis-figure" data-figure="' + escapeHtml(name) + '">'
      + `<figcaption>${escapeHtml(figureCaption(name))}</figcaption>`
      + `${svg}</figure>`
    )).join('');
  }
  return source && source.figure
    ? `<div class="analysis-figure">${source.figure}</div>`
    : '';
}

/* ---------------- b-1153：结果页图格式 / 图型 / 显着性标注 / 自动图（graph_meta 单一真源） ---------------- */

export const GRAPH_META = GRAPH_META_SCHEMA;

/** rerender 端点顶层白名单（与 adapters/ui/server.py `_ANALYSIS_RERENDER_ALLOWED_KEYS` 对齐）。 */
export const RERENDER_TOP_LEVEL_KEYS = Object.freeze([
  'path', 'analysis_id', 'analysis_id_new', 'params',
  'graph_specs', 'format_graph', 'format_axes', 'format_pairwise', 'format_cld',
  'cld_sort', 'auto_graphs', 'p_style', 'p_digits', 'alpha',
]);

const GRAPH_SECTION_NAMES = ['format', 'axes', 'pairwise', 'cld'];
const GRAPH_ANNOTATION_METHODS = [
  'describe', 't_test', 'rank_test', 'one_sample_test',
  'variance_homogeneity', 'normality', 'multiple_comparison', 'anova',
];
const GRAPH_GROUPED_METHODS = new Set(GRAPH_ANNOTATION_METHODS);

function graphSectionSpec(section) {
  return (GRAPH_META_SCHEMA && GRAPH_META_SCHEMA[section]) || {};
}

function graphTypeName(value) {
  if (value === undefined || value === null) return '';
  return String(value);
}

/** schema 某 section 的全部叶子字段（控制项）——单一真源，不在前端另写字段表。 */
export function graphFieldControls(section) {
  const fields = graphSectionSpec(section).fields || {};
  const out = [];
  const walk = (defs, prefix) => {
    Object.entries(defs || {}).forEach(([key, field]) => {
      if (!field || typeof field !== 'object') return;
      const path = prefix ? `${prefix}.${key}` : key;
      if (field.type === 'object' && field.props) {
        walk(field.props, path);
      } else {
        out.push({
          path,
          key,
          type: field.type || 'string',
          values: Array.isArray(field.values) ? field.values : null,
          verified: field.verified !== false,
          approx: Boolean(field.approx),
        });
      }
    });
  };
  walk(fields, '');
  return out;
}

function flattenGraphObject(target, source, prefix) {
  if (!source || typeof source !== 'object' || Array.isArray(source)) return target;
  Object.entries(source).forEach(([key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      flattenGraphObject(target, value, path);
    } else {
      target[path] = value;
    }
  });
  return target;
}

/** schema 里某 section 的默认值（拍平成 path -> value）。 */
export function graphFlatDefaults(section) {
  const spec = graphSectionSpec(section);
  const defaults = spec.defaults && typeof spec.defaults === 'object'
    ? (spec.defaults.values || spec.defaults)
    : {};
  return flattenGraphObject({}, defaults, '');
}

/** 当前 manifest.params 里某 section 的显式覆盖（拍平；format_graph 取 global）。 */
export function graphCurrentFlat(section, params) {
  const source = params || {};
  let raw = null;
  if (section === 'format') {
    const value = source.format_graph;
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      raw = ('global' in value || 'datasets' in value) ? (value.global || {}) : value;
    }
  } else if (section === 'axes') {
    raw = source.format_axes;
  } else if (section === 'pairwise') {
    raw = source.format_pairwise;
  } else if (section === 'cld') {
    raw = source.format_cld;
  }
  return flattenGraphObject({}, raw, '');
}

function setNestedGraphValue(target, path, value) {
  const parts = String(path).split('.');
  let cursor = target;
  parts.forEach((part, index) => {
    if (index === parts.length - 1) {
      cursor[part] = value;
    } else {
      if (!cursor[part] || typeof cursor[part] !== 'object' || Array.isArray(cursor[part])) {
        cursor[part] = {};
      }
      cursor = cursor[part];
    }
  });
}

function graphValueIsEmpty(value, type) {
  if (value === undefined || value === null || value === '') return true;
  if (type === 'string_list') return !Array.isArray(value) || !value.length;
  if (type === 'number') return !Number.isFinite(Number(value));
  return false;
}

/**
 * 控件值 → 某 section 的覆盖对象（嵌套结构）。
 * 只下发「当前 manifest 已有」或「与 schema 默认值不同」的字段；默认值不写入，
 * 所以在未触碰任何控件时不会凭空改变旧图。
 */
export function buildGraphSectionValue(section, values, currentFlat, extra) {
  const source = values || {};
  const current = currentFlat || {};
  const defaults = graphFlatDefaults(section);
  const out = {};
  const controls = graphFieldControls(section);
  controls.forEach((control) => {
    if (control.type === 'any') return;
    const raw = source[control.path];
    const had = Object.prototype.hasOwnProperty.call(current, control.path);
    if (graphValueIsEmpty(raw, control.type)) return;
    const value = control.type === 'number' ? Number(raw) : raw;
    const def = defaults[control.path];
    if (control.type === 'bool' && !had && def === undefined && value === false) return;
    const differs = JSON.stringify(value) !== JSON.stringify(def);
    if (had || differs) setNestedGraphValue(out, control.path, value);
  });
  if (Array.isArray(source.comparisons)) {
    const total = extra && Number.isFinite(extra.totalPairs) ? extra.totalPairs : 0;
    if (total > 0 && source.comparisons.length < total) {
      out.comparisons = source.comparisons.map((item) => ({
        group1: String(item.group1), group2: String(item.group2),
      }));
    }
  }
  return out;
}

/** legacy_alias 渲染目标集合：`family/subtype/plot` → 别名列表。 */
export function graphLegacyTargets() {
  const out = {};
  const aliases = GRAPH_META_SCHEMA.legacy_aliases || {};
  Object.entries(aliases).forEach(([name, alias]) => {
    if (!alias || typeof alias !== 'object') return;
    const key = `${alias.family}/${alias.subtype}/${alias.plot}`;
    if (!out[key]) out[key] = [];
    out[key].push(name);
  });
  return out;
}

/**
 * 8 族目录（顺序来自 schema.notes.families_verified_order）。
 * 只有已验证子类型/Plot 或 legacy_alias 渲染目标可启用；其余占位禁用。
 */
export function graphTypeCatalog() {
  const families = GRAPH_META_SCHEMA.families || {};
  const order = (GRAPH_META_SCHEMA.notes && GRAPH_META_SCHEMA.notes.families_verified_order) || Object.keys(families);
  const targets = graphLegacyTargets();
  return order.filter((id) => families[id]).map((id) => {
    const family = families[id] || {};
    const subtypes = Object.entries(family.subtypes || {}).map(([subtypeId, subtype]) => {
      const plotSource = (subtype && subtype.plots && Object.keys(subtype.plots).length)
        ? subtype.plots
        : {};
      const plots = Object.entries(plotSource).map(([plotId, plot]) => {
        const aliases = targets[`${id}/${subtypeId}/${plotId}`] || [];
        const verified = Boolean(plot && plot.verified === true);
        const enabled = verified || aliases.length > 0;
        return {
          id: plotId,
          label: String((plot && plot.label) || plotId),
          verified,
          approx: !verified,
          enabled,
          aliases,
          rendererKey: String((plot && plot.renderer_key) || ''),
        };
      });
      const verified = Boolean(subtype && subtype.verified === true);
      const enabled = verified || plots.some((item) => item.enabled);
      return {
        id: subtypeId,
        labelCode: subtype && subtype.label_code,
        label: codeLabel(subtype && subtype.label_code, subtypeId),
        verified,
        approx: !verified,
        enabled,
        plots,
      };
    });
    const labelCode = family.label_code;
    return {
      id,
      labelCode,
      label: codeLabel(labelCode, id),
      verified: family.verified === true,
      approx: family.verified !== true,
      enabled: subtypes.some((item) => item.enabled),
      subtypes,
    };
  });
}

/** 选中的 图族 / 子类型 / Plot 是否属于已核开放范围。 */
export function graphTypeSelectionStatus(family, subtype, plot) {
  const catalog = graphTypeCatalog();
  const fam = catalog.find((item) => item.id === family);
  if (!fam) return { ok: false, reason: msg('analysis.graph.reason.no_family') };
  if (!fam.enabled) return { ok: false, reason: msg('analysis.graph.reason.other_family') };
  const sub = fam.subtypes.find((item) => item.id === subtype);
  if (!sub || !sub.enabled) return { ok: false, reason: msg('analysis.graph.reason.unverified') };
  const item = sub.plots.find((entry) => entry.id === plot);
  if (!item || !item.enabled) return { ok: false, reason: msg('analysis.graph.reason.unverified') };
  return { ok: true, reason: '' };
}

/** 结果里的逻辑图名：多图取 figures 键；单图约定为 method。 */
export function resultFigureNames(data) {
  const source = data || {};
  if (source.figures && typeof source.figures === 'object' && !Array.isArray(source.figures)) {
    const keys = Object.keys(source.figures).filter(Boolean);
    if (keys.length) return keys;
  }
  if (source.figure && String(source.figure).trim()) return ['method'];
  if (Array.isArray(source.figure_names) && source.figure_names.length) {
    return source.figure_names.map((item) => String(item));
  }
  return [];
}

/** 结果里可用于 Format Pairwise 的两两比较对。 */
export function collectResultPairs(data) {
  const result = (data && data.result) || {};
  if (Array.isArray(result.pairs) && result.pairs.length) return result.pairs;
  const mc = result.multiple_comparisons;
  if (mc && typeof mc === 'object' && Array.isArray(mc.pairs) && mc.pairs.length) {
    return mc.pairs;
  }
  return [];
}

/** 结果里可用于 Format CLD 的字母映射（legacy letters 由后端给）。 */
export function collectResultLetters(data) {
  const result = (data && data.result) || {};
  const candidates = [
    result.letters,
    result.multiple_comparisons && result.multiple_comparisons.letters,
  ];
  for (const item of candidates) {
    if (item && typeof item === 'object' && !Array.isArray(item) && Object.keys(item).length) {
      return item;
    }
  }
  return null;
}

export function pairwiseApplicable(data, method) {
  const figures = resultFigureNames(data);
  if (!figures.length) return { ok: false, reason: msg('analysis.graph.reason.no_figure'), pairs: [] };
  if (method && !GRAPH_ANNOTATION_METHODS.includes(method)) {
    return { ok: false, reason: msg('analysis.graph.reason.method_unsupported'), pairs: [] };
  }
  const pairs = collectResultPairs(data);
  if (!pairs.length) return { ok: false, reason: msg('analysis.graph.reason.no_pairs'), pairs: [] };
  return { ok: true, reason: '', pairs };
}

export function cldApplicable(data, method) {
  const figures = resultFigureNames(data);
  if (!figures.length) return { ok: false, reason: msg('analysis.graph.reason.no_figure'), letters: null };
  if (method && !GRAPH_ANNOTATION_METHODS.includes(method)) {
    return { ok: false, reason: msg('analysis.graph.reason.method_unsupported'), letters: null };
  }
  const letters = collectResultLetters(data);
  if (!letters) return { ok: false, reason: msg('analysis.graph.reason.no_letters'), letters: null };
  return { ok: true, reason: '', letters };
}

export function autoGraphKeys() {
  const spec = GRAPH_META_SCHEMA.auto_graphs || {};
  return Array.isArray(spec.keys) ? spec.keys.slice() : [];
}

export function autoGraphChecked(params, key) {
  const value = params && params.auto_graphs;
  if (value === true) return true;
  if (value && typeof value === 'object' && !Array.isArray(value)) return value[key] === true;
  return false;
}

//: 后端 `_RESIDUAL_CAPABLE_KEYS`：rerender 只能从已存结果取残差，这些方法可能带残差数据。
const AUTO_RESIDUAL_METHODS = ['anova', 't_test', 'one_sample_test'];
const AUTO_DIFF_CI_METHODS = ['anova', 'multiple_comparison'];

function resultResiduals(data) {
  const result = (data && data.result) || {};
  const residuals = result.residuals;
  if (!residuals || typeof residuals !== 'object' || Array.isArray(residuals)) return null;
  const pooled = Array.isArray(residuals.pooled) ? residuals.pooled : [];
  const groups = Array.isArray(residuals.groups) ? residuals.groups : [];
  if (!pooled.length && !groups.length) return null;
  return residuals;
}

/** 自动图开关对当前结果是否可产出；不可产出时给出中文原因（禁用 + 提示）。 */
export function autoGraphApplicability(data, method, key) {
  const methodKey = String(method || (data && data.method) || '');
  if (key === 'residual_plot' || key === 'qq_plot') {
    if (resultResiduals(data)) return { ok: true, reason: '' };
    if (AUTO_RESIDUAL_METHODS.includes(methodKey)) return { ok: true, reason: '' };
    return { ok: false, reason: msg('analysis.graph.reason.no_residuals') };
  }
  if (key === 'difference_ci') {
    const pairs = collectResultPairs(data);
    const usable = pairs.some((pair) => pair && pair.difference != null
      && pair.ci_low != null && pair.ci_high != null);
    if (usable || AUTO_DIFF_CI_METHODS.includes(methodKey)) return { ok: true, reason: '' };
    return { ok: false, reason: msg('analysis.graph.reason.no_ci_pairs') };
  }
  if (key === 'regression_residuals') {
    if (methodKey === 'linear_regression') return { ok: true, reason: '' };
    return { ok: false, reason: msg('analysis.graph.reason.not_regression') };
  }
  return { ok: true, reason: '' };
}

/** rerender 请求里显式开启的自动图键（用于 Apply 后核对是否产出）。 */
export function requestedAutoGraphKeys(payload) {
  const value = payload && payload.auto_graphs;
  if (value === true) return autoGraphKeys();
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    return Object.keys(value).filter((key) => value[key] === true);
  }
  return [];
}

/** 请求了但新结果 figures 里没有的自动图键（缺图时 UI 必须提示 warning）。 */
export function missingAutoGraphKeys(requested, data) {
  const produced = resultFigureNames(data);
  return (Array.isArray(requested) ? requested : [])
    .map((key) => String(key))
    .filter((key) => !produced.includes(key));
}

/** 当前 params 里已有的 graph_specs（object 快照）。 */
function currentGraphSpecs(params) {
  const specs = params && params.graph_specs;
  return specs && typeof specs === 'object' && !Array.isArray(specs) ? { ...specs } : {};
}

/** 推断某张图的 graph_spec（manifest.graph_specs / legacy_alias / 方法默认）。 */
export function inferGraphSelection(figureName, method, params) {
  const specs = currentGraphSpecs(params);
  const fromSpec = specs[figureName] || (figureName === 'method' ? specs.figure : null);
  if (fromSpec && typeof fromSpec === 'object' && fromSpec.family) {
    return {
      family: String(fromSpec.family || ''),
      subtype: fromSpec.subtype ? String(fromSpec.subtype) : '',
      plot: fromSpec.plot ? String(fromSpec.plot) : '',
    };
  }
  const aliases = GRAPH_META_SCHEMA.legacy_aliases || {};
  const candidates = [figureName, method];
  if (GRAPH_GROUPED_METHODS.has(method)) candidates.push('grouped_bar');
  for (const name of candidates) {
    const alias = name && aliases[name];
    if (alias && typeof alias === 'object') {
      return {
        family: String(alias.family || ''),
        subtype: alias.subtype ? String(alias.subtype) : '',
        plot: alias.plot ? String(alias.plot) : '',
      };
    }
  }
  return { family: 'column', subtype: 'mean_median_error', plot: 'bar_with_error_bars' };
}

/**
 * rerender 请求体（纯函数）：顶层只写白名单键；按对话框类型映射到唯一允许键。
 * kind ∈ format_graph|format_axes|format_pairwise|format_cld|graph_specs|auto_graphs
 */
export function buildRerenderPayload(kind, analysisId, overrides, options) {
  const payload = { analysis_id: String(analysisId || '') };
  const opts = options || {};
  if (opts.project) payload.path = String(opts.project);
  const value = overrides && typeof overrides === 'object' ? overrides : {};
  if (kind === 'format_graph') {
    payload.format_graph = ('global' in value || 'datasets' in value) ? value : { global: value };
  } else if (kind === 'format_axes') {
    payload.format_axes = value;
  } else if (kind === 'format_pairwise') {
    payload.format_pairwise = value;
  } else if (kind === 'format_cld') {
    payload.format_cld = value;
    const order = String(value.order || opts.order || 'legacy').toLowerCase();
    payload.cld_sort = order === 'semantic' ? 'semantic' : 'legacy';
  } else if (kind === 'graph_specs') {
    payload.graph_specs = value;
  } else if (kind === 'auto_graphs') {
    const map = {};
    autoGraphKeys().forEach((key) => { map[key] = Boolean(value[key]); });
    payload.auto_graphs = map;
  }
  return payload;
}

/** 合并现有 graph_specs 与当前图的新 spec（不丢其它已有图规格）。 */
export function mergeGraphSpecs(params, figureName, spec) {
  const out = currentGraphSpecs(params);
  out[String(figureName)] = spec;
  return out;
}

function graphControlHtml(section, control, value, hasDefault, hasCurrent) {
  const code = `analysis.ctrl.${section}.${control.path}`;
  const label = codeLabel(code, control.path);
  const help = codeHelp(code);
  const approx = control.approx
    ? ` <span class="analysis-approx-tag" data-approx="true">${escapeHtml(codeLabel('analysis.graph.approx_tag', 'approx'))}</span>`
    : '';
  const attrs = `data-graph-section="${escapeHtml(section)}" data-graph-path="${escapeHtml(control.path)}" data-graph-type="${escapeHtml(control.type)}"`;
  let input = '';
  if (control.type === 'bool') {
    input = `<input type="checkbox" ${attrs}${value === true ? ' checked' : ''}>`;
  } else if (control.type === 'enum') {
    const options = [];
    if (!hasDefault && !hasCurrent) {
      options.push(`<option value="" selected>${escapeHtml(codeLabel('analysis.opt.graph_default', 'default'))}</option>`);
    }
    (control.values || []).forEach((item) => {
      const selected = String(item) === graphTypeName(value) ? ' selected' : '';
      options.push(`<option value="${escapeHtml(item)}"${selected}>${escapeHtml(opt('analysis.graph.enum', item, item))}</option>`);
    });
    input = `<select ${attrs} data-graph-field="${escapeHtml(control.path)}">${options.join('')}</select>`;
  } else if (control.type === 'number') {
    const text = value === undefined || value === null ? '' : String(value);
    input = `<input type="number" step="any" ${attrs} value="${escapeHtml(text)}">`;
  } else if (control.type === 'string_list') {
    const text = Array.isArray(value) ? value.join(', ') : graphTypeName(value);
    input = `<input type="text" ${attrs} value="${escapeHtml(text)}">`;
  } else {
    input = `<input type="text" ${attrs} value="${escapeHtml(graphTypeName(value))}">`;
  }
  return `<div class="field analysis-graph-field" data-graph-field-wrap="${escapeHtml(control.path)}">`
    + `<label class="analysis-graph-control"><span>${escapeHtml(label)}${approx}</span>${input}</label>`
    + (help ? `<p class="hint">${escapeHtml(help)}</p>` : '')
    + '</div>';
}

function graphComparisonsHtml(current, data) {
  const pairs = collectResultPairs(data);
  const selected = Array.isArray(current.comparisons) ? current.comparisons : null;
  const code = 'analysis.ctrl.pairwise.comparisons';
  const label = codeLabel(code, 'comparisons');
  const help = codeHelp(code);
  if (!pairs.length) {
    return `<fieldset class="analysis-graph-fieldset" data-graph-field-wrap="comparisons">`
      + `<legend>${escapeHtml(label)}</legend>`
      + `<p class="hint">${escapeHtml(msg('analysis.graph.no_pairwise_pairs'))}</p></fieldset>`;
  }
  const items = pairs.map((pair, index) => {
    const g1 = String(pair.group1 || '');
    const g2 = String(pair.group2 || '');
    const checked = !selected || selected.some((item) => {
      if (!item) return false;
      if (Array.isArray(item)) return String(item[0]) === g1 && String(item[1]) === g2;
      if (typeof item === 'object') return String(item.group1) === g1 && String(item.group2) === g2;
      return false;
    });
    return `<label class="analysis-graph-check"><input type="checkbox" data-graph-comparison="${index}"`
      + ` data-group1="${escapeHtml(g1)}" data-group2="${escapeHtml(g2)}"${checked ? ' checked' : ''}>`
      + ` ${escapeHtml(g1)} vs ${escapeHtml(g2)}</label>`;
  }).join('');
  return `<fieldset class="analysis-graph-fieldset" data-graph-field-wrap="comparisons">`
    + `<legend>${escapeHtml(label)}</legend>${items}`
    + (help ? `<p class="hint">${escapeHtml(help)}</p>` : '')
    + '</fieldset>';
}

/** 某 section 的对话框正文 HTML（字段全部来自 graph_meta_schema.mjs）。 */
export function graphDialogHtml(section, params, data) {
  if (!GRAPH_SECTION_NAMES.includes(section)) return '';
  const defaults = graphFlatDefaults(section);
  const current = graphCurrentFlat(section, params);
  const values = { ...defaults, ...current };
  const controls = graphFieldControls(section);
  const parts = controls
    .filter((control) => control.type !== 'any')
    .map((control) => graphControlHtml(
      section,
      control,
      values[control.path],
      Object.prototype.hasOwnProperty.call(defaults, control.path),
      Object.prototype.hasOwnProperty.call(current, control.path),
    ));
  if (section === 'pairwise') parts.push(graphComparisonsHtml(current, data));
  return `<div class="analysis-graph-grid">${parts.join('')}</div>`;
}

function graphTypeResolveSelection(catalog, selection, inferred) {
  const wanted = selection || {};
  const familyId = wanted.family || inferred.family;
  const subtypeId = wanted.subtype || inferred.subtype;
  const plotId = wanted.plot || inferred.plot;
  const enabledFamilies = catalog.filter((item) => item.enabled);
  const family = catalog.find((item) => item.id === familyId && item.enabled)
    || enabledFamilies[0] || catalog[0] || null;
  const subtype = family
    ? (family.subtypes.find((item) => item.id === subtypeId && item.enabled)
      || family.subtypes.find((item) => item.enabled)
      || family.subtypes[0] || null)
    : null;
  const plot = subtype
    ? (subtype.plots.find((item) => item.id === plotId && item.enabled)
      || subtype.plots.find((item) => item.enabled)
      || subtype.plots[0] || null)
    : null;
  return { family, subtype, plot };
}

/** Change Graph Type / Create New Graph 对话框正文（未核项占位禁用 + 经验近似）。 */
export function renderGraphTypeBody(kind, params, data, selection) {
  const figures = resultFigureNames(data);
  const chosen = selection || {};
  const figureName = chosen.figure && figures.includes(chosen.figure)
    ? chosen.figure
    : (chosen.figure || figures[0] || '');
  const inferred = inferGraphSelection(figureName, data && data.method, params);
  const catalog = graphTypeCatalog();
  const resolved = graphTypeResolveSelection(catalog, chosen, inferred);
  const family = resolved.family;
  const subtype = resolved.subtype;
  const plot = resolved.plot;

  const figureOptions = figures.length
    ? figures.map((name) => `<option value="${escapeHtml(name)}"${name === figureName ? ' selected' : ''}>${escapeHtml(figureCaption(name))}</option>`).join('')
    : `<option value="">${escapeHtml(msg('analysis.graph.reason.no_figure'))}</option>`;

  const familyOptions = catalog.map((item) => {
    const text = item.enabled
      ? item.label
      : msg('analysis.graph.option_unverified', { label: item.label });
    return `<option value="${escapeHtml(item.id)}"${family && item.id === family.id ? ' selected' : ''}`
      + `${item.enabled ? '' : ' disabled'} data-verified="${item.verified ? 'true' : 'false'}" data-enabled="${item.enabled ? 'true' : 'false'}">`
      + `${escapeHtml(text)}</option>`;
  }).join('');

  let subtypeOptions = '';
  let plotOptions = '';
  if (family && family.enabled) {
    subtypeOptions = family.subtypes.map((item) => {
      const text = item.enabled
        ? item.label
        : msg('analysis.graph.option_unverified', { label: item.label });
      return `<option value="${escapeHtml(item.id)}"${subtype && item.id === subtype.id ? ' selected' : ''}`
        + `${item.enabled ? '' : ' disabled'} data-verified="${item.verified ? 'true' : 'false'}" data-enabled="${item.enabled ? 'true' : 'false'}">`
        + `${escapeHtml(text)}</option>`;
    }).join('');
  } else {
    subtypeOptions = `<option value="">${escapeHtml(msg('analysis.graph.reason.unverified'))}</option>`;
  }
  if (subtype && subtype.enabled) {
    plotOptions = subtype.plots.map((item) => {
      let text = item.enabled
        ? (item.aliases.length ? msg('analysis.graph.option_alias', { label: item.label }) : item.label)
        : msg('analysis.graph.option_unverified', { label: item.label });
      return `<option value="${escapeHtml(item.id)}"${plot && item.id === plot.id ? ' selected' : ''}`
        + `${item.enabled ? '' : ' disabled'} data-verified="${item.verified ? 'true' : 'false'}" data-enabled="${item.enabled ? 'true' : 'false'}">`
        + `${escapeHtml(text)}</option>`;
    }).join('');
  } else {
    plotOptions = `<option value="">${escapeHtml(msg('analysis.graph.reason.unverified'))}</option>`;
  }

  const placeholders = [];
  catalog.forEach((item) => {
    if (!item.enabled) {
      placeholders.push(msg('analysis.graph.placeholder_item', { label: item.label }));
      return;
    }
    item.subtypes.forEach((sub) => {
      if (!sub.enabled) {
        placeholders.push(msg('analysis.graph.placeholder_item', { label: `${item.label} / ${sub.label}` }));
        return;
      }
      sub.plots.forEach((entry) => {
        if (!entry.enabled) {
          placeholders.push(msg('analysis.graph.placeholder_item', { label: `${item.label} / ${sub.label} / ${entry.label}` }));
        }
      });
    });
  });

  const field = (labelCode, name, options, disabled) => (
    `<label class="analysis-graph-control"><span>${escapeHtml(codeLabel(labelCode, name))}</span>`
    + `<select data-graph-type-field="${name}"${disabled ? ' disabled' : ''}>${options}</select></label>`
  );

  return `<div class="analysis-graph-grid">`
    + field('analysis.graph.target_figure', 'figure', figureOptions, !figures.length)
    + field('analysis.graph.choose_family', 'family', familyOptions, !catalog.some((item) => item.enabled))
    + field('analysis.graph.choose_subtype', 'subtype', subtypeOptions, !(family && family.enabled))
    + field('analysis.graph.choose_plot', 'plot', plotOptions, !(subtype && subtype.enabled))
    + '</div>'
    + `<p class="analysis-disabled-reason" data-graph-type-reason></p>`
    + `<div class="analysis-graph-placeholders">`
    + `<p class="hint">${escapeHtml(msg('analysis.graph.placeholders_title'))}</p>`
    + `<ul>${placeholders.map((item) => `<li>${escapeHtml(item)}</li>`).join('')}</ul>`
    + '</div>';
}

/**
 * 结果标签页的正文：图 + 警告 + 计算公式 + 结果摘要表 + 模板解读 + 折叠的原始 JSON。
 * ``methods`` 默认取已加载的后端清单（``/api/analysis/methods``）；公式来自清单、
 * 与结果是否在内存无关，所以磁盘回读路径同样能显示。
 */
export function resultHtml(data, methodKey, labelsByCode, methods = state.availableMethods) {
  const source = data || {};
  const method = methodKey || source.method;
  const figure = figuresHtml(source);
  const formatOpts = resultFormatOptions(source);
  const summary = renderSummaryHtml(source.result, method, formatOpts);
  // 警告（含「不可计算」的中文原因）放在摘要之前，别让它藏在页面底部（b-630）。
  const warnings = (source.warnings || []).length
    ? msg('analysis.l557_0')
      + `<ul class="analysis-warnings">${source.warnings
        .map((item) => `<li>${escapeHtml(item)}</li>`)
        .join('')}</ul></div>`
    : '';
  // b-743：公式块放在警告之后、摘要之前；查不到方法时静默跳过（不画空块）。
  const formula = formulaHtml(methods, method, source.result, labelsByCode);
  // b-710：按方法把本次结果里的名称 / 数值填进模板句；字段不足时该方法不出解读。
  // b-764：α 取本次运行的 manifest.params.alpha（run 与 read 两条路径都带 manifest）；
  // 解读据此判定「差异是否显著 / 前提是否成立」，不再只给星号。
  const alpha = source.manifest && source.manifest.params
    ? source.manifest.params.alpha
    : undefined;
  const interpretation = interpretationHtml(
    source.result,
    method,
    labelsByCode,
    {
      fmt: (value) => fmt(value, formatOpts.pDigits),
      pStars: (value) => pStars(value, formatOpts.pStyle),
      formatP: (value) => formatP(value, formatOpts.pStyle),
      alpha,
    },
  );
  const json = JSON.stringify(source.result == null ? {} : source.result, null, 2);
  return figure + warnings + formula + summary + interpretation
    + msg('analysis.l578_0')
    + `<pre>${escapeHtml(json)}</pre></details>`;
}

//: 「本次实际子口径」的固定文案（用结果里的 data.test / data.model 定位）。
const SUBCALIBER = {
  describe: () => opt('analysis.subcaliber', 'describe'),
  anova: (data) => {
    if (data.rm_method === 'mixed') return msg('analysis.summary.rm_method_mixed');
    if (data.rm_method === 'glm') return msg('analysis.summary.rm_method_glm');
    if (data.equal_var === false) return msg('analysis.l586_0');
    if (data.equal_var === true) return msg('analysis.l587_0');
    return '';
  },
  linear_regression: (data) => (
    Array.isArray(data.inversions) && data.inversions.length
      ? opt('analysis.subcaliber', 'linear_regression_inverse')
      : opt('analysis.subcaliber', 'linear_regression')
  ),
  dose_response: (data) => (data.model ? `R drc ${data.model}` : ''),
};

/** 本次结果实际用的子口径；查不到返回空串（不硬编）。 */
export function subcaliberText(methodKey, result) {
  const data = result || {};
  const custom = SUBCALIBER[methodKey];
  if (custom) return custom(data);
  const key = data.test;
  if (!key) return '';
  const options = TESTS[methodKey] || [];
  return options.includes(key) ? opt('analysis.test.' + methodKey, key) : String(key);
}

function labelZh(labelsByCode, code, fallback) {
  const entry = labelsByCode && labelsByCode[code];
  return entry && entry.zh ? entry.zh : fallback;
}

/**
 * 公式块（纯函数）：通用公式来自后端清单（与结果是否在内存无关），末尾追加
 * 本次实际子口径。查不到方法或文案为空时返回空串，调用方据此跳过。
 */
export function formulaHtml(methods, methodKey, result, labelsByCode) {
  const item = (methods || []).find((entry) => entry.key === methodKey);
  const formula = item && typeof item.formula === 'string' ? item.formula.trim() : '';
  if (!formula) return '';
  const sub = subcaliberText(methodKey, result);
  const note = sub ? msg('analysis.l624_0', { sub: sub }) : '';
  const heading = labelZh(labelsByCode, 'analysis.formula', '计算公式');
  return '<div class="analysis-summary analysis-formula" id="analysis-formula">'
    + `<h3>${escapeHtml(heading)}</h3><p>${escapeHtml(formula + note)}</p></div>`;
}

/* ---------------- b-1128 声明式分析参数 schema 辅助 ----------------
 * 单一真源是 analysis_dialog_schema.mjs（Python 侧同源读取做校验）。
 * 下面的纯函数按 schema 求值显隐 / 可用 / 选项联动，并渲染控件 HTML；
 * 纯函数输出保留既有 DOM id（analysis-equal-var / analysis-mc-question /
 * analysis-test / analysis-control / analysis-confidence / analysis-figure-type 等）。 */

const FALLBACK_TABS = [
  {
    id: 'design',
    label_code: 'analysis.tab.design',
    help_code: 'analysis.help.tab.design',
    controls: [{ type: 'static', text_code: 'analysis.l753_0', static_kind: 'message' }],
  },
  ...((((ANALYSIS_DIALOG_SCHEMA.methods || {}).t_test || {}).tabs || [])
    .filter((tab) => tab.id === 'options' || tab.id === 'report')),
];

/** 页签 id → 静态 pane 容器 id（避免模板拼接 id）。 */
export const PANE_IDS = {
  design: 'analysis-param-design',
  rm: 'analysis-param-rm',
  mc: 'analysis-param-mc',
  options: 'analysis-param-options',
  residuals: 'analysis-param-residuals',
  report: 'analysis-param-report',
};

export const DIALOG_SCHEMA = ANALYSIS_DIALOG_SCHEMA;

/** 某方法的 schema；未知方法（插件方法）给通用三页签兜底。 */
export function schemaFor(method) {
  const entry = ANALYSIS_DIALOG_SCHEMA.methods[String(method || '')];
  return entry || { tabs: FALLBACK_TABS, glossary_codes: [] };
}

export function dialogTabs(method) {
  return (schemaFor(method).tabs || []);
}

function labelEntry(code) {
  const labels = (appState && appState.labels) || {};
  return labels[code] || null;
}

function codeLabel(code, fallback) {
  const entry = labelEntry(code);
  return (entry && entry.zh) || fallback || '';
}

function codeHelp(code) {
  const entry = labelEntry(code);
  return entry ? (entry.help || entry.definition || '') : '';
}

function reasonText(code) {
  if (!code) return '';
  const messages = (appState && appState.messages) || {};
  if (Object.prototype.hasOwnProperty.call(messages, code)) return msg(code);
  const entry = labelEntry(code);
  return entry ? (entry.definition || entry.help || entry.zh || '') : '';
}

/** schema 的结构化条件求值（eq / in / all / any）。 */
export function conditionHolds(condition, values) {
  if (!condition || typeof condition !== 'object') return true;
  if (Array.isArray(condition.all)) {
    return condition.all.every((item) => conditionHolds(item, values));
  }
  if (Array.isArray(condition.any)) {
    return condition.any.some((item) => conditionHolds(item, values));
  }
  const key = String(condition.key || '');
  const current = values ? values[key] : undefined;
  if (Object.prototype.hasOwnProperty.call(condition, 'eq')) {
    const expected = condition.eq;
    if (typeof expected === 'boolean') return Boolean(current) === expected;
    return String(current === undefined || current === null ? '' : current) === String(expected);
  }
  if (Array.isArray(condition.in)) {
    return condition.in.map(String).includes(String(current));
  }
  return true;
}

function resolveText(code, kind, values) {
  if (kind === 'message') {
    const raw = msg(code);
    if (!raw) return '';
    return raw.replace(/\{what\}/g, () => opt(
      'analysis.mc.question',
      values && values.mc_question ? values.mc_question : 'none',
    ));
  }
  return codeLabel(code, '');
}

/** 控件缺省值（来自 schema 的 default；含各方法旧默认口径）。 */
export function methodDefaults(method) {
  const out = {};
  for (const tab of dialogTabs(method)) {
    for (const control of tab.controls || []) {
      if (!control || !control.key || String(control.key).startsWith('__')) continue;
      if (Object.prototype.hasOwnProperty.call(control, 'default')) {
        out[control.key] = control.default;
      }
    }
  }
  if (method === 'anova') out.mc_question = 'none';
  else if (method === 'multiple_comparison') out.mc_question = 'all';
  return out;
}

function ruleFor(control, values) {
  if (!Array.isArray(control.options_when)) return null;
  for (const rule of control.options_when) {
    if (rule && conditionHolds(rule.when, values)) return rule;
  }
  return null;
}

/** 某选择控件当前可用的 option 值列表。 */
export function controlOptionValues(control, values) {
  if (!control) return [];
  if (Array.isArray(control.options_when)) {
    const rule = ruleFor(control, values);
    return rule && Array.isArray(rule.values) ? rule.values.map(String) : [];
  }
  if (Array.isArray(control.values)) return control.values.map(String);
  if (Array.isArray(control.options)) {
    return control.options.map((item) => String(item.value));
  }
  return [];
}

function defaultOptionValue(control, values) {
  const rule = ruleFor(control, values);
  if (rule) {
    if (rule.default !== undefined && rule.default !== null && rule.default !== '') return String(rule.default);
    return Array.isArray(rule.values) && rule.values.length ? String(rule.values[0]) : '';
  }
  if (control.default !== undefined && control.default !== null) return String(control.default);
  const valuesList = controlOptionValues(control, values);
  return valuesList.length ? valuesList[0] : '';
}

/** 按 schema 联动解析出「生效值」：隐藏控件保留原值；下拉越界回落到缺省。 */
export function resolveDialogValues(method, rawValues) {
  const values = {
    ...methodDefaults(method),
    ...(rawValues && typeof rawValues === 'object' ? rawValues : {}),
  };
  for (const tab of dialogTabs(method)) {
    for (const control of tab.controls || []) {
      if (!control || !control.key || control.type === 'static' || control.type === 'figure_params') continue;
      if (control.visible_when && !conditionHolds(control.visible_when, values)) continue;
      if (control.type === 'select') {
        const allowed = controlOptionValues(control, values);
        const raw = values[control.key];
        const current = raw === undefined || raw === null ? '' : String(raw);
        if (allowed.length && !allowed.includes(current)) {
          values[control.key] = defaultOptionValue(control, values);
        } else if (!allowed.length && Array.isArray(control.options_when)) {
          values[control.key] = '';
        }
      }
    }
  }
  return values;
}

function optionDescriptors(control, values) {
  const allowed = controlOptionValues(control, values);
  let source;
  if (Array.isArray(control.options)) {
    source = control.options;
  } else {
    source = allowed.map((value) => ({ value }));
  }
  return source
    .filter((item) => item && allowed.includes(String(item.value)))
    .map((item) => {
      const value = String(item.value);
      let label;
      if (item.label_code) label = codeLabel(item.label_code, value);
      else if (control.options_from) label = opt(control.options_from, value, value);
      else label = value;
      const helpCode = item.help_code
        || (control.option_help && control.option_help[value]);
      return { value, label, help: helpCode ? codeHelp(helpCode) : '' };
    });
}

function controlValueAttr(control, values) {
  const raw = values[control.key];
  if (raw === undefined || raw === null) return control.default !== undefined ? control.default : '';
  return raw;
}

function renderControlHtml(control, values, context) {
  if (!control || !control.type) return '';
  if (control.visible_when && !conditionHolds(control.visible_when, values)) return '';
  const contextColumns = (context && Array.isArray(context.columns)) ? context.columns : [];
  const dynamicSeries = control.dynamic_options === 'series';
  if (control.type === 'static') {
    const text = resolveText(control.text_code, control.static_kind, values);
    if (!text) return '';
    /* b-1153：近似说明里的开源参考折叠成可展开清单（项目名链接到 GitHub），正文只留说明。 */
    const body = control.static_kind === 'message' ? renderReferenceHtml(text) : escapeHtml(text);
    return `<div class="analysis-static-note" data-static-code="${escapeHtml(control.text_code || '')}">${body}</div>`;
  }
  if (control.type === 'figure_params') {
    const figureType = String(values.figure_type || '');
    const inner = (figureType === 'boxplot' || figureType === 'line_chart')
      ? methodTabHtml(figureType, 'design', values)
      : '';
    return '<div id="analysis-figure-params" class="analysis-figure-params" data-figure-type="'
      + escapeHtml(figureType) + '">' + inner + '</div>';
  }
  const id = escapeHtml(control.id || '');
  const key = escapeHtml(control.key || '');
  const label = codeLabel(control.label_code, control.key || '');
  const help = codeHelp(control.help_code);
  let enabled = control.enabled_when ? conditionHolds(control.enabled_when, values) : true;
  let options = null;
  if (control.type === 'select' || control.type === 'figure_picker') {
    options = optionDescriptors(control, values);
    if (!options.length) enabled = false;
  }
  const rowAttr = control.row_id
    ? ' id="' + escapeHtml(control.row_id) + '"'
    : '';
  const disabledAttr = enabled ? '' : ' disabled aria-disabled="true"';
  let html = `<div class="analysis-control analysis-control-${escapeHtml(control.type)}"${rowAttr}>`;
  if (control.type === 'multi_select') {
    const rawValue = values[control.key];
    const selected = Array.isArray(rawValue)
      ? rawValue.map(String)
      : String(rawValue || '').split(/[,，、;；\s]+/).filter(Boolean);
    if (!contextColumns.length) {
      const placeholder = control.placeholder_code ? codeLabel(control.placeholder_code, '') : '';
      html += '<label for="' + id + '">' + escapeHtml(label) + ' '
        + '<input id="' + id + '" data-dialog-key="' + key + '" data-dialog-multi="1" type="text"'
        + ' value="' + escapeHtml(selected.join(', ')) + '"'
        + (placeholder ? ' placeholder="' + escapeHtml(placeholder) + '"' : '')
        + disabledAttr + '></label>';
    } else {
      const names = contextColumns.slice();
      selected.forEach((name) => { if (!names.includes(name)) names.push(name); });
      const boxes = names.map((name) => (
        '<label class="analysis-multi-option"><input type="checkbox" data-dialog-key="'
        + key + '" data-dialog-multi="1" value="' + escapeHtml(name) + '"'
        + (selected.includes(name) ? ' checked' : '') + disabledAttr + '> '
        + escapeHtml(name) + '</label>'
      )).join('');
      html += '<div class="analysis-multi-select" id="' + id + '" data-dialog-multi-container="1"'
        + ' data-multi-key="' + key + '"><span class="analysis-multi-label">'
        + escapeHtml(label) + '</span>' + boxes + '</div>';
    }
  } else if (control.type === 'checkbox') {
    const checked = Boolean(controlValueAttr(control, values)) ? ' checked' : '';
    html += '<label class="analysis-check">'
      + '<input id="' + id + '" data-dialog-key="' + key + '" type="checkbox"'
      + checked + disabledAttr + '> '
      + escapeHtml(label) + '</label>';
  } else if (control.type === 'text' || control.type === 'number') {
    const value = controlValueAttr(control, values);
    const placeholder = control.placeholder_code ? codeLabel(control.placeholder_code, '') : '';
    const numeric = control.type === 'number'
      ? `${control.min !== undefined ? ` min="${escapeHtml(control.min)}"` : ''}`
        + `${control.max !== undefined ? ` max="${escapeHtml(control.max)}"` : ''}`
        + `${control.step !== undefined ? ` step="${escapeHtml(control.step)}"` : ''}`
      : '';
    html += '<label for="' + id + '">' + escapeHtml(label) + ' '
      + '<input id="' + id + '" data-dialog-key="' + key + '" type="' + control.type
      + '" value="' + escapeHtml(value) + '"'
      + (placeholder ? ' placeholder="' + escapeHtml(placeholder) + '"' : '')
      + numeric + disabledAttr + '></label>';
  } else if (control.type === 'select' && dynamicSeries) {
    const current = String(controlValueAttr(control, values) ?? '');
    if (!contextColumns.length) {
      const placeholder = control.placeholder_code ? codeLabel(control.placeholder_code, '') : '';
      html += '<label for="' + id + '">' + escapeHtml(label) + ' '
        + '<input id="' + id + '" data-dialog-key="' + key + '" type="text"'
        + ' value="' + escapeHtml(current) + '"'
        + (placeholder ? ' placeholder="' + escapeHtml(placeholder) + '"' : '')
        + disabledAttr + '></label>';
    } else {
      const autoLabel = term('analysis.opt.auto', '自动');
      const optionsHtml = [`<option value=""${current === '' ? ' selected' : ''}>`
        + `${escapeHtml(autoLabel)}</option>`]
        .concat(contextColumns.map((name) =>
          `<option value="${escapeHtml(name)}"${name === current ? ' selected' : ''}>`
          + `${escapeHtml(name)}</option>`)).join('');
      html += '<label for="' + id + '">' + escapeHtml(label) + ' '
        + '<select id="' + id + '" data-dialog-key="' + key + '"' + disabledAttr + '>'
        + optionsHtml + '</select></label>';
    }
  } else if (control.type === 'select' || control.type === 'figure_picker') {
    const current = String(controlValueAttr(control, values) ?? '');
    const optionsHtml = options.map((item) =>
      `<option value="${escapeHtml(item.value)}"${item.value === current ? ' selected' : ''}>`
      + `${escapeHtml(item.label)}</option>`).join('');
    html += '<label for="' + id + '">' + escapeHtml(label) + ' '
      + '<select id="' + id + '" data-dialog-key="' + key + '"' + disabledAttr + '>'
      + optionsHtml + '</select></label>';
    const helps = options.filter((item) => item.help).map((item) =>
      `<li data-option="${escapeHtml(item.value)}"><strong>${escapeHtml(item.label)}</strong>：`
      + `${escapeHtml(item.help)}</li>`).join('');
    if (helps) html += `<ul class="hint analysis-option-helps">${helps}</ul>`;
  }
  if (help) {
    html += `<p class="hint analysis-control-help">${escapeHtml(help)}</p>`;
  }
  if (control.hint_code) {
    const hintId = control.key === 'confidence' ? 'analysis-confidence-hint' : '';
    const value = Number(controlValueAttr(control, values));
    const hintText = control.key === 'confidence'
      ? msg(control.hint_code, {
        value: fmt(Number.isFinite(value) ? value : 95, 6),
        alpha: fmt(confidenceToAlpha(value), 6),
      })
      : msg(control.hint_code);
    html += '<p' + (hintId ? ' id="' + hintId + '"' : '')
      + ' class="hint analysis-control-hint">' + escapeHtml(hintText) + '</p>';
  }
  if (!enabled) {
    const reason = reasonText(control.disabled_reason_code) || msg('analysis.mc.disabled');
    html += `<p class="muted analysis-disabled-reason">${escapeHtml(reason)}</p>`;
  }
  html += '</div>';
  return html;
}

/** 某方法某页签的控件 HTML（schema 驱动；rawValues 缺省时用 schema 缺省值）。 */
export function methodTabHtml(method, tabId, rawValues, context) {
  const tabs = dialogTabs(method);
  const tab = tabs.find((item) => item.id === tabId) || tabs[0];
  if (!tab) return '';
  const values = resolveDialogValues(method, rawValues);
  const tabHelp = codeHelp(tab.help_code || tab.label_code);
  const head = tabHelp
    ? `<p class="hint analysis-tab-help" data-tab-help="${escapeHtml(tab.id)}">${escapeHtml(tabHelp)}</p>`
    : '';
  const columns = context && Array.isArray(context.columns) ? context.columns : [];
  const controls = (tab.controls || [])
    .map((control) => renderControlHtml(control, values, { method, tabId: tab.id, columns }))
    .join('');
  return head + controls;
}

/** 对话框页签栏（按方法动态生成）。 */
export function dialogTabsHtml(method, activeTabId) {
  return dialogTabs(method).map((tab) => {
    const active = tab.id === activeTabId;
    const label = codeLabel(tab.label_code, tab.id);
    return `<button type="button" class="analysis-param-tab${active ? ' active' : ''}"`
      + ` data-param-tab="${escapeHtml(tab.id)}" role="tab" aria-selected="${active ? 'true' : 'false'}">`
      + `${escapeHtml(label)}</button>`;
  }).join('');
}

/** 多选下拉当前选中项的说明（供工具 / 测试取当前选项帮助）。 */
export function selectedOptionHelp(method, tabId, key, rawValues) {
  const tab = dialogTabs(method).find((item) => item.id === tabId);
  if (!tab) return '';
  const control = (tab.controls || []).find((item) => item && item.key === key);
  if (!control) return '';
  const values = resolveDialogValues(method, rawValues);
  const current = String(controlValueAttr(control, values));
  const item = optionDescriptors(control, values).find((entry) => entry.value === current);
  return item ? item.help : '';
}

/**
 * 分析库列表（纯函数）：**按后端注册表给的方法清单渲染**，每个方法带 ``purpose``
 * 决定归组；``purpose`` 不在 PURPOSE_GROUPS 的方法（插件方法）落到「其他」。
 * `filter` 非空时按 key / 说明做子串过滤，空组不显示。
 * b-1128：options.recentKeys → 顶部「最近使用」；options.collapsedGroups → 分组折叠态。
 */
export function purposeGroupsHtml(methods, selectedKey, filter = '', options = {}) {
  const opts = options || {};
  const recentKeys = Array.isArray(opts.recentKeys) ? opts.recentKeys : [];
  const collapsed = opts.collapsedGroups || {};
  const needle = String(filter || '').trim().toLowerCase();
  const visible = (methods || []).filter((item) => item && item.library !== false);
  const byKey = new Map(visible.map((item) => [item.key, item]));
  const known = new Set(PURPOSE_GROUPS.map((group) => group.id));

  const filterItems = (items) => {
    if (!needle) return items;
    return items.filter((item) => item.key.toLowerCase().includes(needle)
      || String(item.description || '').toLowerCase().includes(needle));
  };
  const itemsHtml = (items, recent = false) => items.map((item) => {
    const key = item.key;
    const label = item.description || key;
    const checked = key === selectedKey ? ' checked' : '';
    const idAttr = recent
      ? ` id="analysis-method-recent-${escapeHtml(key)}"`
      : ` id="analysis-method-${escapeHtml(key)}"`;
    const radioName = recent ? 'analysis-method-recent' : 'analysis-method';
    return '<li><label class="analysis-method-option">'
      + `<input type="radio" name="${radioName}" value="${escapeHtml(key)}"`
      + idAttr + `${checked}>`
      + ` <span>${escapeHtml(label)}</span></label></li>`;
  }).join('');

  // b-1172：最近使用是置顶的附加副本（上限 3 项，独立 DOM id），原 purpose 分组保留全部方法。
  const sections = [];
  if (recentKeys.length) {
    const recentItems = filterItems(
      recentKeys.slice(0, 3).map((key) => byKey.get(key)).filter(Boolean),
    );
    if (recentItems.length) {
      sections.push(
        '<section class="analysis-purpose-group analysis-recent-group" data-purpose="recent">'
        + '<details class="analysis-group-details" data-group="recent" open>'
        + `<summary class="analysis-group-title">${escapeHtml(term('analysis.recent.title'))}</summary>`
        + `<ul>${itemsHtml(recentItems, true)}</ul></details></section>`,
      );
    }
  }

  PURPOSE_GROUPS.forEach((group) => {
    const available = filterItems(visible
      .filter((item) => (item.purpose || '') === group.id));
    const items = itemsHtml(available);
    if (needle && !available.length) return;
    let empty = '';
    if (!available.length && byKey.size) empty = msg('analysis.l660_0');
    const openAttr = collapsed[group.id] ? '' : ' open';
    sections.push(
      `<section class="analysis-purpose-group" data-purpose="${group.id}">`
      + `<details class="analysis-group-details" data-group="${group.id}"${openAttr}>`
      + `<summary class="analysis-group-title">${escapeHtml(group.label)}</summary>`
      + `<ul>${items}${empty}</ul></details></section>`,
    );
  });

  // 注册表里有、但不属于任何已知目的的方法（插件方法默认落点）。
  const extras = filterItems(visible.filter((item) => !known.has(item.purpose || '')));
  if (extras.length) {
    const openAttr = collapsed[OTHER_PURPOSE_ID] ? '' : ' open';
    sections.push(
      '<section class="analysis-purpose-group" data-purpose="other">'
      + `<details class="analysis-group-details" data-group="${OTHER_PURPOSE_ID}"${openAttr}>`
      + `<summary class="analysis-group-title">${escapeHtml(term('analysis.purpose.other'))}</summary>`
      + `<ul>${itemsHtml(extras)}</ul></details></section>`,
    );
  }
  return sections.join('');
}

/** 最近使用：把方法 key 置顶，去重，最多 limit 项（localStorage 存这个数组）。 */
export function pushRecentMethod(current, key, limit = 3) {
  const value = String(key || '').trim();
  const list = (Array.isArray(current) ? current : [])
    .map(String)
    .filter((item) => item && item !== value);
  if (value) list.unshift(value);
  return list.slice(0, limit);
}

/** 对话框的左侧分析库：分组（可折叠）+ 最近使用 + 搜索框过滤。 */
export function dialogLibraryHtml(methods, selectedKey, filter, options) {
  return purposeGroupsHtml(methods, selectedKey, filter, options);
}

/** ③ 设计假设（首个页签）：schema 驱动；保留旧签名给兼容调用。 */
export function designAssumptionsHtml(key, question, equalVar = true) {
  const overrides = {};
  if (question !== undefined && question !== null) overrides.mc_question = question;
  if (equalVar !== undefined) overrides.equal_var = equalVar;
  return methodTabHtml(key, 'design', overrides);
}

/** 选项页签（置信水平 / P 值样式 / 有效数字）。 */
export function optionsTabHtml(method, values) {
  return methodTabHtml(method, 'options', values || {});
}

/** ③ 报告选项页签：附加图 + 图专属参数 + 分组方式。 */
export function reportOptionsHtml(method = 't_test', values = {}) {
  return methodTabHtml(method, 'report', values || {});
}

function pStyleDisplay(style) {
  const normalized = normalizePStyle(style);
  const code = normalized === 'apa'
    ? 'analysis.pstyle.apa'
    : (normalized === 'nejm' ? 'analysis.pstyle.nejm' : 'analysis.pstyle.gp');
  return codeLabel(code, normalized.toUpperCase());
}

function optionTestLabel(value) {
  return opt('analysis.test.multiple_comparison', value || '', value || '');
}

function mcSummaryParts(method, values) {
  const parts = [];
  const question = String(values.mc_question || (method === 'anova' ? 'none' : 'all'));
  const approach = String(values.mc_approach || 'hypothesis');
  if (question === 'none') {
    parts.push(msg('analysis.summary.mc_none'));
    return parts;
  }
  const questionLabel = opt('analysis.mc.question', question, question);
  if (approach === 'fdr') {
    const fdrMethod = String(values.mc_fdr_method || 'bh');
    const fdrLabel = opt('analysis.opt.fdr_method', fdrMethod, fdrMethod);
    const qValue = values.mc_fdr_q === undefined || values.mc_fdr_q === ''
      ? 5 : values.mc_fdr_q;
    parts.push(msg('analysis.summary.mc_fdr', {
      method: fdrLabel, q: fmt(qValue, 4), question: questionLabel,
    }));
    return parts;
  }
  if (approach === 'none') {
    parts.push(msg('analysis.summary.mc_none_route', { question: questionLabel }));
    return parts;
  }
  if (question === 'all') {
    const test = values.mc_test || values.test || 'tukey';
    parts.push(msg('analysis.summary.mc_all', { test: optionTestLabel(test) }));
  } else if (question === 'control') {
    const test = values.mc_test || values.test || 'dunnett';
    const control = String(values.mc_control || values.control || '').trim();
    parts.push(msg('analysis.summary.mc_control', {
      test: optionTestLabel(test),
      control: control
        ? msg('analysis.summary.control', { control: control })
        : msg('analysis.summary.control_default'),
    }));
  } else if (question === 'pairs') {
    const test = values.mc_test || (values.equal_var === false ? 'games_howell' : 'bonferroni');
    parts.push(msg('analysis.summary.mc_pairs', { test: optionTestLabel(test) }));
  } else {
    parts.push(msg('analysis.summary.mc_trend_ok'));
  }
  return parts;
}

/** 对话框底部动态后果摘要（中文，随选择实时更新）。 */
export function dialogSummaryHtml(method, rawValues) {
  const values = resolveDialogValues(method, rawValues);
  const parts = [];
  if (method === 'anova') {
    if (String(values.design || 'unpaired') === 'paired') {
      parts.push(msg('analysis.summary.rm_design'));
      const rmMethod = String(values.rm_method || 'it_depends');
      const rmKey = rmMethod === 'glm'
        ? 'analysis.summary.rm_method_glm'
        : (rmMethod === 'mixed' ? 'analysis.summary.rm_method_mixed' : 'analysis.summary.rm_method_auto');
      parts.push(msg(rmKey));
      if (values.assume_sphericity !== false) {
        parts.push(msg('analysis.summary.rm_sphericity_yes'));
      } else {
        parts.push(msg(values.sphericity_correction === 'hf'
          ? 'analysis.summary.rm_sphericity_hf' : 'analysis.summary.rm_sphericity_gg'));
      }
      if (values.rm_post_hoc === true) {
        const adjust = String(values.rm_post_hoc_adjust || 'tukey');
        const adjustLabel = opt('analysis.opt.rm_post_hoc_adjust', adjust, adjust);
        parts.push(msg(rmMethod === 'mixed' ? 'analysis.summary.rm_post_hoc_mixed'
          : 'analysis.summary.rm_post_hoc_glm', { adjust: adjustLabel }));
      } else {
        parts.push(msg('analysis.summary.rm_post_hoc_off'));
      }
    } else {
      const distribution = String(values.distribution || 'normal');
      if (distribution === 'lognormal') {
        parts.push(msg('analysis.summary.anova_lognormal'));
      } else if (distribution === 'nonparametric') {
        parts.push(msg('analysis.summary.anova_nonparametric'));
      } else {
        parts.push(msg(values.equal_var !== false
          ? 'analysis.summary.anova_equal'
          : 'analysis.summary.anova_unequal'));
      }
      parts.push(...mcSummaryParts(method, values));
    }
  } else if (method === 'multiple_comparison') {
    parts.push(...mcSummaryParts(method, values));
  } else {
    const testKey = String(values.test || '');
    const testLabel = testKey ? opt('analysis.test.' + method, testKey, testKey) : '';
    parts.push(msg('analysis.summary.method', {
      method: methodLabel(method) || method,
      test: testLabel ? msg('analysis.summary.test', { test: testLabel }) : '',
    }));
    if (method === 't_test') {
      const design = String(values.design || 'unpaired');
      const distribution = String(values.distribution || 'normal');
      parts.push(msg('analysis.summary.t_design', {
        design: opt('analysis.opt.design', design, design),
        distribution: opt('analysis.opt.distribution', distribution, distribution),
      }));
      if (values.alternative && values.alternative !== 'two-sided') {
        parts.push(msg('analysis.summary.t_alternative', {
          alt: opt('analysis.opt.alternative', values.alternative, values.alternative),
        }));
      }
      if (values.difference_order && values.difference_order !== 'first_minus_second') {
        parts.push(msg('analysis.summary.t_difference_order', {
          order: opt('analysis.opt.difference_order', values.difference_order, values.difference_order),
        }));
      }
    } else if (method === 'one_sample_test') {
      parts.push(msg('analysis.summary.one_sample_pop', {
        pop: fmt(values.pop_mean === undefined || values.pop_mean === '' ? 0 : values.pop_mean, 6),
      }));
      if (values.alternative && values.alternative !== 'two-sided') {
        parts.push(msg('analysis.summary.t_alternative', {
          alt: opt('analysis.opt.alternative', values.alternative, values.alternative),
        }));
      }
    }
  }
  const confidence = values.confidence === undefined || values.confidence === ''
    ? 95
    : values.confidence;
  parts.push(msg('analysis.summary.confidence', {
    confidence: fmt(confidence, 4),
    alpha: fmt(confidenceToAlpha(confidence), 4),
  }));
  parts.push(msg('analysis.summary.p_style', { style: pStyleDisplay(values.p_style) }));
  parts.push(msg('analysis.summary.p_digits', { digits: normalizePDigits(values.p_digits) }));
  if (method === 'anova') {
    const question = String(values.mc_question || 'none');
    if (question !== 'none' && values.mc_swap_direction === true) {
      parts.push(msg('analysis.summary.mc_swap'));
    }
    if (values.effect_sizes === true) parts.push(msg('analysis.summary.effect_sizes'));
    if (values.aicc === true) parts.push(msg('analysis.summary.aicc'));
    if (values.residuals === true) parts.push(msg('analysis.summary.residuals'));
    if (values.residual_heteroscedastic !== false) {
      parts.push(msg('analysis.summary.residual_diagnostics_hetero'));
    }
    if (values.residual_normality === true) {
      parts.push(msg('analysis.summary.residual_diagnostics_normality'));
    }
  }
  if (method === 't_test' || method === 'one_sample_test') {
    if (method === 't_test' && values.ci === true) {
      parts.push(msg('analysis.summary.t_ci', { confidence: fmt(confidence, 4) }));
    }
    if (values.effect_sizes === true) {
      parts.push(msg(method === 'one_sample_test'
        ? 'analysis.summary.one_sample_effect_sizes'
        : 'analysis.summary.t_effect_sizes'));
    }
    if (values.aicc === true) parts.push(msg('analysis.summary.aicc'));
    if (values.residuals === true) parts.push(msg('analysis.summary.residuals'));
    if (values.residual_heteroscedastic !== false) {
      parts.push(msg('analysis.summary.residual_diagnostics_hetero'));
    }
    if (values.residual_normality === true) {
      parts.push(msg('analysis.summary.residual_diagnostics_normality'));
    }
  }
  if (values.figure_type === 'boxplot' || values.figure_type === 'line_chart') {
    parts.push(msg('analysis.summary.figure', {
      figure: codeLabel('analysis.figure.' + values.figure_type, values.figure_type),
    }));
  } else {
    parts.push(msg('analysis.summary.figure_none'));
  }
  parts.push(msg(values.group_by === 'group,sample'
    ? 'analysis.summary.group_by_sample'
    : 'analysis.summary.group_by_group'));
  return msg('analysis.summary.prefix', { body: parts.filter(Boolean).join(msg('analysis.summary.sep')) });
}

/** 术语抽屉的 code 集合：当前方法 + 当前页签控件 + 选中项相关术语。 */
export function dialogTermCodes(method, tabId, rawValues) {
  const values = resolveDialogValues(method, rawValues);
  const schema = schemaFor(method);
  const tabs = schema.tabs || [];
  const tab = tabs.find((item) => item.id === tabId) || tabs[0];
  const codes = [];
  const add = (items) => {
    (Array.isArray(items) ? items : [items]).forEach((item) => {
      if (item && !codes.includes(item)) codes.push(item);
    });
  };
  add(schema.glossary_codes || []);
  if (tab) {
    for (const control of tab.controls || []) {
      if (!control || !control.key) continue;
      if (control.visible_when && !conditionHolds(control.visible_when, values)) continue;
      add(control.glossary_codes || []);
      const current = String(controlValueAttr(control, values) ?? '');
      if (control.option_help && control.option_help[current]) add(control.option_help[current]);
      if (Array.isArray(control.options)) {
        const item = control.options.find((entry) => String(entry.value) === current);
        if (item && item.help_code) add(item.help_code);
      }
    }
  }
  return codes.filter((code) => {
    const entry = labelEntry(code);
    return Boolean(entry && String(entry.definition || '').trim());
  });
}

/**
 * 从控件值组装 params（纯函数）：置信水平换算成 α，其余原样透传给后端。
 */
/** 从控件值组装 params（纯函数）：置信水平换算成 α，其余原样透传给后端。 */
export function buildParams(input) {
  const source = input || {};
  const params = { alpha: confidenceToAlpha(source.confidence) };
  /* b-1128：P 值样式 / 有效数字只在非缺省时下发（gp / 4 不写键，旧请求逐字不变）。 */
  const pStyle = String(source.p_style || '').trim().toLowerCase();
  if (pStyle && pStyle !== 'gp') params.p_style = pStyle;
  if (source.p_digits !== undefined && source.p_digits !== null
      && String(source.p_digits).trim() !== '') {
    const digits = Number(source.p_digits);
    if (Number.isFinite(digits) && digits !== 4) params.p_digits = digits;
  }
  /* b-812：分组维度原样透传（"" = 后端默认：单列 group，或按行内 sample 自动判 组×时点）。 */
  if (source.group_by) params.group_by = String(source.group_by);
  /* b-895：报告选项里的「附加图」——不生成时不带这个键（旧行为逐字不变）；
   * 选了箱线图 / 折线图才把图型与它的专属参数一起下发，由宿主跑第二个绘图后端。 */
  const figureType = String(source.figure_type || '').trim();
  if (figureType === 'boxplot' || figureType === 'line_chart') {
    params.figure_type = figureType;
    if (source.series) params.series = source.series;
    if (figureType === 'line_chart') {
      if (source.plot_x) params.x = String(source.plot_x);
      if (source.error) params.error = String(source.error);
    }
    if (figureType === 'boxplot' && source.show_outliers !== undefined) {
      params.show_outliers = Boolean(source.show_outliers);
    }
    if (source.overlay_points !== undefined) {
      params.overlay_points = Boolean(source.overlay_points);
    }
    if (source.title && String(source.title).trim()) {
      params.title = String(source.title).trim();
    }
    if (source.ylabel && String(source.ylabel).trim()) {
      params.ylabel = String(source.ylabel).trim();
    }
  }
  if (source.method === 'multiple_comparison') {
    if (!mcSupported(source.question)) return params;
    if (source.test) params.test = source.test;
    if (mcShowsControl(source.question) && source.control) {
      params.control = String(source.control).trim();
    }
    return params;
  }
  if (source.method === 'boxplot' || source.method === 'line_chart') {
    /* b-885：绘图插件参数。既有 method 走各自分支，这里只新增两个 key。 */
    // 多指标记录必须把用户选的指标透传，否则后端 _pick_series 报「rows 含多个指标」。
    if (source.series) params.series = source.series;
    if (source.method === 'line_chart') {
      if (source.plot_x) params.x = String(source.plot_x);
      if (source.error) params.error = String(source.error);
    }
    if (source.method === 'boxplot' && source.show_outliers !== undefined) {
      params.show_outliers = Boolean(source.show_outliers);
    }
    if (source.overlay_points !== undefined) {
      params.overlay_points = Boolean(source.overlay_points);
    }
    if (source.title && String(source.title).trim()) {
      params.title = String(source.title).trim();
    }
    if (source.ylabel && String(source.ylabel).trim()) {
      params.ylabel = String(source.ylabel).trim();
    }
    if (source.figure !== undefined) params.figure = Boolean(source.figure);
    return params;
  }
  if (source.method === 't_test') {
    /* b-1144：t 检验扩展（opt-in 新键；旧请求不写新键时后端走旧路径逐字不变）。 */
    if (source.test) params.test = String(source.test).trim();
    const design = String(source.design || '').trim().toLowerCase();
    if (design && design !== 'unpaired') params.design = design;
    const distribution = String(source.distribution || '').trim().toLowerCase();
    if (distribution && distribution !== 'normal') params.distribution = distribution;
    const alternative = String(source.alternative || '').trim().toLowerCase();
    if (alternative && alternative !== 'two-sided') params.alternative = alternative;
    const order = String(source.difference_order || '').trim().toLowerCase();
    if (order && order !== 'first_minus_second') params.difference_order = order;
    if (source.ci === true) params.ci = true;
    if (source.effect_sizes === true) params.effect_sizes = true;
    if (source.aicc === true) params.aicc = true;
    if (source.residuals === true) params.residuals = true;
    const diag = [];
    if (source.residual_heteroscedastic === true) diag.push('heteroscedastic');
    if (source.residual_normality === true) diag.push('normality');
    if (Array.isArray(source.residual_diagnostics) && source.residual_diagnostics.length) {
      params.residual_diagnostics = source.residual_diagnostics.slice();
    } else if ((source.residual_heteroscedastic !== undefined
      || source.residual_normality !== undefined) && diag.length) {
      params.residual_diagnostics = diag;
    }
    if (source.control) params.control = String(source.control).trim();
    if (source.series) params.series = source.series;
    if (source.figure !== undefined) params.figure = Boolean(source.figure);
    return params;
  }
  if (source.method === 'one_sample_test') {
    if (source.test) params.test = String(source.test).trim();
    if (source.pop_mean !== undefined && source.pop_mean !== null
        && String(source.pop_mean).trim() !== '') {
      const popMean = Number(source.pop_mean);
      if (Number.isFinite(popMean) && popMean !== 0) params.pop_mean = popMean;
    }
    const alternative = String(source.alternative || '').trim().toLowerCase();
    if (alternative && alternative !== 'two-sided') params.alternative = alternative;
    if (source.effect_sizes === true) params.effect_sizes = true;
    if (source.aicc === true) params.aicc = true;
    if (source.residuals === true) params.residuals = true;
    const diag = [];
    if (source.residual_heteroscedastic === true) diag.push('heteroscedastic');
    if (source.residual_normality === true) diag.push('normality');
    if (Array.isArray(source.residual_diagnostics) && source.residual_diagnostics.length) {
      params.residual_diagnostics = source.residual_diagnostics.slice();
    } else if ((source.residual_heteroscedastic !== undefined
      || source.residual_normality !== undefined) && diag.length) {
      params.residual_diagnostics = diag;
    }
    if (source.series) params.series = source.series;
    if (source.figure !== undefined) params.figure = Boolean(source.figure);
    return params;
  }
  if (source.method === 'anova') {
    const equalVar = source.equal_var !== false;
    params.equal_var = equalVar;
    const design = String(source.design || 'unpaired').trim().toLowerCase();
    if (design === 'paired') {
      params.design = 'paired';
      const rmMethod = String(source.rm_method || 'it_depends').trim().toLowerCase();
      if (rmMethod && rmMethod !== 'it_depends') params.rm_method = rmMethod;
      const rmVariance = String(source.rm_variance || 'restrict').trim().toLowerCase();
      if (rmVariance && rmVariance !== 'restrict') params.rm_variance = rmVariance;
      if (source.rm_initial === true) params.rm_initial = true;
      const rmDf = String(source.rm_df || 'satterthwaite').trim().toLowerCase();
      if (rmDf && rmDf !== 'satterthwaite') params.rm_df = rmDf;
      if (source.assume_sphericity === false) {
        params.assume_sphericity = false;
        const correction = String(source.sphericity_correction || 'gg').trim().toLowerCase();
        if (correction && correction !== 'gg') params.sphericity_correction = correction;
      }
      if (source.rm_post_hoc === true) {
        params.rm_post_hoc = true;
        const adjust = String(source.rm_post_hoc_adjust || 'tukey').trim().toLowerCase();
        if (adjust && adjust !== 'tukey') params.rm_post_hoc_adjust = adjust;
      }
    }
    const distribution = String(source.distribution || 'normal').trim().toLowerCase();
    if (distribution && distribution !== 'normal') params.distribution = distribution;
    const question = source.question || 'none';
    if (question !== 'none') {
      params.mc_question = question;
      const approach = String(source.mc_approach || 'hypothesis').trim().toLowerCase();
      if (approach !== 'hypothesis') params.mc_approach = approach;
      if (approach === 'fdr') {
        const fdrMethod = String(source.mc_fdr_method || 'bh').trim().toLowerCase();
        if (fdrMethod && fdrMethod !== 'bh') params.mc_fdr_method = fdrMethod;
        const q = Number(source.mc_fdr_q);
        if (source.mc_fdr_q !== undefined && source.mc_fdr_q !== ''
            && Number.isFinite(q) && q !== 5) params.mc_fdr_q = q;
      }
      if (source.mc_swap_direction === true) params.mc_swap_direction = true;
      if (source.mc_adjusted_p === false) params.mc_adjusted_p = false;
      const mcAlpha = Number(source.mc_alpha);
      if (source.mc_alpha !== undefined && source.mc_alpha !== ''
          && Number.isFinite(mcAlpha) && mcAlpha !== 0.05) params.mc_alpha = mcAlpha;
      if (question === 'control') {
        const control = source.mc_control !== undefined
          ? source.mc_control
          : source.control;
        if (control && String(control).trim()) {
          params.mc_control = String(control).trim();
        }
      }
      if (question === 'pairs') {
        const rawPairs = source.mc_pairs !== undefined ? source.mc_pairs : source.pairs;
        const pairsText = String(rawPairs || '').trim();
        if (pairsText) params.mc_pairs = pairsText;
      }
      if (approach === 'hypothesis' && question !== 'trend') {
        const allowed = mcTestOptions(question, equalVar).map(([code]) => code);
        const wanted = String(
          source.mc_test !== undefined && source.mc_test !== ''
            ? source.mc_test
            : (source.test || ''),
        ).trim();
        if (allowed.length) {
          params.mc_test = allowed.includes(wanted) ? wanted : allowed[0];
        }
      }
    }
    if (source.effect_sizes === true) params.effect_sizes = true;
    if (source.aicc === true) params.aicc = true;
    if (source.residuals === true) params.residuals = true;
    const diag = [];
    if (source.residual_heteroscedastic === true) diag.push('heteroscedastic');
    if (source.residual_normality === true) diag.push('normality');
    if (Array.isArray(source.residual_diagnostics) && source.residual_diagnostics.length) {
      params.residual_diagnostics = source.residual_diagnostics.slice();
    } else if ((source.residual_heteroscedastic !== undefined
      || source.residual_normality !== undefined) && diag.length) {
      params.residual_diagnostics = diag;
    }
    if (source.series) params.series = source.series;
    if (source.figure !== undefined) params.figure = Boolean(source.figure);
    return params;
  }
  /* b-1595：P1 七个新方法的参数分支（多列 / 成对 / 列联 / Time-Event 选择器）。 */
  if (P1_METHOD_PARAM_KEYS[source.method]) {
    P1_METHOD_PARAM_KEYS[source.method].forEach((key) => {
      const value = source[key];
      if (value === undefined || value === null || value === '') return;
      if (Array.isArray(value)) {
        const items = value.map((item) => String(item).trim()).filter(Boolean);
        if (items.length) params[key] = items;
        return;
      }
      if (typeof value === 'boolean') { params[key] = value; return; }
      if (typeof value === 'number') {
        if (Number.isFinite(value)) params[key] = value;
        return;
      }
      const text = String(value).trim();
      if (!text) return;
      if (key === 'variables' || key === 'columns') {
        const items = text.split(/[,，、;；\s]+/).map((item) => item.trim()).filter(Boolean);
        if (items.length) params[key] = items;
      } else if (P1_NUMBER_KEYS.includes(key)) {
        const num = Number(text);
        if (Number.isFinite(num)) params[key] = num;
      } else {
        params[key] = text;
      }
    });
    if (source.series) params.series = source.series;
    if (source.figure !== undefined) params.figure = Boolean(source.figure);
    return params;
  }
  /* b-1438：插件 LC50 probit 方法的参数分支（schema 标 probit_params，宿主不硬编码
   * 插件名）。series 缺省与 probit_entry 同口径；ntested_constant 与 ntested_series
   * 二选一（给常数后不再下发 series，后端两者同时给会报错）。 */
  const methodSchema = schemaFor(source.method);
  if (methodSchema && methodSchema.probit_params === true) {
    const text = (value) => String(
      value === undefined || value === null ? '' : value,
    ).trim();
    const ndeadSeries = text(source.ndead_series) || term('shell.acute.series_ndead', '死亡数');
    if (ndeadSeries) params.ndead_series = ndeadSeries;
    const constantText = text(source.ntested_constant);
    const constant = constantText === '' ? NaN : Number(constantText);
    if (constantText !== '' && Number.isFinite(constant) && constant > 0
        && constant === Math.floor(constant)) {
      params.ntested_constant = constant;
    } else {
      const ntestedSeries = text(source.ntested_series)
        || term('shell.acute.series_ntested', '受试数');
      if (ntestedSeries) params.ntested_series = ntestedSeries;
    }
    params.dose_column = text(source.dose_column) || 'group';
    const logText = text(source.log_base).toLowerCase();
    if (logText === 'e' || logText === 'ln' || logText === 'natural') {
      params.log_base = 'e';
    } else {
      const logNumber = logText === '' ? 10 : Number(logText);
      params.log_base = Number.isFinite(logNumber) && logNumber > 1 ? logNumber : 10;
    }
    const level = Number(source.level);
    params.level = Number.isFinite(level) && level > 0 && level < 1 ? level : 0.5;
    const timeoutText = text(source.timeout);
    const timeout = Number(timeoutText);
    if (timeoutText !== '' && Number.isFinite(timeout) && timeout > 0 && timeout <= 600) {
      params.timeout = timeout;
    }
    if (source.figure !== undefined) params.figure = Boolean(source.figure);
    if (source.series) params.series = source.series;
    return params;
  }
  if (source.method === 'linear_regression') {
    if (source.invert_y !== undefined && source.invert_y !== null
        && String(source.invert_y).trim() !== '') {
      params.invert_y = String(source.invert_y).trim();
    }
    if (source.series) params.series = source.series;
    if (source.figure !== undefined) params.figure = Boolean(source.figure);
    return params;
  }
  if (source.test) params.test = source.test;
  if (source.model) params.model = source.model;
  if (source.control) params.control = String(source.control).trim();
  if (source.reference) params.reference = String(source.reference).trim();
  if (source.series) params.series = source.series;
  if (source.figure !== undefined) params.figure = Boolean(source.figure);
  return params;
}

/**
 * b-1138：对话框确认路径的 b-1134 新控件 → buildParams 入参（纯函数）。
 *
 * `values` 为当前对话框值（DOM 读取或 state.dialogValues 解析后），`touched` 记录
 * 用户改动过的 key。非默认/显式规则与 buildParams 一致：缺省不传新键，旧请求 params
 * 逐字不变；残差诊断在默认「异方差勾选、正态性不勾」且未触碰残差控件时不写键，
 * 勾正态性 / 改动异方差 / 勾残差数据后按当前勾选状态下发 residual_diagnostics。
 * 非 ANOVA 方法返回空对象。
 */
export function dialogNewParamsInput(method, rawValues, touched) {
  const values = rawValues || {};
  if (P1_METHOD_PARAM_KEYS[method]) {
    const out = {};
    P1_METHOD_PARAM_KEYS[method].forEach((key) => {
      if (values[key] !== undefined && values[key] !== null) out[key] = values[key];
    });
    return out;
  }
  if (method !== 'anova' && method !== 't_test' && method !== 'one_sample_test') {
    return {};
  }
  const touchedKeys = touched || {};
  const residualsOn = values.residuals === true;
  const heteroOn = values.residual_heteroscedastic !== false;
  const normalityOn = values.residual_normality === true;
  const diagExplicit = residualsOn || normalityOn
    || values.residual_heteroscedastic === false
    || Boolean(touchedKeys.residual_heteroscedastic || touchedKeys.residual_normality);
  const diagInput = () => {
    const out = {};
    if (diagExplicit) {
      out.residual_heteroscedastic = heteroOn;
      out.residual_normality = normalityOn;
    }
    return out;
  };
  if (method === 'anova') {
    const approach = String(values.mc_approach || 'hypothesis');
    const input = {
      distribution: values.distribution,
      mc_approach: values.mc_approach,
      mc_fdr_method: values.mc_fdr_method,
      mc_fdr_q: values.mc_fdr_q,
      mc_swap_direction: values.mc_swap_direction === true,
      mc_adjusted_p: approach === 'hypothesis' ? values.mc_adjusted_p : undefined,
      mc_alpha: values.mc_alpha,
      mc_pairs: values.mc_pairs,
      effect_sizes: values.effect_sizes === true,
      aicc: values.aicc === true,
      residuals: residualsOn,
      ...diagInput(),
    };
    const design = String(values.design || 'unpaired').trim().toLowerCase();
    if (design === 'paired') {
      input.design = 'paired';
      const rmMethod = String(values.rm_method || 'it_depends').trim().toLowerCase();
      if (rmMethod && rmMethod !== 'it_depends') input.rm_method = rmMethod;
      const rmVariance = String(values.rm_variance || 'restrict').trim().toLowerCase();
      if (rmVariance && rmVariance !== 'restrict') input.rm_variance = rmVariance;
      if (values.rm_initial === true) input.rm_initial = true;
      const rmDf = String(values.rm_df || 'satterthwaite').trim().toLowerCase();
      if (rmDf && rmDf !== 'satterthwaite') input.rm_df = rmDf;
      if (values.assume_sphericity === false) {
        input.assume_sphericity = false;
        const correction = String(values.sphericity_correction || 'gg').trim().toLowerCase();
        if (correction && correction !== 'gg') input.sphericity_correction = correction;
      }
      if (values.rm_post_hoc === true) {
        input.rm_post_hoc = true;
        const adjust = String(values.rm_post_hoc_adjust || 'tukey').trim().toLowerCase();
        if (adjust && adjust !== 'tukey') input.rm_post_hoc_adjust = adjust;
      }
    }
    return input;
  }
  if (method === 't_test') {
    const input = {};
    if (values.ci === true) input.ci = true;
    const design = String(values.design || 'unpaired').trim().toLowerCase();
    if (design && design !== 'unpaired') input.design = design;
    const distribution = String(values.distribution || 'normal').trim().toLowerCase();
    if (distribution && distribution !== 'normal') input.distribution = distribution;
    const alternative = String(values.alternative || 'two-sided').trim().toLowerCase();
    if (alternative && alternative !== 'two-sided') input.alternative = alternative;
    const order = String(values.difference_order || 'first_minus_second').trim().toLowerCase();
    if (order && order !== 'first_minus_second') input.difference_order = order;
    if (values.effect_sizes === true) input.effect_sizes = true;
    if (values.aicc === true) input.aicc = true;
    if (residualsOn) input.residuals = true;
    return { ...input, ...diagInput() };
  }
  // one_sample_test
  const input = {};
  if (values.pop_mean !== undefined && values.pop_mean !== null
      && String(values.pop_mean).trim() !== '') {
    const popMean = Number(values.pop_mean);
    if (Number.isFinite(popMean) && popMean !== 0) input.pop_mean = popMean;
  }
  const alternative = String(values.alternative || 'two-sided').trim().toLowerCase();
  if (alternative && alternative !== 'two-sided') input.alternative = alternative;
  if (values.effect_sizes === true) input.effect_sizes = true;
  if (values.aicc === true) input.aicc = true;
  if (residualsOn) input.residuals = true;
  return { ...input, ...diagInput() };
}

/* b-1595：P1 七个新方法的对话框控件 → params 键（schema 与后端 param_keys 同源）。 */
const P1_METHOD_PARAM_KEYS = {
  correlation: ['test', 'variables', 'alternative', 'exclude_incomplete'],
  contingency: ['test', 'columns', 'correction', 'alternative'],
  roc_curve: ['negative_group', 'positive_group', 'report_results_as', 'ci_method'],
  bland_altman: ['method_a_series', 'method_b_series', 'diff_order'],
  identify_outliers: ['test', 'q', 'max_iterations'],
  simple_logistic_regression: ['roc_curve'],
  deming_regression: ['sd_type', 'x_sd', 'y_sd', 'y_ci', 'y_ci_x'],
};
const P1_NUMBER_KEYS = ['q', 'max_iterations', 'x_sd', 'y_sd', 'y_ci_x'];

/** 运行请求体（纯函数）：契约 {path, method, record_ids, exp?, params} 不变。 */
export function buildRunPayload(input) {
  const source = input || {};
  const payload = {
    path: source.path,
    method: source.method,
    record_ids: (source.recordIds || []).slice(),
    params: source.params || {},
  };
  if (source.exp) payload.exp = source.exp;
  return payload;
}

/** 数据表请求体：shape / series 只影响主区表格，不碰分析运行契约。 */
export function buildTableRequest(input) {
  const source = input || {};
  const payload = {
    path: source.path,
    record_ids: (source.recordIds || []).slice(),
    shape: source.shape,
  };
  if (source.exp) payload.exp = source.exp;
  if (source.series) payload.series = source.series;
  // b-868：实测 / 派生各自选指标；服务端按 kind 分开投影。
  const byKind = source.seriesByKind || {};
  if (byKind.measured || byKind.derived) {
    payload.series_by_kind = {
      measured: byKind.measured || '',
      derived: byKind.derived || '',
    };
  }
  return payload;
}

/** 表型切换器：三种表型都画出来；不可用的标「（不可用）」但不隐藏。 */
export function shapeTabsHtml(shapes, activeId) {
  return TABLE_SHAPES.map((shape) => {
    const option = (shapes || []).find((item) => item.id === shape.id);
    const unavailable = Boolean(option && option.available === false);
    const checked = shape.id === activeId ? ' checked' : '';
    return `<label class="analysis-shape-option${unavailable ? ' unavailable' : ''}">`
      + `<input type="radio" name="analysis-table-type" value="${shape.id}"${checked}>`
      + ` ${escapeHtml(shape.label)}${unavailable ? term('analysis.l909_90') : ''}</label>`;
  }).join('');
}

/** 多张数据表的切换条（只有一张时不画）。 */
export function tableTabsHtml(tables, activeIndex) {
  if (!tables || tables.length < 2) return '';
  return tables.map((table, index) =>
    `<button type="button" class="analysis-table-tab${index === activeIndex ? ' active' : ''}"`
    + ` data-table-index="${index}">${escapeHtml(table.title)}</button>`).join('');
}

/** 数据表网格：列标题（不带单位）；XY 另有一行 Y1..Yk 子列；空格子留白。 */
export function tableGridHtml(data) {
  const source = data || {};
  const header = source.header || [];
  if (!header.length) {
    return msg('analysis.l926_0');
  }
  const sub = source.subheader || [];
  const headTop = `<tr>${header.map((cell) => `<th>${escapeHtml(cell)}</th>`).join('')}</tr>`;
  const headSub = sub.length
    ? `<tr>${sub.map((cell) => `<th>${escapeHtml(cell)}</th>`).join('')}</tr>`
    : '';
  const rows = (source.rows || []).map((row) => `<tr>${row.map((cell) => {
    if (cell === null || cell === undefined || cell === '') {
      return '<td class="empty"></td>';
    }
    return `<td>${escapeHtml(typeof cell === 'number' ? fmt(cell) : cell)}</td>`;
  }).join('')}</tr>`).join('');
  return `<table class="analysis-data-table"><thead>${headTop}${headSub}</thead>`
    + `<tbody>${rows}</tbody></table>`;
}

/** 一张数据表的指标下拉（b-868）：分组表空值 = 全部指标，其余 = 单指标可留空。 */
export function seriesSelectHtml(entry, shape) {
  const source = entry || {};
  const kind = source.kind === 'derived' ? 'derived' : 'measured';
  const names = Array.isArray(source.series) ? source.series : [];
  const selected = source.selected || '';
  const placeholder = shape === 'grouped' ? term('analysis.l949_0') : msg('analysis.l949_1');
  const options = [`<option value="">${escapeHtml(placeholder)}</option>`]
    .concat(names.map((name) => (
      `<option value="${escapeHtml(name)}"${name === selected ? ' selected' : ''}>`
      + `${escapeHtml(name)}</option>`
    )))
    .join('');
  return msg('analysis.l956_0')
    + `<select data-series-kind="${kind}" id="analysis-series-${kind}">`
    + `${options}</select></label>`;
}

/**
 * 实测表与派生表分开渲染（b-868）：两张表各有自己的标题与指标下拉。
 *
 * 服务端把两类行分在 ``tables[]`` 里（``kind`` = ``measured`` / ``derived``）；
 * 旧响应没有 ``tables`` 时回落到单张表，不再把派生值编进实测表的列名。
 */
export function dataTablesHtml(data, kindLabels) {
  const source = data || {};
  let tables = Array.isArray(source.tables) ? source.tables.slice() : [];
  if (!tables.length && (source.header || []).length) {
    tables = [{ kind: 'measured', ...source }];
  }
  if (!tables.length) {
    return msg('analysis.l974_0');
  }
  const labels = kindLabels || {};
  return tables.map((entry) => {
    const kind = entry.kind === 'derived' ? 'derived' : 'measured';
    const label = labels[kind]
      || (kind === 'derived' ? term('analysis.l980_0') : term('analysis.l980_1'));
    const body = entry.available === false
      ? '<p class="muted analysis-table-empty">'
        + `${escapeHtml(entry.reason || msg('analysis.l983_90'))}</p>`
      : tableGridHtml(entry);
    const unit = entry.unit
      ? msg('analysis.l986_0', { unit: escapeHtml(entry.unit) })
      : '';
    return `<section class="analysis-data-block" data-kind="${kind}">`
      + '<div class="analysis-data-block-head">'
      + `<h4 class="analysis-subhead">${escapeHtml(label)}</h4>`
      + seriesSelectHtml(entry, source.shape)
      + `${unit}</div>${body}</section>`;
  }).join('');
}

/** 自动表型：优先用后端建议（有剂量走 XY，只有分组走列表）。 */
export function autoShape(options) {
  const source = options || {};
  if (source.suggested) return source.suggested;
  const available = (source.shapes || []).find((item) => item.available);
  return available ? available.id : 'wide';
}

/** 当前表型不可用时的中文原因（后端原样给）；可用返回空串。 */
export function shapeUnavailableReason(shapes, activeId) {
  const item = (shapes || []).find((shape) => shape.id === activeId);
  if (!item || item.available) return '';
  return item.reason || msg('analysis.l1008_0');
}

/** 结果标签页的身份：同一方法 + 同一批记录复用同一个标签。 */
export function resultTabKey(method, recordIds) {
  const ids = (recordIds || []).map(String).sort();
  return `${method}::${ids.join(',')}`;
}

/** 结果标签页标题：「分析结果 · <方法名> · <记录名>」。 */
export function resultTabTitle(methodLabel, recordsLabel) {
  return msg('analysis.l1019_0', { methodLabel: methodLabel || term('analysis.l1019_90'), recordsLabel: recordsLabel || term('analysis.l1019_90_1') });
}

/**
 * 结果标签页的打开参数（纯函数）：同一 key 已开 → 切过去（不 forceNew），
 * 否则强制新开一个标签，不替换当前分析页。
 */
export function resultTabOpenOptions(tabs, key, title) {
  const exists = (tabs || []).some(
    (tab) => tab.view === 'analysis-result' && tab.key === key,
  );
  return { key, title, forceNew: !exists };
}

/** 记录名（标签页标题用）：摘要优先，其次类型，最后记录 id。 */
export function recordTitle(item) {
  const source = item || {};
  return source.summary || source.kind || source.record_id || '';
}

/* ---------------- 数据表状态与渲染 ---------------- */

function newTable() {
  state.tableSeq += 1;
  return {
    id: state.tableSeq,
    title: msg('analysis.l1045_0', { tableSeq: state.tableSeq }),
    shape: 'wide',
    auto: true,
    selected: new Set(),
    //: 实测 / 派生各自一个指标选择（b-868）；``series`` 保留实测值给旧调用方。
    seriesByKind: { measured: '', derived: '' },
    series: '',
    options: [],
    suggested: 'wide',
    data: null,
    message: '',
    seq: 0,
  };
}

function activeTable() {
  return state.tables[state.activeTable] || null;
}

/**
 * b-615：把当前分析页的选区 / 表型 / 指标发布给插件（只读快照）。
 * 插件经 slot ctx 的 ``context()`` 读；宿主不预设插件拿它做什么。
 */
function cloneData(value) {
  if (value == null) return null;
  if (typeof structuredClone === 'function') {
    try {
      return structuredClone(value);
    } catch (_) {
      /* 非可克隆值走 JSON 兜底。 */
    }
  }
  return JSON.parse(JSON.stringify(value));
}

function publishContext(host) {
  const table = activeTable();
  const appState = (host && host.app && host.app.state) || {};
  setViewContext('analysis', Object.freeze({
    project: appState.project || null,
    exp: appState.exp || null,
    recordIds: table ? Array.from(table.selected) : [],
    shape: table ? table.shape : 'wide',
    series: table ? table.series : '',
    table: table && table.data ? cloneData(table.data) : null,
    /* b-757：插件导出 SVG 需要 analysisId；前端只传 id，后端经 read_analysis
       在项目内读 figures/，不接收任何前端给的路径。analysisRecordIds 与它
       配套发布：导出时 xlsx 与 SVG 都取这一批记录，不用当前勾选。 */
    analysisId: state.analysisId || null,
    analysisRecordIds: state.analysisRecordIds ? state.analysisRecordIds.slice() : null,
  }));
}

function labelOf(host, code, fallback) {
  const labels = host && host.app && host.app.state ? host.app.state.labels : null;
  const entry = labels && labels[code];
  return entry && entry.zh ? entry.zh : fallback;
}

function renderDataTable(host) {
  const table = activeTable();
  const switchBox = byId('analysis-table-switch');
  if (switchBox) {
    switchBox.innerHTML = shapeTabsHtml(table ? table.options : [], table ? table.shape : 'wide');
  }
  const tabsBox = byId('analysis-table-tabs');
  if (tabsBox) tabsBox.innerHTML = tableTabsHtml(state.tables, state.activeTable);
  const unit = byId('analysis-unit-line');
  if (unit) {
    unit.textContent = table && table.data && table.data.unit
      ? msg('analysis.l1115_0', { unit: table.data.unit })
      : '';
  }
  const hostBox = byId('analysis-table-host');
  if (hostBox) {
    hostBox.innerHTML = table && table.data
      ? dataTablesHtml(table.data, {
        measured: labelOf(host, 'analysis.table.measured', '实测'),
        derived: labelOf(host, 'analysis.table.derived', '派生'),
      })
      : msg('analysis.l1125_0');
  }
  const message = byId('analysis-table-message');
  if (message) {
    const reason = table
      ? (table.message || shapeUnavailableReason(table.options, table.shape))
      : '';
    message.textContent = reason;
    message.className = 'muted' + (reason ? ' error' : '');
  }
  publishContext(host);
}

function recordLabel(item) {
  const parts = [item.date || '', item.kind || ''];
  if (item.summary) parts.push(String(item.summary).slice(0, 24));
  parts.push(`${item.row_count == null ? '?' : item.row_count} 行`);
  return parts.filter(Boolean).join(' · ');
}

function fillRecordList(host, items) {
  const box = byId('analysis-record-list');
  if (!box) return;
  const table = activeTable();
  box.innerHTML = '';
  if (!items.length) {
    box.className = 'muted';
    box.textContent = msg('analysis.l1152_0');
    return;
  }
  box.className = 'analysis-record-list';
  items.forEach((item) => {
    const row = document.createElement('label');
    row.className = 'analysis-record-item';
    const boxEl = document.createElement('input');
    boxEl.type = 'checkbox';
    boxEl.value = item.record_id;
    boxEl.checked = Boolean(table && table.selected.has(item.record_id));
    boxEl.addEventListener('change', () => {
      if (!table) return;
      if (boxEl.checked) table.selected.add(item.record_id);
      else table.selected.delete(item.record_id);
      publishContext(host);
      /* b-868：换了记录就清掉实测 / 派生各自的指标选择，选项由表接口按记录下发。 */
      resetSeries(table);
      refreshTable(host, table);
    });
    const text = document.createElement('span');
    text.textContent = recordLabel(item);
    row.appendChild(boxEl);
    row.appendChild(text);
    box.appendChild(row);
  });
}

/** b-868：实测 / 派生各自的指标选择清空；选项改由表接口的 ``tables[].series`` 给。 */
function resetSeries(table) {
  table.seriesByKind = { measured: '', derived: '' };
  table.series = '';
}

async function refreshTable(host, table) {
  const ids = Array.from(table.selected);
  if (!ids.length) {
    table.data = null;
    table.options = [];
    table.message = msg('analysis.l1191_0');
    renderDataTable(host);
    return;
  }
  const seq = ++table.seq;
  table.message = msg('analysis.l1196_0');
  renderDataTable(host);
  try {
    const body = await host.app.api('/api/analysis/table', host.app.postOptions(
      buildTableRequest({
        path: host.app.state.project,
        exp: host.app.state.exp,
        recordIds: ids,
        shape: table.shape,
        series: table.series,
        seriesByKind: table.seriesByKind,
      }),
    ));
    if (seq !== table.seq) return;
    const data = (body && body.data) || {};
    table.options = data.shapes || [];
    table.suggested = data.suggested || 'wide';
    table.data = data;
    table.message = '';
    if (table.auto) {
      table.auto = false;
      const next = autoShape({ suggested: data.suggested });
      if (next && next !== table.shape) {
        table.shape = next;
        renderDataTable(host);
        refreshTable(host, table);
        return;
      }
    }
  } catch (error) {
    if (seq !== table.seq) return;
    table.data = null;
    table.message = analysisErrorText(error) || msg('analysis.l1228_0', { message: error.message });
  }
  renderDataTable(host);
}

function switchTable(host, index) {
  if (index < 0 || index >= state.tables.length) return;
  state.activeTable = index;
  const table = activeTable();
  fillRecordList(host, state.records || []);
  if (table && table.selected.size) refreshTable(host, table);
  else renderDataTable(host);
}

function addTable(host) {
  state.tables.push(newTable());
  state.activeTable = state.tables.length - 1;
  fillRecordList(host, state.records || []);
  renderDataTable(host);
  setMessage(host, msg('analysis.l1247_0', { title: activeTable().title }));
}

/* ---------------- 分析模态对话框 ---------------- */

function methodLabel(key) {
  const item = state.availableMethods.find((entry) => entry.key === key);
  return item && item.description ? item.description : key;
}

const RECENT_STORAGE_KEY = 'toxlib.analysis.recent';
const COLLAPSED_STORAGE_KEY = 'toxlib.analysis.collapsed';

function storageRead(key, fallback) {
  try {
    if (typeof localStorage === 'undefined') return fallback;
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw);
  } catch (_error) {
    return fallback;
  }
}

function storageWrite(key, value) {
  try {
    if (typeof localStorage === 'undefined') return;
    localStorage.setItem(key, JSON.stringify(value));
  } catch (_error) {
    /* 无存储权限 / 配额满：忽略，界面照常工作。 */
  }
}

function loadRecentMethods() {
  const list = storageRead(RECENT_STORAGE_KEY, []);
  return Array.isArray(list)
    ? list.filter((item) => typeof item === 'string' && item).slice(0, 3)
    : [];
}

function loadCollapsedGroups() {
  const value = storageRead(COLLAPSED_STORAGE_KEY, {});
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
}

function rememberRecentMethod(key) {
  const current = state.recentMethods.length ? state.recentMethods : loadRecentMethods();
  state.recentMethods = pushRecentMethod(current, key);
  storageWrite(RECENT_STORAGE_KEY, state.recentMethods);
}

function renderDialogLibrary() {
  const html = dialogLibraryHtml(
    state.availableMethods,
    state.method,
    state.methodFilter,
    { recentKeys: state.recentMethods, collapsedGroups: state.collapsedGroups },
  );
  const box = byId('analysis-lib-list');
  if (box) box.innerHTML = html;
  const message = byId('analysis-lib-message');
  if (message) {
    let text = state.methodsMessage;
    if (!text && !state.availableMethods.length) text = msg('analysis.l1264_0');
    if (!text && state.methodFilter && !html.includes('type="radio"')) {
      text = term('analysis.l1266_0');
    }
    message.textContent = text;
    message.className = text && state.methodsMessage ? 'muted error' : 'muted';
  }
}

/** b-1114 / b-1128：复位当前分析方法的默认选项（每次打开对话框 / 切换方法时调用）。 */
function resetMethodDefaults() {
  state.equalVar = true;
  state.mcQuestion = state.method === 'anova' ? 'none' : 'all';
  state.dialogValues = {};
  state.dialogTouched = {};
  state.paramTab = 'design';
}

function currentDialogValues(method) {
  return resolveDialogValues(method, state.dialogValues);
}

function syncConfidenceHint() {
  const input = byId('analysis-confidence');
  const hint = byId('analysis-confidence-hint');
  if (!input || !hint) return;
  const alpha = confidenceToAlpha(input.value);
  hint.textContent = msg('analysis.l1316_0', { value: fmt(input.value, 6), alpha: fmt(alpha, 6) });
}

function filterDialogTerms(query) {
  const body = byId('analysis-terms-body');
  if (!body) return;
  const details = body.querySelector('details.view-glossary');
  if (!details) return;
  const needle = String(query || '').trim().toLowerCase();
  let shown = 0;
  details.querySelectorAll('dt[data-glossary-text]').forEach((dt) => {
    const match = !needle || String(dt.dataset.glossaryText || '').includes(needle);
    dt.hidden = !match;
    let dd = dt.nextElementSibling;
    while (dd && dd.tagName === 'DD') {
      dd.hidden = !match;
      dd = dd.nextElementSibling;
    }
    if (match) shown += 1;
  });
  const empty = details.querySelector('[data-glossary-empty]');
  if (empty) empty.hidden = shown > 0;
  const clear = details.querySelector('[data-glossary-clear]');
  if (clear) clear.hidden = !needle;
}

function bindDialogTermsSearch() {
  const body = byId('analysis-terms-body');
  if (!body) return;
  const input = body.querySelector('[data-glossary-search]');
  if (input) {
    input.addEventListener('input', () => filterDialogTerms(input.value));
  }
  const clear = body.querySelector('[data-glossary-clear]');
  if (clear) {
    clear.addEventListener('click', () => {
      if (input) {
        input.value = '';
        filterDialogTerms('');
        input.focus();
      }
    });
  }
}

function renderDialogTerms(method, values) {
  const body = byId('analysis-terms-body');
  if (!body) return;
  const codes = dialogTermCodes(method, state.paramTab, values);
  const labels = (appState && appState.labels) || {};
  body.innerHTML = glossaryCodesHtml(codes, labels, {
    view: 'analysis-dialog',
    detailsClass: 'view-glossary analysis-terms-list',
    open: true,
    searchCode: 'analysis.terms.search',
    clearCode: 'analysis.terms.clear',
    emptyCode: 'analysis.terms.empty',
    showEmpty: true,
    includeHelp: true,
  });
  bindDialogTermsSearch();
  const drawer = byId('analysis-terms-drawer');
  if (drawer) drawer.hidden = !state.termsOpen;
  const toggle = byId('analysis-terms-toggle');
  if (toggle) {
    toggle.textContent = term('analysis.terms.toggle', '');
    toggle.setAttribute('aria-expanded', state.termsOpen ? 'true' : 'false');
    toggle.setAttribute('aria-label', msg('analysis.terms.toggle_aria'));
  }
  const title = byId('analysis-terms-title');
  if (title) title.textContent = term('analysis.terms.title', '');
  const close = byId('analysis-terms-close');
  if (close) {
    close.textContent = term('analysis.terms.close', '');
    close.setAttribute('aria-label', msg('analysis.terms.close_aria'));
  }
}

function renderDialogSummary(method, values) {
  const box = byId('analysis-impact-summary');
  if (!box) return;
  box.textContent = dialogSummaryHtml(method, values);
}

/** 当前数据表里可选的 series 名（多列 / 成对 / 列联选择器用）。 */
function dialogColumnNames() {
  const table = activeTable();
  const data = table && table.data;
  const names = [];
  const add = (value) => {
    const text = String(value === undefined || value === null ? '' : value).trim();
    if (text && !names.includes(text)) names.push(text);
  };
  const tables = data && Array.isArray(data.tables) ? data.tables : [];
  tables.forEach((entry) => (entry.series || []).forEach(add));
  if (!names.length && data && Array.isArray(data.series)) data.series.forEach(add);
  if (!names.length && table && table.series) add(table.series);
  return names;
}

function renderDialogParams() {
  const method = state.method;
  const tabs = dialogTabs(method);
  if (!tabs.some((tab) => tab.id === state.paramTab)) {
    state.paramTab = tabs.length ? tabs[0].id : 'design';
  }
  const resolved = currentDialogValues(method);
  state.dialogValues = resolved;
  const tabsBox = byId('analysis-param-tabs');
  if (tabsBox) tabsBox.innerHTML = dialogTabsHtml(method, state.paramTab);
  Object.keys(PANE_IDS).forEach((tabId) => {
    const pane = byId(PANE_IDS[tabId]);
    if (!pane) return;
    const has = tabs.some((tab) => tab.id === tabId);
    pane.hidden = !has || tabId !== state.paramTab;
    pane.innerHTML = has ? methodTabHtml(method, tabId, resolved, { columns: dialogColumnNames() }) : '';
  });
  setParamTab();
  renderDialogSummary(method, resolved);
  renderDialogTerms(method, resolved);
  syncConfidenceHint();
}

function setParamTab() {
  const tabs = document.querySelectorAll('#analysis-param-tabs [data-param-tab]');
  tabs.forEach((tab) => {
    const active = tab.dataset.paramTab === state.paramTab;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  Object.keys(PANE_IDS).forEach((tabId) => {
    const pane = byId(PANE_IDS[tabId]);
    if (!pane) return;
    if (!pane.innerHTML.trim()) {
      pane.hidden = true;
      return;
    }
    pane.hidden = tabId !== state.paramTab;
  });
}

function updateDialogLive() {
  const method = state.method;
  const values = currentDialogValues(method);
  renderDialogSummary(method, values);
  renderDialogTerms(method, values);
  syncConfidenceHint();
}

function collectMultiValue(key) {
  const dialog = byId('analysis-dialog');
  if (!dialog) return [];
  const nodes = dialog.querySelectorAll('[data-dialog-multi="1"][data-dialog-key="' + key + '"]');
  const out = [];
  nodes.forEach((el) => {
    if (el.type === 'checkbox') {
      if (el.checked) out.push(el.value);
    } else {
      String(el.value || '').split(/[,，、;；\s]+/).map((item) => item.trim())
        .filter(Boolean).forEach((item) => { if (!out.includes(item)) out.push(item); });
    }
  });
  return out;
}

function onDialogControlInput(event) {
  const target = event.target;
  if (!target || !target.dataset || !target.dataset.dialogKey) return;
  if (target.type === 'checkbox') return;
  if (target.dataset.dialogMulti === '1') {
    state.dialogValues[target.dataset.dialogKey] = collectMultiValue(target.dataset.dialogKey);
    markDialogTouched(target.dataset.dialogKey);
    updateDialogLive();
    return;
  }
  state.dialogValues[target.dataset.dialogKey] = target.value;
  markDialogTouched(target.dataset.dialogKey);
  updateDialogLive();
}

function onDialogControlChange(event) {
  const target = event.target;
  if (!target || !target.dataset || !target.dataset.dialogKey) return;
  const key = target.dataset.dialogKey;
  if (target.dataset.dialogMulti === '1') {
    state.dialogValues[key] = target.type === 'checkbox'
      ? collectMultiValue(key)
      : String(target.value || '').split(/[,，、;；\s]+/).map((item) => item.trim()).filter(Boolean);
    markDialogTouched(key);
    updateDialogLive();
    return;
  }
  const value = target.type === 'checkbox' ? Boolean(target.checked) : target.value;
  state.dialogValues[key] = value;
  markDialogTouched(key);
  if (key === 'equal_var') state.equalVar = Boolean(value);
  if (key === 'mc_question') state.mcQuestion = String(value);
  if (key === 'mc_test') state.dialogValues.mc_test = String(value);
  // b-1138：mc_approach 控制 FDR 算法 / Q / 校正 P 的 visible_when，切换后必须重渲染页签。
  // b-1144：design / distribution / assume_sphericity / rm_post_hoc / rm_method 控制新控件联动。
  if (key === 'equal_var' || key === 'mc_question' || key === 'mc_approach'
      || key === 'figure_type' || key === 'design' || key === 'distribution'
      || key === 'assume_sphericity' || key === 'rm_post_hoc' || key === 'rm_method') {
    renderDialogParams();
  } else {
    updateDialogLive();
  }
}

function markDialogTouched(key) {
  if (key) state.dialogTouched[key] = true;
}

function readDialogDomIntoState() {
  const dialog = byId('analysis-dialog');
  if (!dialog) return;
  const defaults = methodDefaults(state.method);
  const multiChecked = {};
  dialog.querySelectorAll('[data-dialog-key]').forEach((el) => {
    const key = el.dataset.dialogKey;
    if (!key) return;
    if (el.dataset.dialogMulti === '1') {
      if (el.type === 'checkbox') {
        if (!multiChecked[key]) multiChecked[key] = [];
        if (el.checked) multiChecked[key].push(el.value);
        state.dialogValues[key] = multiChecked[key].slice();
      } else {
        state.dialogValues[key] = String(el.value || '')
          .split(/[,，、;；\s]+/).map((item) => item.trim()).filter(Boolean);
      }
      const defaults = methodDefaults(state.method);
      if (Object.prototype.hasOwnProperty.call(defaults, key)
          && JSON.stringify(defaults[key] || []) !== JSON.stringify(state.dialogValues[key] || [])) {
        state.dialogTouched[key] = true;
      }
      return;
    }
    let value;
    if (el.type === 'checkbox') value = Boolean(el.checked);
    else if (el.type === 'number') {
      value = el.value === '' || el.value === null ? '' : Number(el.value);
    } else value = el.value;
    state.dialogValues[key] = value;
    // b-1138：DOM 直改（不经事件）也登记 dirty；与 schema 默认不同即视为显式选择。
    if (Object.prototype.hasOwnProperty.call(defaults, key)
        && String(defaults[key]) !== String(value)) {
      state.dialogTouched[key] = true;
    }
  });
}

function openAnalysisDialog(host) {
  // b-1430：运行中拒绝重入（对话框保持打开等待结果，不叠开新一次）。
  if (state.running) return;
  const table = activeTable();
  if (!table) {
    setMessage(host, msg('analysis.l1334_0'), true);
    return;
  }
  if (!table.selected.size) {
    setMessage(host, msg('analysis.l1338_0'), true);
    return;
  }
  state.methodFilter = '';
  state.recentMethods = loadRecentMethods();
  state.collapsedGroups = loadCollapsedGroups();
  state.termsOpen = false;
  const search = byId('analysis-lib-search');
  if (search) search.value = '';
  if (!state.method) {
    state.method = pickDefaultMethod(state.availableMethods);
  }
  // b-1114：每次打开都复位方法默认值，不残留上次未提交的选择。
  resetMethodDefaults();
  setDialogMessage('');
  const drawer = byId('analysis-terms-drawer');
  if (drawer) drawer.hidden = true;
  renderDialogLibrary();
  renderDialogParams();
  const dialog = byId('analysis-dialog');
  if (dialog) dialog.showModal();
}

function buildDialog(host) {
  const dialog = byId('analysis-dialog');
  if (!dialog) return;
  const list = byId('analysis-lib-list');
  if (list) {
    list.addEventListener('change', (event) => {
      const target = event.target;
      if (!target || (target.name !== 'analysis-method' && target.name !== 'analysis-method-recent')) return;
      state.method = target.value;
      resetMethodDefaults();
      rememberRecentMethod(state.method);
      renderDialogLibrary();
      renderDialogParams();
    });
    list.addEventListener('toggle', (event) => {
      const details = event.target && event.target.closest
        ? event.target.closest('details.analysis-group-details')
        : null;
      if (!details) return;
      const group = details.dataset.group || '';
      if (!group) return;
      state.collapsedGroups[group] = !details.open;
      storageWrite(COLLAPSED_STORAGE_KEY, state.collapsedGroups);
    }, true);
  }
  const search = byId('analysis-lib-search');
  if (search) {
    search.addEventListener('input', () => {
      state.methodFilter = search.value;
      renderDialogLibrary();
    });
  }
  const tabs = byId('analysis-param-tabs');
  if (tabs) {
    tabs.addEventListener('click', (event) => {
      const tab = event.target.closest('[data-param-tab]');
      if (!tab) return;
      state.paramTab = tab.dataset.paramTab;
      setParamTab();
      renderDialogTerms(state.method, currentDialogValues(state.method));
    });
  }
  const panes = byId('analysis-param-panes');
  if (panes) {
    /* capture 阶段监听：程序化派发的非冒泡 change/input 事件也能收到。 */
    panes.addEventListener('input', onDialogControlInput, true);
    panes.addEventListener('change', onDialogControlChange, true);
  }
  const termsToggle = byId('analysis-terms-toggle');
  if (termsToggle) {
    termsToggle.addEventListener('click', () => {
      state.termsOpen = !state.termsOpen;
      renderDialogTerms(state.method, currentDialogValues(state.method));
    });
  }
  const termsClose = byId('analysis-terms-close');
  if (termsClose) {
    termsClose.addEventListener('click', () => {
      state.termsOpen = false;
      renderDialogTerms(state.method, currentDialogValues(state.method));
    });
  }
  const ok = byId('analysis-dialog-ok');
  if (ok) ok.addEventListener('click', () => confirmDialog(host));
}

function confirmDialog(host) {
  // b-1430：运行中拒绝重入（单飞守卫）。
  if (state.running) return;
  readDialogDomIntoState();
  const fail = (text) => {
    setDialogMessage(text, true);
  };
  if (!state.method) {
    fail(msg('analysis.l1400_0'));
    return;
  }
  const values = currentDialogValues(state.method);
  state.equalVar = values.equal_var !== false;
  state.mcQuestion = String(values.mc_question || (state.method === 'anova' ? 'none' : 'all'));
  if (state.method === 'multiple_comparison' && !mcSupported(state.mcQuestion)) {
    fail(msg('analysis.l1404_0'));
    return;
  }
  if (state.method === 'anova') {
    const question = state.mcQuestion || 'none';
    if (question !== 'none'
      && !['all', 'control', 'pairs', 'trend'].includes(question)) {
      fail(msg('analysis.mc.anova_unsupported'));
      return;
    }
    if (question === 'pairs' && !String(values.mc_pairs || '').trim()) {
      fail(msg('analysis.mc.pairs_required'));
      return;
    }
  }
  const table = activeTable();
  if (!table || !table.selected.size) {
    fail(msg('analysis.l1409_0'));
    return;
  }
  // b-1430：不再先关闭对话框；runAnalysis 保持打开并显示忙态，成功后再关。
  runAnalysis(host);
}

/* ---------------- 运行与结果标签页 ---------------- */

const resultStore = new Map();
//: 结果页异步渲染的守卫：切到别处后，晚到的磁盘结果不许覆盖当前页（b-735）。
let resultRenderSeq = 0;

function describeRecords(ids) {
  const items = state.records || [];
  if (ids.length === 1) {
    const item = items.find((entry) => entry.record_id === ids[0]);
    return recordTitle(item) || ids[0];
  }
  return msg('analysis.l1429_0', { length: ids.length });
}

function openResultTab(host, method, recordIds, data) {
  const key = resultTabKey(method, recordIds);
  const analysisId = data && data.analysis_id ? String(data.analysis_id) : null;
  state.analysisId = analysisId;
  state.analysisRecordIds = Array.isArray(recordIds) ? recordIds.slice() : [];
  resultStore.set(key, { data, method, recordIds, analysisId });
  const title = resultTabTitle(methodLabel(method), describeRecords(recordIds));
  const tabs = host.shell && Array.isArray(host.shell.tabs) ? host.shell.tabs : [];
  host.activateView('analysis-result', {
    ...resultTabOpenOptions(tabs, key, title),
    analysisId,
  });
}

/* ---------------- b-1153：结果页工具栏 / 宿主图对话框 / 受控重绘 ---------------- */

const GRAPH_DIALOG_DEFS = {
  format: {
    dialog: 'analysis-graph-format-dialog', title: 'analysis-graph-format-title',
    hint: 'analysis-graph-format-hint', body: 'analysis-graph-format-body',
    message: 'analysis-graph-format-message', apply: 'analysis-graph-format-apply',
    cancel: 'analysis-graph-format-cancel',
  },
  axes: {
    dialog: 'analysis-graph-axes-dialog', title: 'analysis-graph-axes-title',
    hint: 'analysis-graph-axes-hint', body: 'analysis-graph-axes-body',
    message: 'analysis-graph-axes-message', apply: 'analysis-graph-axes-apply',
    cancel: 'analysis-graph-axes-cancel',
  },
  pairwise: {
    dialog: 'analysis-graph-pairwise-dialog', title: 'analysis-graph-pairwise-title',
    hint: 'analysis-graph-pairwise-hint', body: 'analysis-graph-pairwise-body',
    message: 'analysis-graph-pairwise-message', apply: 'analysis-graph-pairwise-apply',
    cancel: 'analysis-graph-pairwise-cancel',
  },
  cld: {
    dialog: 'analysis-graph-cld-dialog', title: 'analysis-graph-cld-title',
    hint: 'analysis-graph-cld-hint', body: 'analysis-graph-cld-body',
    message: 'analysis-graph-cld-message', apply: 'analysis-graph-cld-apply',
    cancel: 'analysis-graph-cld-cancel',
  },
  change: {
    dialog: 'analysis-graph-change-dialog', title: 'analysis-graph-change-title',
    hint: 'analysis-graph-change-hint', body: 'analysis-graph-change-body',
    message: 'analysis-graph-change-message', apply: 'analysis-graph-change-apply',
    cancel: 'analysis-graph-change-cancel',
  },
  create: {
    dialog: 'analysis-graph-create-dialog', title: 'analysis-graph-create-title',
    hint: 'analysis-graph-create-hint', body: 'analysis-graph-create-body',
    message: 'analysis-graph-create-message', apply: 'analysis-graph-create-apply',
    cancel: 'analysis-graph-create-cancel',
  },
};

const GRAPH_DIALOG_TITLE_CODES = {
  format: 'analysis.graph.title.format_graph',
  axes: 'analysis.graph.title.format_axes',
  pairwise: 'analysis.graph.title.format_pairwise',
  cld: 'analysis.graph.title.format_cld',
  change: 'analysis.graph.title.change_type',
  create: 'analysis.graph.title.create_new',
};

const GRAPH_DIALOG_HINT_CODES = {
  format: 'analysis.graph.dialog_hint.format_graph',
  axes: 'analysis.graph.dialog_hint.format_axes',
  pairwise: 'analysis.graph.dialog_hint.format_pairwise',
  cld: 'analysis.graph.dialog_hint.format_cld',
  change: 'analysis.graph.dialog_hint.change_graph_type',
  create: 'analysis.graph.dialog_hint.create_new_graph',
};

const GRAPH_TOOLBAR_BUTTONS = [
  ['format_graph', 'analysis-result-format-graph', 'analysis.result.toolbar.format_graph'],
  ['format_axes', 'analysis-result-format-axes', 'analysis.result.toolbar.format_axes'],
  ['format_pairwise', 'analysis-result-format-pairwise', 'analysis.result.toolbar.format_pairwise'],
  ['format_cld', 'analysis-result-format-cld', 'analysis.result.toolbar.format_cld'],
  ['change_graph_type', 'analysis-result-change-graph-type', 'analysis.result.toolbar.change_type'],
  ['create_new_graph', 'analysis-result-create-new-graph', 'analysis.result.toolbar.create_new'],
];

let resultContext = null;
let resultDialogsBound = false;

function currentResultParams() {
  const data = (resultContext && resultContext.data) || {};
  const manifest = data.manifest && typeof data.manifest === 'object' ? data.manifest : {};
  return manifest.params && typeof manifest.params === 'object' ? manifest.params : {};
}

function setResultStatus(text, isError, code) {
  const el = byId('analysis-result-status');
  if (!el) return;
  el.textContent = text || '';
  el.className = isError ? 'muted error' : 'muted';
  if (code) el.dataset.code = String(code);
  else delete el.dataset.code;
}

function paintResultView(data, method, labels, tab, host) {
  const body = byId('analysis-result-body');
  if (!body) return;
  body.innerHTML = resultHtml(data, method, labels);
  const manifest = (data && data.manifest && typeof data.manifest === 'object')
    ? data.manifest : {};
  const recordIds = Array.isArray(manifest.record_ids)
    ? manifest.record_ids.map((item) => String(item)) : [];
  const params = manifest.params && typeof manifest.params === 'object'
    ? Object.freeze(cloneData(manifest.params)) : Object.freeze({});
  resultContext = {
    tab: tab || null,
    host: host || null,
    data: data || {},
    method: method || (data && data.method) || '',
    analysisId: (data && data.analysis_id) || (tab && tab.analysisId) || state.analysisId || null,
    project: host && host.app && host.app.state && host.app.state.project
      ? host.app.state.project : '',
    recordIds: recordIds.slice(),
  };
  /* b-1376：结果页只读上下文（宿主不认识任何具体工具；插件经 slot ctx.context() 读）。
     插件据此判断按钮可用性与构建参数；不含任何可写宿主状态的引用。 */
  setViewContext('analysis-result', Object.freeze({
    project: resultContext.project || '',
    exp: manifest.experiment
      || (host && host.app && host.app.state && host.app.state.exp) || null,
    analysisId: resultContext.analysisId || null,
    method: resultContext.method || '',
    params,
    recordIds: recordIds.slice(),
    analysisRecordIds: recordIds.slice(),
  }));
  ensureResultDialogs();
  updateResultToolbar();
  emitUiEvent('analysis.result', {
    analysisId: resultContext.analysisId || null,
    method: resultContext.method || '',
    recordIds: Array.isArray(resultContext.recordIds) ? resultContext.recordIds.slice() : null,
  });
}

function clearResultContext() {
  resultContext = null;
  setViewContext('analysis-result', null);
  updateResultToolbar();
  emitUiEvent('analysis.result', {
    analysisId: null,
    method: '',
    recordIds: null,
  });
}

function renderAutoGraphControls(data) {
  const container = byId('analysis-result-auto-graphs');
  if (!container) return;
  const params = currentResultParams();
  const method = (resultContext && resultContext.method)
    || (data && data.method) || '';
  const items = autoGraphKeys().map((key) => {
    const code = `analysis.figure.${key}`;
    const label = codeLabel(code, key);
    const help = codeHelp(code);
    const checked = autoGraphChecked(params, key);
    const applicable = autoGraphApplicability(data, method, key);
    const reason = applicable.ok ? '' : applicable.reason;
    const title = reason ? `${help ? help + ' ' : ''}${reason}` : help;
    const disabledAttr = applicable.ok ? '' : ' disabled';
    const reasonHtml = reason
      ? `<span class="analysis-disabled-reason" data-auto-reason="${escapeHtml(key)}">${escapeHtml(reason)}</span>`
      : '';
    return `<label class="analysis-auto-item${applicable.ok ? '' : ' analysis-auto-item-disabled'}" title="${escapeHtml(title)}">`
      + `<input type="checkbox" data-auto-graph="${escapeHtml(key)}"${checked ? ' checked' : ''}${disabledAttr}>`
      + ` ${escapeHtml(label)}${reasonHtml}</label>`;
  }).join('');
  container.innerHTML = `<span class="analysis-auto-title">${escapeHtml(codeLabel('analysis.result.toolbar.auto_title', 'auto'))}</span>`
    + items;
  const apply = byId('analysis-result-auto-apply');
  if (apply) {
    apply.textContent = codeLabel('analysis.result.toolbar.auto_apply', 'apply');
    const ready = Boolean(resultContext && resultContext.analysisId && resultContext.project);
    apply.disabled = !ready;
    apply.title = ready ? codeLabel('analysis.graph.help.auto_graphs', '') : msg('analysis.graph.reason.no_analysis');
  }
}

function updateResultToolbar() {
  const ctx = resultContext;
  const data = (ctx && ctx.data) || {};
  const method = (ctx && ctx.method) || '';
  const analysisReady = Boolean(ctx && ctx.analysisId && ctx.project);
  const figures = analysisReady ? resultFigureNames(data) : [];
  const figureReady = analysisReady && figures.length > 0;
  const noAnalysis = msg('analysis.graph.reason.no_analysis');
  const noFigure = msg('analysis.graph.reason.no_figure');
  const pairwise = analysisReady ? pairwiseApplicable(data, method) : { ok: false, reason: noAnalysis };
  const cld = analysisReady ? cldApplicable(data, method) : { ok: false, reason: noAnalysis };
  const states = {
    format_graph: figureReady
      ? { enabled: true, reason: '' }
      : { enabled: false, reason: analysisReady ? noFigure : noAnalysis },
    format_axes: figureReady
      ? { enabled: true, reason: '' }
      : { enabled: false, reason: analysisReady ? noFigure : noAnalysis },
    format_pairwise: { enabled: analysisReady && pairwise.ok, reason: pairwise.reason || '' },
    format_cld: { enabled: analysisReady && cld.ok, reason: cld.reason || '' },
    change_graph_type: figureReady
      ? { enabled: true, reason: '' }
      : { enabled: false, reason: analysisReady ? noFigure : noAnalysis },
    create_new_graph: figureReady
      ? { enabled: true, reason: '' }
      : { enabled: false, reason: analysisReady ? noFigure : noAnalysis },
  };
  const disabledItems = [];
  GRAPH_TOOLBAR_BUTTONS.forEach(([key, id, code]) => {
    const el = byId(id);
    if (!el) return;
    const label = codeLabel(code, key);
    const item = states[key];
    el.textContent = label;
    el.disabled = !item.enabled;
    el.title = item.reason || '';
    if (item.enabled) {
      delete el.dataset.reason;
    } else {
      el.dataset.reason = item.reason;
      disabledItems.push(msg('analysis.graph.toolbar_reason_item', { label, reason: item.reason }));
    }
  });
  const hint = byId('analysis-result-toolbar-hint');
  if (hint) {
    hint.textContent = disabledItems.length
      ? msg('analysis.graph.toolbar_disabled', { items: disabledItems.join('；') })
      : '';
  }
  renderAutoGraphControls(data);
}

function closeAllGraphDialogs() {
  Object.values(GRAPH_DIALOG_DEFS).forEach((def) => {
    const dialog = byId(def.dialog);
    if (dialog && dialog.open) dialog.close();
  });
}

function openGraphDialog(kind) {
  const ctx = resultContext;
  const def = GRAPH_DIALOG_DEFS[kind];
  if (!ctx || !def) return;
  const dialog = byId(def.dialog);
  const bodyEl = byId(def.body);
  if (!dialog || !bodyEl) return;
  const params = currentResultParams();
  let hintText = msg(GRAPH_DIALOG_HINT_CODES[kind] || 'analysis.graph.dialog_hint.generic');
  if (kind === 'pairwise') {
    const check = pairwiseApplicable(ctx.data, ctx.method);
    if (!check.ok) {
      setResultStatus(check.reason, true);
      return;
    }
    hintText = msg('analysis.graph.dialog_hint.format_pairwise', { count: check.pairs.length });
  }
  if (kind === 'cld') {
    const check = cldApplicable(ctx.data, ctx.method);
    if (!check.ok) {
      setResultStatus(check.reason, true);
      return;
    }
    hintText = msg('analysis.graph.dialog_hint.format_cld', { count: Object.keys(check.letters).length });
  }
  closeAllGraphDialogs();
  const titleEl = byId(def.title);
  if (titleEl) titleEl.textContent = codeLabel(GRAPH_DIALOG_TITLE_CODES[kind], kind);
  const hintEl = byId(def.hint);
  if (hintEl) hintEl.textContent = hintText;
  const messageEl = byId(def.message);
  if (messageEl) {
    messageEl.textContent = '';
    messageEl.className = 'muted error';
    delete messageEl.dataset.code;
  }
  const applyBtn = byId(def.apply);
  if (applyBtn) applyBtn.textContent = codeLabel('analysis.graph.action.apply', 'Apply');
  const cancelBtn = byId(def.cancel);
  if (cancelBtn) cancelBtn.textContent = codeLabel('analysis.graph.action.cancel', 'Cancel');
  if (kind === 'format' || kind === 'axes' || kind === 'pairwise' || kind === 'cld') {
    bodyEl.innerHTML = graphDialogHtml(kind, params, ctx.data);
    if (applyBtn) applyBtn.disabled = false;
  } else {
    bodyEl.innerHTML = renderGraphTypeBody(kind, params, ctx.data, {});
    updateGraphTypeApplyState(kind);
  }
  if (!dialog.open) dialog.showModal();
}

function readGraphSectionDom(section, container) {
  const values = {};
  container.querySelectorAll(`[data-graph-section="${section}"]`).forEach((el) => {
    const path = el.dataset.graphPath;
    if (!path) return;
    const type = el.dataset.graphType;
    if (type === 'bool') values[path] = Boolean(el.checked);
    else if (type === 'number') values[path] = el.value === '' ? undefined : Number(el.value);
    else if (type === 'string_list') {
      values[path] = String(el.value || '').split(/[\s,]+/).map((item) => item.trim()).filter(Boolean);
    } else values[path] = el.value;
  });
  const comparisonEls = Array.from(container.querySelectorAll('[data-graph-comparison]'));
  if (comparisonEls.length) {
    values.comparisons = comparisonEls
      .filter((el) => el.checked)
      .map((el) => ({ group1: el.dataset.group1 || '', group2: el.dataset.group2 || '' }));
  }
  return { values, totalPairs: comparisonEls.length };
}

function readGraphTypeSelection(container) {
  const get = (name) => {
    const el = container ? container.querySelector(`[data-graph-type-field="${name}"]`) : null;
    return el ? el.value : '';
  };
  return {
    figure: get('figure'), family: get('family'),
    subtype: get('subtype'), plot: get('plot'),
  };
}

function updateGraphTypeApplyState(kind) {
  const def = GRAPH_DIALOG_DEFS[kind];
  if (!def) return;
  const bodyEl = byId(def.body);
  const applyBtn = byId(def.apply);
  if (!bodyEl || !applyBtn) return;
  const selection = readGraphTypeSelection(bodyEl);
  let status;
  if (!selection.figure) status = { ok: false, reason: msg('analysis.graph.reason.no_figure') };
  else status = graphTypeSelectionStatus(selection.family, selection.subtype, selection.plot);
  applyBtn.disabled = !(selection.figure && status.ok);
  const reasonEl = bodyEl.querySelector('[data-graph-type-reason]');
  if (reasonEl) reasonEl.textContent = status.ok ? '' : status.reason;
}

function handleGraphTypeChange(kind, bodyEl) {
  const ctx = resultContext;
  if (!ctx || !bodyEl) return;
  const def = GRAPH_DIALOG_DEFS[kind];
  const params = currentResultParams();
  const selection = readGraphTypeSelection(bodyEl);
  bodyEl.innerHTML = renderGraphTypeBody(kind, params, ctx.data, selection);
  updateGraphTypeApplyState(kind);
}

function applyRerenderedData(ctx, data, missingAuto = []) {
  const newId = String(data.analysis_id);
  const method = data.method || ctx.method;
  if (ctx.tab) ctx.tab.analysisId = newId;
  state.analysisId = newId;
  const key = ctx.tab && ctx.tab.key;
  if (key) {
    const existing = resultStore.get(key) || {};
    resultStore.set(key, {
      ...existing,
      data,
      method,
      recordIds: (ctx.tab && Array.isArray(ctx.tab.recordIds))
        ? ctx.tab.recordIds.slice() : (existing.recordIds || []),
      analysisId: newId,
    });
  }
  const labels = ctx.host && ctx.host.app && ctx.host.app.state
    ? ctx.host.app.state.labels : undefined;
  paintResultView(data, method, labels, ctx.tab, ctx.host);
  const status = byId('analysis-result-status');
  if (status) {
    const missing = Array.isArray(missingAuto) ? missingAuto : [];
    const missingWarning = Boolean(missing.length);
    if (missingWarning) {
      status.textContent = msg('analysis.graph.auto_missing_warning', {
        analysis_id: newId,
        names: missing.join('、'),
      });
      status.className = 'muted error';
      status.dataset.autoMissing = missing.join(',');
    } else {
      status.textContent = msg('analysis.graph.rerendered', {
        analysis_id: newId, source: ctx.analysisId || '—',
      });
      status.className = 'muted';
      delete status.dataset.autoMissing;
    }
    status.dataset.analysisId = newId;
    delete status.dataset.code;
  }
  if (state.built) loadHistory(ctx.host);
}

async function submitRerender(ui, ctx, payload) {
  const status = byId('analysis-result-status');
  if (status) {
    status.textContent = msg('analysis.graph.applying');
    status.className = 'muted';
    delete status.dataset.code;
  }
  const wasDisabled = ui.applyBtn ? ui.applyBtn.disabled : false;
  if (ui.applyBtn) ui.applyBtn.disabled = true;
  if (ui.messageEl) {
    ui.messageEl.textContent = '';
    ui.messageEl.className = 'muted error';
    delete ui.messageEl.dataset.code;
  }
  try {
      const body = await ctx.host.app.api('/api/analysis/rerender', ctx.host.app.postOptions(payload));
      const data = body && body.data;
    if (!data || !data.analysis_id) throw new Error(msg('analysis.graph.reason.no_analysis'));
    if (ui.dialog && ui.dialog.open) ui.dialog.close();
    const missingAuto = missingAutoGraphKeys(requestedAutoGraphKeys(payload), data);
    applyRerenderedData(ctx, data, missingAuto);
  } catch (error) {
    const apiError = error && error.body && error.body.error ? error.body.error : {};
    const code = apiError.code || '';
    const text = msg('analysis.graph.error', { code: code || '—', message: error.message || String(error) });
    if (ui.messageEl) {
      ui.messageEl.textContent = text;
      ui.messageEl.className = 'muted error';
      if (code) ui.messageEl.dataset.code = String(code);
    }
    if (status) {
      status.textContent = text;
      status.className = 'muted error';
      if (code) status.dataset.code = String(code);
    }
  } finally {
    if (ui.applyBtn && document.body.contains(ui.applyBtn)) {
      ui.applyBtn.disabled = wasDisabled;
      if (!wasDisabled) updateGraphTypeApplyStateFor(ui.applyBtn);
    }
  }
}

function updateGraphTypeApplyStateFor(applyBtn) {
  for (const [kind, def] of Object.entries(GRAPH_DIALOG_DEFS)) {
    if (def.apply === applyBtn.id) {
      updateGraphTypeApplyState(kind);
      return;
    }
  }
}

function applyGraphDialog(kind) {
  const ctx = resultContext;
  const def = GRAPH_DIALOG_DEFS[kind];
  if (!ctx || !def) return;
  const dialog = byId(def.dialog);
  const bodyEl = byId(def.body);
  const messageEl = byId(def.message);
  const applyBtn = byId(def.apply);
  const params = currentResultParams();
  if (kind === 'change' || kind === 'create') {
    const selection = readGraphTypeSelection(bodyEl);
    const status = selection.figure
      ? graphTypeSelectionStatus(selection.family, selection.subtype, selection.plot)
      : { ok: false, reason: msg('analysis.graph.reason.no_figure') };
    if (!status.ok) {
      if (messageEl) {
        messageEl.textContent = status.reason;
        messageEl.className = 'muted error';
      }
      return;
    }
    const spec = {
      schema: GRAPH_META_SCHEMA.spec_schema || 'toxlib.graph/1',
      family: selection.family,
      subtype: selection.subtype,
      plot: selection.plot,
    };
    const specs = mergeGraphSpecs(params, selection.figure, spec);
    const payload = buildRerenderPayload('graph_specs', ctx.analysisId, specs, { project: ctx.project });
    submitRerender({ dialog, messageEl, applyBtn }, ctx, payload);
    return;
  }
  const section = kind;
  const { values, totalPairs } = readGraphSectionDom(section, bodyEl);
  const currentFlat = graphCurrentFlat(section, params);
  const extra = totalPairs ? { totalPairs } : {};
  const built = buildGraphSectionValue(section, values, currentFlat, extra);
  const kinds = {
    format: 'format_graph', axes: 'format_axes',
    pairwise: 'format_pairwise', cld: 'format_cld',
  };
  const payload = buildRerenderPayload(kinds[kind], ctx.analysisId, built, { project: ctx.project });
  submitRerender({ dialog, messageEl, applyBtn }, ctx, payload);
}

function applyAutoGraphs() {
  const ctx = resultContext;
  if (!ctx) return;
  const container = byId('analysis-result-auto-graphs');
  const map = {};
  autoGraphKeys().forEach((key) => {
    const el = container ? container.querySelector(`[data-auto-graph="${key}"]`) : null;
    map[key] = Boolean(el && el.checked && !el.disabled);
  });
  const payload = buildRerenderPayload('auto_graphs', ctx.analysisId, map, { project: ctx.project });
  submitRerender({ dialog: null, messageEl: null, applyBtn: byId('analysis-result-auto-apply') }, ctx, payload);
}

function ensureResultDialogs() {
  if (resultDialogsBound) return;
  resultDialogsBound = true;
  const bindClick = (id, handler) => {
    const el = byId(id);
    if (el) el.addEventListener('click', handler);
  };
  bindClick('analysis-result-format-graph', () => openGraphDialog('format'));
  bindClick('analysis-result-format-axes', () => openGraphDialog('axes'));
  bindClick('analysis-result-format-pairwise', () => openGraphDialog('pairwise'));
  bindClick('analysis-result-format-cld', () => openGraphDialog('cld'));
  bindClick('analysis-result-change-graph-type', () => openGraphDialog('change'));
  bindClick('analysis-result-create-new-graph', () => openGraphDialog('create'));
  bindClick('analysis-result-auto-apply', () => applyAutoGraphs());
  Object.entries(GRAPH_DIALOG_DEFS).forEach(([kind, def]) => {
    bindClick(def.apply, () => applyGraphDialog(kind));
    bindClick(def.cancel, () => {
      const dialog = byId(def.dialog);
      if (dialog) dialog.close();
    });
    const bodyEl = byId(def.body);
    if (bodyEl) {
      bodyEl.addEventListener('change', (event) => {
        const target = event.target;
        if (kind === 'change' || kind === 'create') {
          if (target && typeof target.closest === 'function'
              && target.closest('[data-graph-type-field]')) {
            handleGraphTypeChange(kind, bodyEl);
          }
        }
      });
    }
  });
}

/**
 * 结果标签页的渲染入口（由 view_analysis_result.mjs 调用）。
 *
 * 内存里有结果（且 analysis_id 对得上）就直接画；否则按标签上的 ``analysisId``
 * 调 ``/api/analysis/read`` 从磁盘读回（b-735：结果与图的磁盘身份）。异步——
 * ``onShow`` 不 await，标签切换不被阻塞；用 ``resultRenderSeq`` 防晚到覆盖。
 */
export async function renderAnalysisResult(tab, host, options) {
  const force = Boolean(options && options.force);
  const body = byId('analysis-result-body');
  if (!body) return;
  const title = byId('analysis-result-title');
  if (title) title.textContent = tab && tab.title ? tab.title : term('analysis.l1457_0');
  setResultStatus('');
  const seq = ++resultRenderSeq;
  const analysisId = tab && tab.analysisId ? String(tab.analysisId) : null;
  const entry = tab && tab.key ? resultStore.get(tab.key) : null;
  const labels = host.app && host.app.state ? host.app.state.labels : undefined;

  // 公式来自 methods 清单：磁盘回读（miss 分支）也要能显示，先确保清单已加载。
  // 清单本身读不到只是少了公式块，不阻塞结果渲染。
  if (!state.methodsLoaded) await loadMethods(host);

  // 内存命中：标签上的 analysis_id 与条目一致（或任一方缺）才用内存，避免拿旧结果。
  // 多图分析（figure_names 非空、figures 为空）必须走磁盘：D4 要求图先落盘再由
  // 前端读回渲染，run 响应里只有图名、没有 SVG 字符串。
  const needsDiskFigures = Boolean(
    entry && entry.data && Array.isArray(entry.data.figure_names)
      && entry.data.figure_names.length && !entry.data.figures,
  );
  if (!force && entry && !needsDiskFigures
      && (!analysisId || !entry.analysisId || entry.analysisId === analysisId)) {
    paintResultView(entry.data, entry.method, labels, tab, host);
    return;
  }

  if (!analysisId) {
    body.innerHTML = msg('analysis.l1481_0');
    clearResultContext();
    return;
  }
  const project = host.app && host.app.state ? host.app.state.project : '';
  if (!project) {
    body.innerHTML = msg('analysis.l1486_0');
    clearResultContext();
    return;
  }

  body.innerHTML = msg('analysis.l1490_0');
  clearResultContext();
  try {
    const result = await host.app.api(host.app.withQuery('/api/analysis/read', {
      path: project,
      analysis_id: analysisId,
    }));
    if (seq !== resultRenderSeq) return;
    const data = (result && result.data) || {};
    if (tab && tab.key) {
      resultStore.set(tab.key, {
        data,
        method: data.method,
        recordIds: tab.recordIds || [],
        analysisId,
      });
    }
    paintResultView(data, data.method, labels, tab, host);
  } catch (error) {
    if (seq !== resultRenderSeq) return;
    body.innerHTML = msg('analysis.l1509_0')
      + msg('analysis.l1510_0', { analysisId: escapeHtml(analysisId), error: escapeHtml(error.message || String(error)) });
    clearResultContext();
  }
}

/** 历史分析一行的文案（纯函数，便于 node 断言）。 */
export function analysisHistoryLabel(item) {
  const source = item || {};
  const when = source.created_at || '—';
  const method = source.method || term('analysis.l1518_0');
  const count = Array.isArray(source.record_ids) ? source.record_ids.length : 0;
  const figure = source.has_figure ? term('analysis.l1520_0') : term('analysis.l1520_1');
  return msg('analysis.l1521_0', { when: when, method: method, count: count, figure: figure });
}

async function loadHistory(host) {
  const app = host.app;
  const list = byId('analysis-history-list');
  const message = byId('analysis-history-message');
  if (!list) return;
  if (!app.state.project) {
    list.innerHTML = '';
    if (message) message.textContent = term('analysis.l1531_0');
    return;
  }
  if (message) message.textContent = msg('analysis.l1534_0');
  try {
    const body = await app.api(app.withQuery('/api/analysis/list', {
      path: app.state.project,
      experiment: app.state.exp || undefined,
    }));
    const data = (body && body.data) || {};
    const analyses = data.analyses || [];
    list.innerHTML = '';
    analyses.forEach((item) => {
      const li = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'analysis-history-item';
      button.textContent = analysisHistoryLabel(item);
      button.addEventListener('click', () => openStoredAnalysis(host, item));
      li.appendChild(button);
      list.appendChild(li);
    });
    if (message) message.textContent = analyses.length ? '' : msg('analysis.l1553_0');
  } catch (error) {
    if (message) message.textContent = msg('analysis.l1555_0', { message: error.message });
  }
}

/** 点历史分析 → 从磁盘读回并开结果标签页（read 在 onShow 的 miss 分支里发生）。 */
function openStoredAnalysis(host, item) {
  const analysisId = item && item.analysis_id ? String(item.analysis_id) : '';
  if (!analysisId) return;
  state.analysisId = analysisId;
  const recordIds = Array.isArray(item.record_ids) ? item.record_ids : [];
  state.analysisRecordIds = recordIds.slice();
  const key = resultTabKey(item.method, recordIds);
  const recordsLabel = recordIds.length === 1 ? recordIds[0] : msg('analysis.l1567_0', { length: recordIds.length });
  const title = resultTabTitle(methodLabel(item.method), recordsLabel);
  const tabs = host.shell && Array.isArray(host.shell.tabs) ? host.shell.tabs : [];
  host.activateView('analysis-result', {
    ...resultTabOpenOptions(tabs, key, title),
    analysisId,
  });
}

/**
 * b-1611：工作台打开桥用的「按 analysis_id 打开结果标签」。
 * 先 GET /api/analysis/read 取 method / record_ids 算 resultTabKey（与 GUI 自身打开的同 key 可去重）；
 * 同 key 已开且未 --new → 切换（switched）；未开总是新开（forceNew=!exists）；--new 强制新开。
 * 返回 `{action, key, title}`；分析不存在时原样抛出带 E_NOT_FOUND 的 API 错误。
 */
export async function openAnalysisResultById(host, analysisId, options) {
  const opts = options || {};
  const id = String(analysisId == null ? '' : analysisId).trim();
  if (!id) {
    const err = new Error('缺少 analysisId');
    err.code = 'E_USAGE';
    throw err;
  }
  const project = host.app && host.app.state ? host.app.state.project : '';
  if (!project) {
    const err = new Error('未打开项目');
    err.code = 'E_PROJECT_MISMATCH';
    throw err;
  }
  const body = await host.app.api(host.app.withQuery('/api/analysis/read', {
    path: project,
    analysis_id: id,
  }));
  const data = (body && body.data) || {};
  state.analysisId = id;
  const method = data.method || '';
  // b-1655 F6：/api/analysis/read 的记录 id 在 manifest.record_ids（无顶层 record_ids）。
  const manifestRecordIds = data.manifest && Array.isArray(data.manifest.record_ids)
    ? data.manifest.record_ids
    : [];
  const recordIds = Array.isArray(data.record_ids)
    ? data.record_ids.map(String)
    : manifestRecordIds.map(String);
  state.analysisRecordIds = recordIds.slice();
  const key = resultTabKey(method, recordIds);
  const recordsLabel = recordIds.length === 1
    ? recordIds[0]
    : msg('analysis.l1567_0', { length: recordIds.length });
  const title = opts.title || resultTabTitle(methodLabel(method), recordsLabel);
  const tabs = host.shell && Array.isArray(host.shell.tabs) ? host.shell.tabs : [];
  const exists = tabs.some(
    (tab) => tab.view === 'analysis-result' && (tab.key || null) === key,
  );
  const wantNew = Boolean(opts.forceNew);
  const forceNew = wantNew || !exists;
  const action = exists && !wantNew ? 'switched' : (wantNew ? 'new' : 'opened');
  host.activateView('analysis-result', { key, title, forceNew, analysisId: id });
  return { action, key, title };
}

//: b-1138 / b-1144：对话框确认路径读取的新控件（key, DOM id）。
const DIALOG_NEW_CONTROLS = [
  ['design', 'analysis-design'],
  ['distribution', 'analysis-distribution'],
  ['alternative', 'analysis-alternative'],
  ['difference_order', 'analysis-difference-order'],
  ['ci', 'analysis-ci'],
  ['pop_mean', 'analysis-pop-mean'],
  ['mc_approach', 'analysis-mc-approach'],
  ['mc_fdr_method', 'analysis-mc-fdr-method'],
  ['mc_fdr_q', 'analysis-mc-fdr-q'],
  ['mc_adjusted_p', 'analysis-mc-adjusted-p'],
  ['mc_swap_direction', 'analysis-mc-swap'],
  ['mc_alpha', 'analysis-mc-alpha'],
  ['mc_pairs', 'analysis-mc-pairs'],
  ['rm_method', 'analysis-rm-method'],
  ['rm_variance', 'analysis-rm-variance'],
  ['rm_initial', 'analysis-rm-initial'],
  ['rm_df', 'analysis-rm-df'],
  ['assume_sphericity', 'analysis-assume-sphericity'],
  ['sphericity_correction', 'analysis-sphericity-correction'],
  ['rm_post_hoc', 'analysis-rm-post-hoc'],
  ['rm_post_hoc_adjust', 'analysis-rm-post-hoc-adjust'],
  ['effect_sizes', 'analysis-effect-sizes'],
  ['aicc', 'analysis-aicc'],
  ['residuals', 'analysis-residuals'],
  ['residual_heteroscedastic', 'analysis-residual-heteroscedastic'],
  ['residual_normality', 'analysis-residual-normality'],
  /* b-1595：P1 新方法控件（DOM 读取；缺失时回落 state.dialogValues）。 */
  ['test', 'analysis-correlation-method'],
  ['test', 'analysis-outliers-method'],
  ['variables', 'analysis-variables'],
  ['exclude_incomplete', 'analysis-exclude-incomplete'],
  ['columns', 'analysis-columns'],
  ['correction', 'analysis-correction'],
  ['negative_group', 'analysis-negative-group'],
  ['positive_group', 'analysis-positive-group'],
  ['report_results_as', 'analysis-report-results-as'],
  ['ci_method', 'analysis-ci-method'],
  ['method_a_series', 'analysis-method-a-series'],
  ['method_b_series', 'analysis-method-b-series'],
  ['diff_order', 'analysis-diff-order'],
  ['q', 'analysis-outlier-q'],
  ['max_iterations', 'analysis-max-iterations'],
  ['roc_curve', 'analysis-logistic-roc'],
  ['sd_type', 'analysis-sd-type'],
  ['x_sd', 'analysis-x-sd'],
  ['y_sd', 'analysis-y-sd'],
  ['y_ci', 'analysis-y-ci'],
  ['y_ci_x', 'analysis-y-ci-x'],
];

function readDialogNewValues() {
  const values = {};
  for (const [key, id] of DIALOG_NEW_CONTROLS) {
    const el = byId(id);
    if (el && !(el.dataset && el.dataset.dialogMultiContainer === '1')) {
      if (el.type === 'checkbox') values[key] = Boolean(el.checked);
      else if (el.type === 'number') values[key] = el.value === '' ? undefined : Number(el.value);
      else values[key] = el.value;
    } else if (state.dialogValues && Object.prototype.hasOwnProperty.call(state.dialogValues, key)) {
      values[key] = state.dialogValues[key];
    }
  }
  return values;
}

async function runAnalysis(host) {
  // b-1430：运行中拒绝重入（单飞守卫）。
  if (state.running) return;
  const app = host.app;
  const table = activeTable();
  const method = state.method;
  const readValue = (id) => {
    const el = byId(id);
    return el ? el.value : '';
  };
  const newControls = readDialogNewValues();
  const params = buildParams({
    method,
    question: state.mcQuestion,
    confidence: readValue('analysis-confidence') || undefined,
    /* b-1128：选项页签的 P 值样式 / 有效数字（缺省 gp / 4 不下发键）。 */
    p_style: readValue('analysis-p-style') || undefined,
    p_digits: readValue('analysis-p-digits') || undefined,
    /* b-895：报告选项的「附加图」图型（'' = 不附加，方法自带图仍照常生成）。 */
    figure_type: readValue('analysis-figure-type'),
    test: readValue('analysis-test'),
    model: readValue('analysis-model'),
    control: readValue('analysis-control'),
    reference: readValue('analysis-reference'),
    equal_var: (() => {
      const el = byId('analysis-equal-var');
      return el ? el.checked : undefined;
    })(),
    invert_y: readValue('analysis-invert-y'),
    group_by: readValue('analysis-group-by') || '',
    /* b-1438：LC50 probit 对话框控件的复数值（其它方法缺这些元素时为空串/undefined，
     * buildParams 只在 schema 标 probit_params 的方法里读取）。 */
    ndead_series: readValue('analysis-ndead-series'),
    ntested_series: readValue('analysis-ntested-series'),
    ntested_constant: readValue('analysis-ntested-constant'),
    dose_column: readValue('analysis-dose-column'),
    log_base: readValue('analysis-log-base'),
    level: readValue('analysis-level'),
    timeout: readValue('analysis-timeout'),
    figure: (() => {
      const el = byId('analysis-probit-figure');
      return el ? el.checked : undefined;
    })(),
    /* b-885：绘图插件的可选参数（箱线图 / 折线图）。 */
    plot_x: readValue('analysis-plot-x'),
    error: readValue('analysis-error'),
    title: readValue('analysis-title'),
    ylabel: readValue('analysis-ylabel'),
    overlay_points: (() => {
      const el = byId('analysis-overlay-points');
      return el ? el.checked : undefined;
    })(),
    show_outliers: (() => {
      const el = byId('analysis-show-outliers');
      return el ? el.checked : undefined;
    })(),
    series: table ? table.series : '',
    /* b-1138：b-1134 新控件（DOM 读取，缺失回落 state.dialogValues；仅非默认/显式写键）。 */
    ...dialogNewParamsInput(method, newControls, state.dialogTouched),
  });
  const payload = buildRunPayload({
    path: app.state.project,
    exp: app.state.exp,
    method,
    recordIds: table ? Array.from(table.selected) : [],
    params,
  });

  const dialog = byId('analysis-dialog');
  const okButton = byId('analysis-dialog-ok');
  const openButton = byId('analysis-open-dialog');
  const busyText = msg('analysis.running', { method: methodLabel(method) });
  state.running = true;
  state.runningMethod = method;
  if (openButton) openButton.disabled = true;
  if (okButton) okButton.disabled = true;
  if (dialog) dialog.setAttribute('aria-busy', 'true');
  setDialogMessage(busyText);
  setMessage(host, msg('analysis.l1625_0'));
  try {
      const body = await app.api('/api/analysis/run', app.postOptions(payload));
      const data = (body && body.data) || {};
      // b-1430：成功 → 清 busy → 关对话框 → 开结果标签页 → 刷新历史 → 完成文案。
      state.running = false;
      state.runningMethod = '';
      if (dialog) {
        dialog.removeAttribute('aria-busy');
        if (dialog.open) dialog.close();
      }
      setDialogMessage('');
      openResultTab(host, method, payload.record_ids, data);
    loadHistory(host);  // 刚落盘一条：刷新历史列表（不阻塞结果页）
    setMessage(
      host,
      msg('analysis.l1633_0', { analysis_id: data.analysis_id, method: data.method || method }),
    );
  } catch (error) {
    const text = analysisErrorText(error) || msg('analysis.l1636_0', { message: error.message });
    // b-1430：失败清 busy 但保持对话框打开，错误同时写对话框与页面兜底位置。
    setDialogMessage(text, true);
    setMessage(host, text, true);
  } finally {
    state.running = false;
    state.runningMethod = '';
    if (openButton) openButton.disabled = false;
    if (okButton) okButton.disabled = false;
    if (dialog) dialog.removeAttribute('aria-busy');
  }
}

/* ---------------- 记录与方法加载 ---------------- */

async function loadRecords(host) {
  const app = host.app;
  const box = byId('analysis-record-list');
  if (!app.state.project) {
    if (box) {
      box.className = 'muted';
      box.textContent = term('analysis.l1650_0');
    }
    return;
  }
  if (!app.state.exp) {
    if (box) {
      box.className = 'muted';
      box.textContent = msg('analysis.l1657_0');
    }
    return;
  }
  if (box) {
    box.className = 'muted';
    box.textContent = msg('analysis.l1663_0');
  }
  try {
    const body = await app.api(
      app.withQuery('/api/records', { path: app.state.project, exp: app.state.exp }),
    );
    state.records = ((body && body.data) || []).slice();
    fillRecordList(host, state.records);
    const table = activeTable();
    if (table && table.selected.size) refreshTable(host, table);
    else renderDataTable(host);
  } catch (error) {
    if (box) {
      box.className = 'muted error';
      box.textContent = msg('analysis.l1677_0', { message: error.message });
    }
  }
}

async function loadMethods(host) {
  if (state.methodsLoaded) return;
  try {
    const body = await host.app.api('/api/analysis/methods');
    const data = (body && body.data) || {};
    state.availableMethods = data.available ? (data.methods || []) : [];
    if (!data.available) {
      state.methodsMessage = msg('analysis.l1689_0', { message: data.message || term('analysis.l1689_90') });
    } else if (!state.availableMethods.length) {
      state.methodsMessage = msg('analysis.l1691_0');
    } else {
      state.methodsMessage = '';
    }
    const keys = state.availableMethods.map((item) => item.key);
    if (!state.method || !keys.includes(state.method)) {
      state.method = pickDefaultMethod(state.availableMethods);
      resetMethodDefaults();
    }
    state.methodsLoaded = true;
  } catch (error) {
    state.methodsMessage = msg('analysis.l1701_0', { message: error.message });
  }
}

/* ---------------- 骨架 ---------------- */

function onDataChange(host, event) {
  const target = event.target;
  const table = activeTable();
  if (!table || !target) return;
  if (target.name === 'analysis-table-type') {
    table.shape = target.value;
    table.auto = false;
    refreshTable(host, table);
    return;
  }
  if (target.dataset && target.dataset.seriesKind) {
    const kind = target.dataset.seriesKind === 'derived' ? 'derived' : 'measured';
    table.seriesByKind[kind] = target.value;
    if (kind === 'measured') table.series = target.value;
    refreshTable(host, table);
  }
}

function onDataClick(host, event) {
  const target = event.target;
  if (!target) return;
  const tab = target.closest('[data-table-index]');
  if (tab) {
    switchTable(host, Number(tab.dataset.tableIndex));
    return;
  }
  if (target.id === 'analysis-add-table') addTable(host);
}

/* b-868：把实测 / 派生两张表导成一个工作簿（各自一张 sheet、各自表头）。 */
async function exportTables(host) {
  const app = host.app;
  const table = activeTable();
  if (!app.state.project) {
    setMessage(host, msg('analysis.l1741_0'), true);
    return;
  }
  if (!table || !table.selected.size) {
    setMessage(host, msg('analysis.l1745_0'), true);
    return;
  }
  const params = new URLSearchParams();
  params.set('path', app.state.project);
  if (app.state.exp) params.set('exp', app.state.exp);
  params.set('record_ids', Array.from(table.selected).join(','));
  params.set('shape', table.shape);
  if (table.seriesByKind.measured) {
    params.set('series_measured', table.seriesByKind.measured);
  }
  if (table.seriesByKind.derived) {
    params.set('series_derived', table.seriesByKind.derived);
  }
  const name = `analysis-${app.state.exp || 'data'}.xlsx`;
  try {
    await app.downloadFile(`/api/analysis/export?${params.toString()}`, name);
    setMessage(host, msg('analysis.l1762_0'));
  } catch (error) {
    setMessage(host, msg('analysis.l1764_0', { message: error.message }), true);
  }
}

function ensure(host) {
  if (state.built) return true;
  const data = byId('analysis-data');
  if (!data) return false;
  const meta = byId('analysis-data-meta');
  if (meta) {
    meta.innerHTML = msg('analysis.l1774_0')
      + msg('analysis.l1775_0');
  }
  data.addEventListener('change', (event) => onDataChange(host, event));
  data.addEventListener('click', (event) => onDataClick(host, event));
  const open = byId('analysis-open-dialog');
  if (open) open.addEventListener('click', () => openAnalysisDialog(host));
  const exportButton = byId('analysis-export-tables');
  if (exportButton) {
    exportButton.textContent = labelOf(host, 'analysis.table.export', '导出数据表');
    exportButton.addEventListener('click', () => exportTables(host));
  }
  buildDialog(host);
  if (!state.tables.length) state.tables.push(newTable());
  state.built = true;
  return true;
}

/** b-1185：分析产物在磁盘上变化后清空内存结果缓存，强制下次从磁盘重读。 */
export function clearAnalysisResultStore() {
  resultStore.clear();
}

/** b-1185：分析页（数据表 / 参数对话框）是否有用户正在编辑的草稿。 */
export function hasAnalysisDraft() {
  const active = document.activeElement;
  if (active && active.closest && active.closest('#view-analysis')) {
    const tag = (active.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || active.isContentEditable) {
      return true;
    }
  }
  const dialog = byId('analysis-dialog');
  if (dialog && dialog.open) return true;
  return false;
}

/** b-1185：只读跟随刷新——重拉分析历史列表。 */
export function refreshAnalysisHistory(host) {
  return loadHistory(host);
}

/** b-1185：只读跟随刷新——重拉可选实验记录列表。 */
export function refreshAnalysisRecords(host) {
  return loadRecords(host);
}

export function renderAnalysisView(host) {
  if (!ensure(host)) return;
  const nextExp = host.app.state.exp || null;
  if (state.exp !== nextExp) {
    state.tables = [newTable()];
    state.activeTable = 0;
    state.records = null;
    state.analysisId = null;  // 换了实验：旧分析的图不再属于当前页
    state.analysisRecordIds = null;
  }
  state.exp = nextExp;
  const title = byId('analysis-title');
  if (title) {
    title.textContent = state.exp ? msg('analysis.l1805_0', { exp: state.exp }) : msg('analysis.l1805_1');
  }
  // b-1430：运行中重渲染不清空页面级忙文案（用户关窗后仍能看到等待提示）。
  if (!state.running) setMessage(host, '');
  loadMethods(host).then(() => {
    if (byId('analysis-dialog') && byId('analysis-dialog').open) renderDialogLibrary();
  });
  loadRecords(host);
  renderDataTable(host);
  loadHistory(host);
}

/* b-1187：向宿主 UI 状态 hook 提供分析页上下文、参数对话框草稿实际值与结果缓存摘要。 */
registerUiStateProvider('analysis', () => {
  const dialog = byId('analysis-dialog');
  const table = activeTable();
  let dialogDomValues = {};
  if (dialog && typeof dialog.querySelectorAll === 'function') {
    try {
      dialog.querySelectorAll('[data-dialog-key]').forEach((el) => {
        const key = el.dataset ? el.dataset.dialogKey : '';
        if (!key) return;
        if (el.type === 'checkbox') dialogDomValues[key] = Boolean(el.checked);
        else dialogDomValues[key] = el.value;
      });
    } catch (_) {
      dialogDomValues = {};
    }
  }
  const tables = (state.tables || []).map((item) => ({
    id: item.id,
    title: item.title || '',
    shape: item.shape || '',
    series: item.series || '',
    seriesByKind: item.seriesByKind ? { ...item.seriesByKind } : null,
    selected: item.selected ? Array.from(item.selected) : [],
    update: item.update == null ? null : Number(item.update),
    hasData: Boolean(item.data),
    message: item.message || '',
  }));
  const resultCache = [];
  try {
    resultStore.forEach((entry, key) => {
      resultCache.push({
        key,
        method: entry.method || '',
        recordIds: Array.isArray(entry.recordIds) ? entry.recordIds.slice() : [],
        analysisId: entry.analysisId || null,
        figureNames: entry.data && Array.isArray(entry.data.figure_names)
          ? entry.data.figure_names.slice() : [],
      });
    });
  } catch (_) {
    /* ignore */
  }
  const params = { ...(state.dialogValues || {}), ...dialogDomValues };
  return {
    analysis: {
      exp: state.exp || null,
      method: state.method || '',
      mcQuestion: state.mcQuestion || '',
      equalVar: Boolean(state.equalVar),
      paramTab: state.paramTab || 'design',
      methodsLoaded: Boolean(state.methodsLoaded),
      availableMethods: (state.availableMethods || []).map((item) => item.key || item),
      recentMethods: (state.recentMethods || []).slice(),
      termsOpen: Boolean(state.termsOpen),
      collapsedGroups: { ...(state.collapsedGroups || {}) },
      dialogOpen: Boolean(dialog && dialog.open),
      dialogValues: { ...(state.dialogValues || {}) },
      dialogTouched: { ...(state.dialogTouched || {}) },
      tables,
      activeTable: state.activeTable || 0,
      activeTableId: table ? table.id : null,
      activeTableShape: table ? table.shape : null,
      activeTableSelection: table && table.selected ? Array.from(table.selected) : [],
      records: (state.records || []).map((item) => ({
        record_id: item.record_id || null,
        summary: item.summary || '',
        kind: item.kind || '',
      })),
      analysisId: state.analysisId || null,
      analysisRecordIds: Array.isArray(state.analysisRecordIds)
        ? state.analysisRecordIds.slice() : null,
      resultCache,
    },
    drafts: {
      analysis: {
        method: state.method || '',
        params,
        touched: { ...(state.dialogTouched || {}) },
        dialogOpen: Boolean(dialog && dialog.open),
        tables: tables.map((item) => ({
          id: item.id, shape: item.shape, series: item.series, selected: item.selected,
        })),
        records: (state.records || []).map((item) => item.record_id || null),
      },
    },
  };
});
