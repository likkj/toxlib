/* analysis-toolkit 结果页「进入 Prism 修改图」的纯函数（b-1376）。
 *
 * 不 import 宿主模块、不碰 document：可被 node 直接 import 做断言。
 * 与后端 prism_builder.py 的 method_support 保持同一套 (method, params) 判定口径；
 * 后端仍是最终权威（会再读磁盘清单与同数据兄弟分析 params 复核）。
 */

export const PRISM_BUILD_ACTION = 'analysis-toolkit.build-prism';
export const PRISM_BUTTON_LABEL = '进入 Prism 修改图';
export const PRISM_FILE_FILETYPE = Object.freeze({ label: 'Prism 工程', pattern: '*.prism' });

const T_TEST_COMPAT = Object.freeze({
  student: ['unpaired', 'normal'],
  welch: ['unpaired', 'normal'],
  paired: ['paired', 'normal'],
  lognormal_welch: ['unpaired', 'lognormal'],
  lognormal_t: ['unpaired', 'lognormal'],
  ratio_paired: ['paired', 'lognormal'],
  mannwhitney: ['unpaired', 'nonparametric'],
  kolmogorov_smirnov: ['unpaired', 'nonparametric'],
  wilcoxon: ['paired', 'nonparametric'],
});
const T_TEST_RESOLVED = Object.freeze({
  'unpaired|normal': 'welch',
  'paired|normal': 'paired',
  'unpaired|lognormal': 'lognormal_welch',
  'paired|lognormal': 'ratio_paired',
  'unpaired|nonparametric': 'mannwhitney',
  'paired|nonparametric': 'wilcoxon',
});
const T_TEST_NEW_KEYS = [
  'design', 'distribution', 'alternative', 'difference_order', 'ci',
  'effect_sizes', 'aicc', 'residuals', 'residual_diagnostics',
];
const ORDINARY_ALL_TESTS = Object.freeze({
  tukey: 'TUKEY',
  bonferroni: 'BONFERRONI_DUNN',
  sidak: 'BONFERRONI_SIDAK',
  holm_sidak: 'HOLM_SIDAK',
  newman_keuls: 'NEWMAN_KEULS',
});
const ORDINARY_CONTROL_TESTS = Object.freeze({ dunnett: 'DUNNET' });
const FDR_TESTS = Object.freeze({ bh: 'BENJAMINI_HOCHBERG', by: 'BENJAMINI_YEKUTIELI' });
const WELCH_ALL_TESTS = Object.freeze({ games_howell: 'GAMES_HOWELL' });
const WELCH_CONTROL_TESTS = Object.freeze({ dunnett_t3: 'DUNNET_T3', dunnett: 'DUNNET_T3' });
const PARENT_ONLY = Object.freeze({
  normality: '正态性检验',
  variance_homogeneity: '方差齐性检验',
  multiple_comparison: '多重比较',
});

function flag(value, fallback = false) {
  if (value === undefined || value === null || value === '') return fallback;
  if (typeof value === 'boolean') return value;
  if (typeof value === 'number') return Boolean(value);
  const text = String(value).trim().toLowerCase();
  if (['true', '1', 'yes', 'y', 'on'].includes(text)) return true;
  if (['false', '0', 'no', 'n', 'off'].includes(text)) return false;
  return fallback;
}

function closed(code, reason) {
  return { open: false, code, reason };
}

function ok(extra = {}) {
  return { open: true, code: 'OK', reason: '', ...extra };
}

/** 按 toxlib statistics.t_test 口径解析有效检验 / 设计 / 分布。 */
export function effectiveTTest(params) {
  const p = params || {};
  const testRaw = String(p.test || '').trim().toLowerCase();
  const design = String(p.design || '').trim().toLowerCase();
  const distribution = String(p.distribution || '').trim().toLowerCase();
  const newExplicit = T_TEST_NEW_KEYS.some((key) => p[key] !== undefined && p[key] !== null);
  let test = testRaw;
  if (!test) {
    if (!design && !distribution && !newExplicit) {
      test = 'student';
    } else {
      test = T_TEST_RESOLVED[`${design || 'unpaired'}|${distribution || 'normal'}`] || '';
    }
  }
  const compat = T_TEST_COMPAT[test];
  if (!compat) return { test, design, distribution, known: false };
  if (design && design !== compat[0]) {
    return { test, design, distribution: compat[1], known: false };
  }
  if (distribution && distribution !== compat[1]) {
    return { test, design: compat[0], distribution, known: false };
  }
  return { test, design: compat[0], distribution: compat[1], known: true };
}

