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
import { term, msg, opt } from './app.js';

const state = {
  built: false,
  exp: null,
  records: null,
  methodsLoaded: false,
  method: '',
  mcQuestion: 'all',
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
  t_test: ['student', 'welch', 'paired'],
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
  { id: 'compare', get label() { return term('analysis.purpose.compare'); } },
  { id: 'inspect', get label() { return term('analysis.purpose.inspect'); } },
  { id: 'dose', get label() { return opt('analysis.purpose.dose', 'dose'); } },
  { id: 'curve', get label() { return term('analysis.purpose.curve'); } },
  // b-754：qPCR 三图也在分析注册表里（含 formula）；入口在 qPCR 分析视图，这里只保证
  // 前端分组与后端注册表逐个对齐，不额外做页面入口。
  { id: 'qpcr', get label() { return term('analysis.purpose.qpcr'); } },
];

//: 注册表里 ``purpose`` 不在 PURPOSE_GROUPS 的方法归到这里（插件方法默认落点）。
const OTHER_PURPOSE_ID = 'other';

//: 多重比较第一段「要回答什么问题」。后端只覆盖前两种，另两种如实说明暂不可用。
export const MC_QUESTIONS = ['none', 'all', 'control', 'trend'];

/** 多重比较第一段的 ``[机器码, 显示名]``（显示名懒取）。 */
export function mcQuestionOptions() {
  return MC_QUESTIONS.map((code) => [code, opt('analysis.mc.question', code)]);
}

const MC_TESTS = {
  all: ['tukey', 'dunn', 'games_howell'],
  control: ['dunnett'],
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

/** 多重比较第一段 → 第二段可选的具体方法。 */
export function mcTestOptions(question) {
  return (MC_TESTS[question] || []).map(
    (code) => [code, opt('analysis.test.multiple_comparison', code)],
  );
}

/** 对照组输入是否出现：只跟随第一段「每组 vs 对照」。 */
export function mcShowsControl(question) {
  return question === 'control';
}

/** 该问题当前后端是否有对应实现。 */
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

/** Prism 的 P 值星号：<0.0001=****、<0.001=***、<0.01=**、<0.05=*、其余 ns。 */
export function pStars(p) {
  if (p === null || p === undefined || p === '') return '';
  const value = Number(p);
  if (!Number.isFinite(value) || value < 0 || value > 1) return '';
  if (value < 0.0001) return '****';
  if (value < 0.001) return '***';
  if (value < 0.01) return '**';
  if (value < 0.05) return '*';
  return 'ns';
}

function fmt(value, digits = 5) {
  if (value === null || value === undefined || value === '') return '—';
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  if (number !== 0 && (Math.abs(number) < 0.0001 || Math.abs(number) >= 1e6)) {
    return number.toExponential(3);
  }
  return String(Number(number.toPrecision(digits)));
}

/** 统计量 / p 值 / R² 的呈现：null = 后端判为「不可计算」（原因见 warnings）。 */
function fmtStat(value, digits = 5) {
  if (value === null) return term('analysis.l227_0');
  return fmt(value, digits);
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

function ciText(lower, upper) {
  if (lower === null || lower === undefined || upper === null || upper === undefined) {
    return '—';
  }
  return `${fmt(lower)} – ${fmt(upper)}`;
}

function summaryShell(parts) {
  const body = parts.filter(Boolean).join('')
    || msg('analysis.l280_0');
  return msg('analysis.l281_0', { body: body });
}

function groupTableHtml(rows) {
  return tableHtml(
    ['group', 'n', 'mean', 'sd'].map((key) => opt('analysis.table.group_basic', key)),
    rows.map((item) => [
      escapeHtml(item.group),
      fmt(item.n),
      fmt(item.mean),
      fmt(item.sd),
    ]),
  );
}

/** 单因素 ANOVA 摘要：F / 两组 df / p / 星号；不等方差时并列 Welch 与 Brown-Forsythe。 */
function anovaSummaryHtml(data) {
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add(term('analysis.l303_0'), msg('analysis.l303_1'));
  add(term('analysis.l304_0'), escapeHtml(data.test));
  add('F', fmtStat(data.statistic));
  add(term('analysis.l306_0'), fmt(data.df_between));
  add(term('analysis.l307_0'), fmt(data.df_within));
  if (data.p_value !== undefined && data.p_value !== '') {
    add(term('analysis.l309_0'), data.p_value === null
      ? term('analysis.l310_0')
      : `${fmt(data.p_value)} <span class="analysis-stars">${pStars(data.p_value)}</span>`);
  }
  add('α', fmt(data.alpha));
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
        fmtStat(item.statistic),
        fmt(item.df_between),
        fmt(item.df_within),
        fmtStat(item.p_value),
        `<span class="analysis-stars">${pStars(item.p_value)}</span>`,
      ]),
    ));
  }
  const rows = summaryGroups(data);
  if (rows.length) parts.push(groupTableHtml(rows));
  return summaryShell(parts);
}