function mcPlan(params, equalVar) {
  const p = params || {};
  const question = String(p.mc_question || '').trim().toLowerCase();
  if (!question || question === 'none') return { present: false };
  const approach = String(p.mc_approach || 'hypothesis').trim().toLowerCase();
  let test = String(p.mc_test || '').trim().toLowerCase();
  if (approach === 'hypothesis' && !test) {
    if (question === 'all') test = equalVar ? 'tukey' : 'games_howell';
    else if (question === 'control') test = equalVar ? 'dunnett' : 'dunnett_t3';
  }
  return {
    present: true,
    question,
    approach,
    test,
    fdr_method: String(p.mc_fdr_method || 'bh').trim().toLowerCase(),
    fdr_q: Number(p.mc_fdr_q === undefined || p.mc_fdr_q === '' ? 5 : p.mc_fdr_q),
    adjusted_p: flag(p.mc_adjusted_p, true),
    swap: flag(p.mc_swap_direction, false),
    alpha: Number(p.mc_alpha === undefined || p.mc_alpha === '' ? (p.alpha === undefined || p.alpha === '' ? 0.05 : p.alpha) : p.mc_alpha),
  };
}

function ordinaryMcSupport(plan) {
  if (!plan.present) return ok();
  const { question, approach, test } = plan;
  if (question === 'all') {
    if (approach === 'hypothesis') {
      if (!ORDINARY_ALL_TESTS[test]) {
        if (test === 'dunn') {
          return closed('ANOVA_POSTHOC_PENDING',
            'Dunn 只用于 Kruskal-Wallis（Prism 会把 ordinary ANOVA 的 DUNN '
            + '静默归一化为 Holm-Šídák），本期置灰');
        }
        return closed('ANOVA_POSTHOC_PENDING',
          `ANOVA 事后检验 ${test || '（空）'} 未在已核白名单`
          + `（${Object.keys(ORDINARY_ALL_TESTS).join(' / ')}）内，本期置灰`);
      }
      return ok();
    }
    if (approach === 'fdr') {
      if (!FDR_TESTS[plan.fdr_method]) {
        return closed('ANOVA_POSTHOC_PENDING',
          `FDR 算法 ${plan.fdr_method} 未核，本期置灰（已开放 bh / by）`);
      }
      return ok();
    }
    if (approach === 'none') return ok();
    return closed('ANOVA_POSTHOC_PENDING', `未知多重比较路线 ${approach}，本期置灰`);
  }
  if (question === 'control') {
    if (approach === 'hypothesis' && ORDINARY_CONTROL_TESTS[test]) return ok();
    if (approach === 'hypothesis') {
      return closed('ANOVA_POSTHOC_PENDING',
        `ANOVA 控制组事后检验 ${test || '（空）'} 未核；本期只开放 Dunnett`);
    }
    return closed('ANOVA_POSTHOC_PENDING',
      'ANOVA 控制组事后检验的 FDR / 不校正路线尚未核实，本期置灰');
  }
  if (question === 'pairs') {
    return closed('ANOVA_POSTHOC_PAIRS_PENDING',
      '多重比较「指定配对（pairs）」的 Prism selectedPairIDList 形状未核，本期置灰');
  }
  if (question === 'trend') {
    return closed('ANOVA_POSTHOC_TREND_PENDING',
      '多重比较「线性趋势（trend）」本期未开放，置灰');
  }
  return closed('ANOVA_POSTHOC_PENDING', `未知多重比较目标 ${question}，本期置灰`);
}

function welchMcSupport(plan) {
  if (!plan.present) return ok();
  const { question, approach, test } = plan;
  if (approach !== 'hypothesis') {
    return closed('ANOVA_POSTHOC_PENDING',
      'Welch ANOVA 的 FDR / 不校正事后检验路线尚未核实，本期置灰');
  }
  if (question === 'all') {
    if (WELCH_ALL_TESTS[test]) return ok();
    return closed('ANOVA_POSTHOC_PENDING',
      `Welch ANOVA 全配对事后检验 ${test || '（空）'} 未核；本期只开放 Games-Howell`);
  }
  if (question === 'control') {
    if (WELCH_CONTROL_TESTS[test]) return ok();
    return closed('ANOVA_POSTHOC_PENDING',
      `Welch ANOVA 对照比较 ${test || '（空）'} 未核；本期只开放 Dunnett T3`);
  }
  if (question === 'pairs') {
    return closed('ANOVA_POSTHOC_PAIRS_PENDING',
      '多重比较「指定配对（pairs）」的 Prism selectedPairIDList 形状未核，本期置灰');
  }
  if (question === 'trend') {
    return closed('ANOVA_POSTHOC_TREND_PENDING',
      '多重比较「线性趋势（trend）」本期未开放，置灰');
  }
  return closed('ANOVA_POSTHOC_PENDING', `未知多重比较目标 ${question}，本期置灰`);
}

/** （method, params）二级判定；与后端 prism_builder.method_support 同口径。 */
export function methodSupport(method, params) {
  const name = String(method || '').trim().toLowerCase();
  const p = params || {};
  if (name === 't_test') {
    const eff = effectiveTTest(p);
    if (!eff.known) {
      return closed('T_TEST_INVALID_PARAMS',
        `t 检验参数无法解析（test=${eff.test || ''} / design=${eff.design || ''} / distribution=${eff.distribution || ''}）`);
    }
    if (eff.test === 'student') return ok({ test: 'student', design: 'unpaired' });
    if (eff.test === 'paired') return ok({ test: 'paired', design: 'paired' });
    if (eff.test === 'welch') {
      return closed('T_TEST_WELCH_PENDING',
        'Welch t 检验（不等方差）的 Prism 节点参数尚未核实，本期置灰；可改用 Student t 检验或配对 t 检验');
    }
    if (eff.test === 'mannwhitney' || eff.test === 'kolmogorov_smirnov') {
      const label = eff.test === 'mannwhitney' ? 'Mann-Whitney U' : 'Kolmogorov-Smirnov';
      return closed('T_TEST_NONPARAMETRIC_PENDING', `非参数 t 检验扩展（${label}）本期置灰`);
    }
    if (eff.test === 'wilcoxon') {
      return closed('T_TEST_WILCOXON_PENDING', 'Wilcoxon 配对符号秩检验的 Prism 模板尚未核实，本期置灰');
    }
    if (['lognormal_welch', 'lognormal_t', 'ratio_paired'].includes(eff.test)) {
      return closed('T_TEST_LOGNORMAL_PENDING', `对数正态 / 比值扩展 t 检验（${eff.test}）本期置灰`);
    }
    return closed('T_TEST_EXTENDED_PENDING', `t 检验类型 ${eff.test} 尚未接入 Prism 构建器，本期置灰`);
  }
  if (name === 'rank_test') {
    const test = String(p.test || 'mannwhitney').trim().toLowerCase();
    if (test === 'kruskal') return ok({ test: 'kruskal' });
    if (test === 'mannwhitney') {
      return closed('RANK_TEST_MANNWHITNEY_PENDING',
        'Mann-Whitney U 秩和检验的 Prism 模板尚未核实，本期置灰；Kruskal-Wallis + Dunn 已开放');
    }
    return closed('RANK_TEST_EXTENDED_PENDING', `秩检验类型 ${test} 本期置灰`);
  }
  if (name === 'anova') {
    const design = String(p.design || 'unpaired').trim().toLowerCase();
    const distribution = String(p.distribution || 'normal').trim().toLowerCase();
    const equalVar = flag(p.equal_var, true);
    if (['paired', 'matched', 'repeated'].includes(design)) {
      if (distribution !== 'normal') {
        return closed('ANOVA_RM_DISTRIBUTION_PENDING',
          `重复测量 ANOVA 仅支持正态分布假设（当前 ${distribution}），本期置灰`);
      }
      return ok({ design: 'rm', equal_var: equalVar });
    }
    if (!['unpaired', 'unmatched', 'independent', ''].includes(design)) {
      return closed('ANOVA_DESIGN_PENDING', `未知实验设计 ${design}，本期置灰`);
    }
    if (distribution === 'lognormal') {
      return closed('ANOVA_LOGNORMAL_PENDING', '对数正态 ANOVA 的 Prism 模板尚未核实，本期置灰');
    }
    if (distribution === 'nonparametric') {
      return closed('ANOVA_NONPARAMETRIC_PENDING',
        '非参数 ANOVA 本期置灰；请改用秩检验（Kruskal-Wallis + Dunn）');
    }
    if (distribution !== 'normal') {
      return closed('ANOVA_DISTRIBUTION_PENDING', `分布假设 ${distribution} 本期置灰`);
    }
    const plan = mcPlan(p, equalVar);
    const support = equalVar ? ordinaryMcSupport(plan) : welchMcSupport(plan);
    if (!support.open) return support;
    return ok({ design: 'unpaired', equal_var: equalVar });
  }
  if (name === 'linear_regression') return ok();
  if (Object.prototype.hasOwnProperty.call(PARENT_ONLY, name)) {
    return closed('METHOD_PARENT_ONLY',
      `${PARENT_ONLY[name]}已内嵌在父分析节点（ANOVA / t 检验 / 秩检验等）的选项里，`
      + '请到父分析结果页点「进入 Prism 修改图」');
  }
  if (name === 'describe') {
    return closed('METHOD_DESCRIBE_PENDING', '描述统计没有对应的 Prism 分析节点，本期置灰');
  }
  if (name === 'one_sample_test') {
    return closed('METHOD_ONE_SAMPLE_PENDING', '单样本 t 检验 / Wilcoxon 的 Prism 模板尚未核实，本期置灰');
  }
  if (name === 'dose_response') {
    return closed('METHOD_DOSE_RESPONSE_PENDING', '剂量-效应曲线拟合的 Prism 模板尚未核实，本期置灰');
  }
  if (name === 'probit') {
    return closed('METHOD_PROBIT_PENDING', 'Probit / LC50 的 Prism 模板尚未核实，本期置灰');
  }
  if (name === 'qpcr_figures') {
    return closed('METHOD_QPCR_PENDING', 'qPCR 扩增 / 熔解曲线不在 Prism 分析节点范围，本期置灰');
  }
  return closed('UNKNOWN_METHOD', '当前分析方法没有对应的 Prism 节点构建器，本期置灰');
}