/** 线性回归与标准曲线摘要：每曲线斜率 / 截距 / R² / F / p 与 95% CI；反推 X 的 CI。 */
function linearRegressionSummaryHtml(data) {
  const meta = [];
  const add = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  add(term('analysis.l345_0'), term('analysis.l345_1'));
  add('R²', fmtStat(data.r_squared));
  add('F', fmtStat(data.statistic));
  if (data.p_value !== undefined && data.p_value !== '') {
    add(term('analysis.l349_0'), data.p_value === null
      ? term('analysis.l350_0')
      : `${fmt(data.p_value)} <span class="analysis-stars">${pStars(data.p_value)}</span>`);
  }
  add('df', fmt(data.df));
  add(term('analysis.l354_0'), fmt(data.slope));
  add(term('analysis.l355_0'), fmt(data.intercept));
  add('α', fmt(data.alpha));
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
        fmt(item.n),
        fmt(item.slope),
        ciText(item.slope_lower, item.slope_upper),
        fmt(item.intercept),
        ciText(item.intercept_lower, item.intercept_upper),
        fmtStat(item.r_squared),
        fmtStat(item.f_stat),
        fmtStat(item.p_value),
        `<span class="analysis-stars">${pStars(item.p_value)}</span>`,
      ]),
    ));
  }
  const inversions = Array.isArray(data.inversions) ? data.inversions : [];
  if (inversions.length) {
    parts.push(tableHtml(
      ['curve', 'given_y', 'x', 'x_ci'].map((key) => opt('analysis.table.inversions', key)),
      inversions.map((item) => [
        escapeHtml(item.sample || ''),
        fmt(item.y),
        fmt(item.x),
        ciText(item.x_lower, item.x_upper),
      ]),
    ));
  }
  return summaryShell(parts);
}

/**
 * 结果摘要表（纯函数，返回 HTML）。只显示后端 result 里真实存在的字段；
 * 没有的字段用「—」占位，不造数、不拿近似值顶替。
 */
export function renderSummaryHtml(result, methodKey) {
  const data = result || {};
  const method = methodKey || data.method || '';
  // b-614 的两个新方法各有专属摘要（F/df/p、曲线与反推浓度不是通用 meta 能装下的）。
  if (method === 'anova') return anovaSummaryHtml(data);
  if (method === 'linear_regression') return linearRegressionSummaryHtml(data);
  const meta = [];
  const push = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    meta.push(`<tr><th>${escapeHtml(label)}</th><td>${value}</td></tr>`);
  };
  push(term('analysis.l409_0'), escapeHtml(methodKey || data.method || ''));
  push(term('analysis.l410_0'), escapeHtml(data.test));
  push(term('analysis.l411_0'), fmtStat(data.statistic));
  push('df', fmt(data.df));
  if (data.p_value !== undefined && data.p_value !== '') {
    push(
      term('analysis.l415_0'),
      data.p_value === null
        ? term('analysis.l417_0')
        : `${fmt(data.p_value)} <span class="analysis-stars">${pStars(data.p_value)}</span>`,
    );
  }
  push('α', fmt(data.alpha));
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
        fmt(item.n),
        fmtStat(item.statistic),
        fmtStat(item.p_value),
        `<span class="analysis-stars">${pStars(item.p_value)}</span>`,
      ]),
    ));
  } else {
    const rows = summaryGroups(data);
    if (rows.length) {
      parts.push(tableHtml(
        ['group', 'n', 'mean', 'sd'].map((key) => opt('analysis.table.group_basic', key)),
        rows.map((item) => [
          escapeHtml(item.group),
          fmt(item.n),
          fmt(item.mean),
          fmt(item.sd),
        ]),
      ));
    }
  }

  if (Array.isArray(data.pairs) && data.pairs.length) {
    parts.push(tableHtml(
      [term('analysis.l463_0'), term('analysis.l463_1'), term('analysis.l463_2'), term('analysis.l463_3')],
      data.pairs.map((item) => [
        escapeHtml(item.group1),
        escapeHtml(item.group2),
        fmtStat(item.p_value),
        `<span class="analysis-stars">${pStars(item.p_value)}</span>`,
      ]),
    ));
  }

  if (Array.isArray(data.ed) && data.ed.length) {
    parts.push(tableHtml(
      ['curve', 'param', 'estimate', 'se', 'ci'].map((key) => opt('analysis.table.ed', key)),
      data.ed.map((item) => {
        const ci = item.lower !== null && item.lower !== undefined
          && item.upper !== null && item.upper !== undefined
          ? `${fmt(item.lower)} – ${fmt(item.upper)}`
          : '—';
        return [
          escapeHtml(item.curve || ''),
          escapeHtml(item.p || ''),
          fmt(item.estimate),
          fmt(item.se),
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
        fmt(item.ratio),
        fmt(item.log_ratio),
      ]),
    ));
  }

  const body = parts.length
    ? parts.join('')
    : msg('analysis.l506_0');
  return msg('analysis.l507_0', { body: body });
}