/** 结果页上下文 → 按钮可用性。 */
export function supportForContext(context) {
  const src = context || null;
  if (!src || !src.project || !src.analysisId) {
    return closed('NO_ANALYSIS', '没有可用的分析结果：先在分析页运行一次分析');
  }
  if (!src.method) return closed('NO_ANALYSIS', '没有可用的分析结果：缺少分析方法');
  return methodSupport(src.method, src.params || {});
}

/** 构建动作的 payload（路径 / 方法参数由后端从磁盘清单复核）。 */
export function buildRequestPayload(context, rows) {
  const src = context || {};
  const params = src.params || {};
  const recordIds = Array.isArray(src.analysisRecordIds)
    ? src.analysisRecordIds.slice()
    : (Array.isArray(src.recordIds) ? src.recordIds.slice() : []);
  return {
    path: src.project || src.path || '',
    exp: src.exp || null,
    analysis_id: src.analysisId || null,
    record_ids: recordIds,
    rows: Array.isArray(rows) ? rows.slice() : [],
    shape: String(src.method || '').trim().toLowerCase() === 'linear_regression' ? 'xy' : 'wide',
    series: src.series || params.series || '',
    title: params.title ? String(params.title) : '',
  };
}

export function suggestedPrismName(context) {
  const safe = (text, fallback) => {
    const cleaned = String(text || '').replace(/[^0-9A-Za-z._\-一-鿿]+/g, '_').replace(/^[._]+|[._]+$/g, '');
    return cleaned || fallback;
  };
  const exp = safe(context && context.exp, 'analysis');
  const id = safe(context && context.analysisId, 'result');
  return `prism-${exp}-${id}.prism`;
}

export function resultNotice(data) {
  const src = data || {};
  const where = src.file || src.absolute_path || src.name || '文件';
  if (src.opened === false) {
    const why = src.open_error || '系统文件关联不可用';
    return `已写入 ${where}，但无法打开：${why}`;
  }
  const extra = src.sidecar_warning ? `（${src.sidecar_warning}）` : '';
  return `已生成并打开：${where}${extra}`;
}

export function errorText(error) {
  if (!error) return '未知错误';
  if (error.message) return String(error.message);
  if (error.error && error.error.message) return String(error.error.message);
  return String(error);
}

export function errorNotice(error) {
  return `生成失败：${errorText(error)}`;
}