//: b-895：宿主组合出的图名 → labels.json 的术语 code（命名见 analysis.figure.*）。
const FIGURE_CAPTION_CODES = {
  method: 'analysis.figure.method',
  boxplot: 'analysis.figure.boxplot',
  line_chart: 'analysis.figure.line_chart',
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

/**
 * 结果标签页的正文：图 + 警告 + 计算公式 + 结果摘要表 + 模板解读 + 折叠的原始 JSON。
 * ``methods`` 默认取已加载的后端清单（``/api/analysis/methods``）；公式来自清单、
 * 与结果是否在内存无关，所以磁盘回读路径同样能显示。
 */
export function resultHtml(data, methodKey, labelsByCode, methods = state.availableMethods) {
  const source = data || {};
  const method = methodKey || source.method;
  const figure = figuresHtml(source);
  const summary = renderSummaryHtml(source.result, method);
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
    { fmt, pStars, alpha },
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

/**
 * 分析库列表（纯函数）：**按后端注册表给的方法清单渲染**，每个方法带 ``purpose``
 * 决定归组；``purpose`` 不在 PURPOSE_GROUPS 的方法（插件方法）落到「其他」。
 * `filter` 非空时按 key / 说明做子串过滤，空组不显示。
 */
export function purposeGroupsHtml(methods, selectedKey, filter = '') {
  const needle = String(filter || '').trim().toLowerCase();
  const visible = (methods || []).filter((item) => item && item.library !== false);
  const byKey = new Map(visible.map((item) => [item.key, item]));
  const known = new Set(PURPOSE_GROUPS.map((group) => group.id));

  const filterItems = (items) => {
    if (!needle) return items;
    return items.filter((item) => item.key.toLowerCase().includes(needle)
      || String(item.description || '').toLowerCase().includes(needle));
  };
  const itemsHtml = (items) => items.map((item) => {
    const key = item.key;
    const label = item.description || key;
    const checked = key === selectedKey ? ' checked' : '';
    return '<li><label class="analysis-method-option">'
      + `<input type="radio" name="analysis-method" value="${escapeHtml(key)}"`
      + ` id="analysis-method-${escapeHtml(key)}"${checked}>`
      + ` <span>${escapeHtml(label)}</span></label></li>`;
  }).join('');

  const sections = PURPOSE_GROUPS.map((group) => {
    const available = filterItems(visible.filter((item) => (item.purpose || '') === group.id));
    const items = itemsHtml(available);
    if (needle && !available.length) return '';
    let empty = '';
    if (!available.length && byKey.size) empty = msg('analysis.l660_0');
    return `<section class="analysis-purpose-group" data-purpose="${group.id}">`
      + `<h4>${escapeHtml(group.label)}</h4>`
      + `<ul>${items}${empty}</ul></section>`;
  }).filter(Boolean);

  // 注册表里有、但不属于任何已知目的的方法（插件方法默认落点）。
  const extras = filterItems(visible.filter((item) => !known.has(item.purpose || '')));
  if (extras.length) {
    sections.push(
      `<section class="analysis-purpose-group" data-purpose="${OTHER_PURPOSE_ID}">`
      + `<h4>${escapeHtml(term('analysis.purpose.other'))}</h4>`
      + `<ul>${itemsHtml(extras)}</ul></section>`,
    );
  }
  return sections.join('');
}

/** 对话框的左侧分析库：分组 + 搜索框过滤；调用方另渲染依赖不可用的原因。 */
export function dialogLibraryHtml(methods, selectedKey, filter) {
  return purposeGroupsHtml(methods, selectedKey, filter);
}

/** ③ 设计假设：随方法重建；多重比较是两段式。 */
export function designAssumptionsHtml(key, question) {
  if (key === 'multiple_comparison') {
    const current = question || 'all';
    const options = mcQuestionOptions().map(([value, label]) =>
      `<option value="${escapeHtml(value)}"${value === current ? ' selected' : ''}>`
      + `${escapeHtml(label)}</option>`).join('');
    let html = msg('analysis.l680_0', { options: options });
    if (mcSupported(current)) {
      const tests = mcTestOptions(current);
      html += msg('analysis.l683_0')
        + tests.map(([value, label]) =>
          `<option value="${escapeHtml(value)}">${escapeHtml(label)}</option>`).join('')
        + '</select></label>';
      const hidden = mcShowsControl(current) ? '' : ' hidden';
      html += msg('analysis.l688_0', { hidden: hidden })
        + msg('analysis.l689_0');
    } else {
      const what = current === 'none' ? term('analysis.l691_0') : term('analysis.l691_1');
      html += msg('analysis.l692_0')
        + msg('analysis.l693_0', { what: what });
    }
    return html;
  }
  if (key === 'anova') {
    return '<label class="analysis-check"><input id="analysis-equal-var" type="checkbox" checked>'
      + msg('analysis.l699_0')
      + msg('analysis.l700_0');
  }
  if (key === 'linear_regression') {
    return msg('analysis.l703_0')
      + msg('analysis.l704_0')
      + msg('analysis.l705_0')
      + msg('analysis.l706_0');
  }
  if (key === 'boxplot') {
    return '<label class="analysis-check"><input id="analysis-overlay-points" type="checkbox"> '
      + `${escapeHtml(term('analysis.plot.overlay', '叠加原始点'))}</label>`
      + '<label class="analysis-check"><input id="analysis-show-outliers" type="checkbox" checked> '
      + `${escapeHtml(term('analysis.plot.outliers', '显示离群点'))}</label>`
      + `<label>${escapeHtml(term('analysis.plot.title', '图题'))} `
      + msg('analysis.l714_0')
      + `<label>${escapeHtml(term('analysis.plot.ylabel', 'Y 轴标签'))} `
      + msg('analysis.l716_0');
  }
  if (key === 'line_chart') {
    const errorOptions = [
      ['sd', term('analysis.plot.error.sd', 'SD')],
      ['sem', term('analysis.plot.error.sem', 'SEM')],
      ['none', term('analysis.plot.error.none', '无')],
    ].map(([value, label]) => `<option value="${escapeHtml(value)}">${escapeHtml(label)}</option>`).join('');
    return `<label>${escapeHtml(term('analysis.plot.x', 'X 轴来源'))} `
      + '<select id="analysis-plot-x">'
      + `<option value="group">${escapeHtml(term('analysis.plot.x.group', '组别'))}</option>`
      + `<option value="sample">${escapeHtml(term('analysis.plot.x.sample', '时点'))}</option>`
      + '</select></label>'
      + `<label>${escapeHtml(term('analysis.plot.error', '误差线'))} `
      + `<select id="analysis-error">${errorOptions}</select></label>`
      + '<label class="analysis-check"><input id="analysis-overlay-points" type="checkbox"> '
      + `${escapeHtml(term('analysis.plot.overlay', '叠加原始点'))}</label>`
      + `<label>${escapeHtml(term('analysis.plot.title', '图题'))} `
      + msg('analysis.l734_0')
      + `<label>${escapeHtml(term('analysis.plot.ylabel', 'Y 轴标签'))} `
      + msg('analysis.l736_0');
  }
  if (TESTS[key]) {
    const selected = defaultTestFor(key);
    return msg('analysis.l740_0')
      + testOptions(key).map(([value, label]) =>
        `<option value="${escapeHtml(value)}"${value === selected ? ' selected' : ''}>`
        + `${escapeHtml(label)}</option>`).join('')
      + '</select></label>';
  }
  if (key === 'dose_response') {
    return msg('analysis.l747_0')
      + MODELS.map((model) => `<option value="${model}">${model}</option>`).join('')
      + '</select></label>'
      + msg('analysis.l750_0')
      + msg('analysis.l751_0');
  }
  return msg('analysis.l753_0');
}

/** ③ 报告选项：置信水平百分数（95 → α0.05）+ 附加图型 + 分组维度。
 *  b-895：「生成图」布尔开关改成「附加图」选择（不生成 / 箱线图 / 折线图）；
 *  方法自带图仍照常生成（后端 ``params.figure`` 默认 True），这里只决定额外画哪张。 */
export function reportOptionsHtml() {
  const figureOptions = [
    ['', 'analysis.figure.none'],
    ['boxplot', 'analysis.figure.boxplot'],
    ['line_chart', 'analysis.figure.line_chart'],
  ].map(([value, code]) =>
    `<option value="${escapeHtml(value)}">${escapeHtml(term(code, ''))}</option>`).join('');
  return msg('analysis.l766_0')
    + '<input id="analysis-confidence" type="number" step="0.1" min="50" max="99.9" value="95">'
    + '</label>'
    + msg('analysis.l769_0')
    + `<label>${escapeHtml(term('analysis.figure.label', ''))} `
    + `<select id="analysis-figure-type">${figureOptions}</select></label>`
    + `<p class="hint">${escapeHtml(term('analysis.figure.hint', ''))}</p>`
    + '<div id="analysis-figure-params"></div>'
    /* b-812：慢性跨时点比较——按 组别 × 时点 分开，避免多篇记录混成一个 n。 */
    + msg('analysis.l775_0')
    + '<select id="analysis-group-by">'
    + msg('analysis.l777_0')
    + msg('analysis.l778_0')
    + '</select>'
    + '</label>';
}

/** 从控件值组装 params（纯函数）：置信水平换算成 α，其余原样透传给后端。 */
export function buildParams(input) {
  const source = input || {};
  const params = { alpha: confidenceToAlpha(source.confidence) };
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
  if (source.method === 'anova') {
    params.equal_var = source.equal_var !== false;
    if (source.series) params.series = source.series;
    if (source.figure !== undefined) params.figure = Boolean(source.figure);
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

function renderDialogLibrary() {
  const html = dialogLibraryHtml(state.availableMethods, state.method, state.methodFilter);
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

function renderDialogParams() {
  const design = byId('analysis-param-design');
  if (design) {
    design.innerHTML = designAssumptionsHtml(state.method, state.mcQuestion);
    const question = byId('analysis-mc-question');
    if (question) {
      question.addEventListener('change', () => {
        state.mcQuestion = question.value;
        renderDialogParams();
      });
    }
  }
  const report = byId('analysis-param-report');
  if (report && !report.innerHTML.trim()) {
    report.innerHTML = reportOptionsHtml();
    const confidence = byId('analysis-confidence');
    if (confidence) confidence.addEventListener('input', syncConfidenceHint);
    syncConfidenceHint();
    const figureType = byId('analysis-figure-type');
    if (figureType) figureType.addEventListener('change', renderFigureParams);
    renderFigureParams();
  }
  setParamTab();
}

function setParamTab() {
  const design = byId('analysis-param-design');
  const report = byId('analysis-param-report');
  if (design) design.hidden = state.paramTab !== 'design';
  if (report) report.hidden = state.paramTab !== 'report';
  const tabs = document.querySelectorAll('#analysis-param-tabs [data-param-tab]');
  tabs.forEach((tab) => {
    const active = tab.dataset.paramTab === state.paramTab;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
  });
}

function syncConfidenceHint() {
  const input = byId('analysis-confidence');
  const hint = byId('analysis-confidence-hint');
  if (!input || !hint) return;
  const alpha = confidenceToAlpha(input.value);
  hint.textContent = msg('analysis.l1316_0', { value: fmt(input.value, 6), alpha: fmt(alpha, 6) });
}

/** b-895：把箱线图 / 折线图的专属控件挂到「附加图」下拉下面。
 *  直接复用 designAssumptionsHtml 里既有的两个分支，参数能力不搬家、不丢失。 */
function renderFigureParams() {
  const host = byId('analysis-figure-params');
  const select = byId('analysis-figure-type');
  if (!host || !select) return;
  const type = select.value;
  host.innerHTML = type === 'boxplot' || type === 'line_chart'
    ? designAssumptionsHtml(type)
    : '';
}

function openAnalysisDialog(host) {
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
  const search = byId('analysis-lib-search');
  if (search) search.value = '';
  if (!state.method) {
    state.method = pickDefaultMethod(state.availableMethods);
  }
  const message = byId('analysis-dialog-message');
  if (message) message.textContent = '';
  renderDialogLibrary();
  renderDialogParams();
  // b-895：每次打开都从「不生成附加图」开始，避免上次的图型残留到下一次运行。
  const figureType = byId('analysis-figure-type');
  if (figureType) {
    figureType.value = '';
    renderFigureParams();
  }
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
      if (!target || target.name !== 'analysis-method') return;
      state.method = target.value;
      state.mcQuestion = 'all';
      renderDialogParams();
    });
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
    });
  }
  const ok = byId('analysis-dialog-ok');
  if (ok) ok.addEventListener('click', () => confirmDialog(host));
}

function confirmDialog(host) {
  const message = byId('analysis-dialog-message');
  const fail = (text) => {
    if (message) message.textContent = text;
  };
  if (!state.method) {
    fail(msg('analysis.l1400_0'));
    return;
  }
  if (state.method === 'multiple_comparison' && !mcSupported(state.mcQuestion)) {
    fail(msg('analysis.l1404_0'));
    return;
  }
  const table = activeTable();
  if (!table || !table.selected.size) {
    fail(msg('analysis.l1409_0'));
    return;
  }
  const dialog = byId('analysis-dialog');
  if (dialog) dialog.close();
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

/**
 * 结果标签页的渲染入口（由 view_analysis_result.mjs 调用）。
 *
 * 内存里有结果（且 analysis_id 对得上）就直接画；否则按标签上的 ``analysisId``
 * 调 ``/api/analysis/read`` 从磁盘读回（b-735：结果与图的磁盘身份）。异步——
 * ``onShow`` 不 await，标签切换不被阻塞；用 ``resultRenderSeq`` 防晚到覆盖。
 */
export async function renderAnalysisResult(tab, host) {
  const body = byId('analysis-result-body');
  if (!body) return;
  const title = byId('analysis-result-title');
  if (title) title.textContent = tab && tab.title ? tab.title : term('analysis.l1457_0');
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
  if (entry && !needsDiskFigures
      && (!analysisId || !entry.analysisId || entry.analysisId === analysisId)) {
    body.innerHTML = resultHtml(entry.data, entry.method, labels);
    return;
  }

  if (!analysisId) {
    body.innerHTML = msg('analysis.l1481_0');
    return;
  }
  const project = host.app && host.app.state ? host.app.state.project : '';
  if (!project) {
    body.innerHTML = msg('analysis.l1486_0');
    return;
  }

  body.innerHTML = msg('analysis.l1490_0');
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
    body.innerHTML = resultHtml(data, data.method, labels);
  } catch (error) {
    if (seq !== resultRenderSeq) return;
    body.innerHTML = msg('analysis.l1509_0')
      + msg('analysis.l1510_0', { analysisId: escapeHtml(analysisId), error: escapeHtml(error.message || String(error)) });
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

async function runAnalysis(host) {
  const app = host.app;
  const table = activeTable();
  const method = state.method;
  const readValue = (id) => {
    const el = byId(id);
    return el ? el.value : '';
  };
  const params = buildParams({
    method,
    question: state.mcQuestion,
    confidence: readValue('analysis-confidence') || undefined,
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
  });
  const payload = buildRunPayload({
    path: app.state.project,
    exp: app.state.exp,
    method,
    recordIds: table ? Array.from(table.selected) : [],
    params,
  });

  const openButton = byId('analysis-open-dialog');
  if (openButton) openButton.disabled = true;
  setMessage(host, msg('analysis.l1625_0'));
  try {
    const body = await app.api('/api/analysis/run', app.postOptions(payload));
    const data = (body && body.data) || {};
    openResultTab(host, method, payload.record_ids, data);
    loadHistory(host);  // 刚落盘一条：刷新历史列表（不阻塞结果页）
    setMessage(
      host,
      msg('analysis.l1633_0', { analysis_id: data.analysis_id, method: data.method || method }),
    );
  } catch (error) {
    setMessage(host, analysisErrorText(error) || msg('analysis.l1636_0', { message: error.message }), true);
  } finally {
    if (openButton) openButton.disabled = false;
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
  setMessage(host, '');
  loadMethods(host).then(() => {
    if (byId('analysis-dialog') && byId('analysis-dialog').open) renderDialogLibrary();
  });
  loadRecords(host);
  renderDataTable(host);
  loadHistory(host);
}
