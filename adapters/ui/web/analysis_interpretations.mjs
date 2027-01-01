/* 分析结果「解读」段落（b-710）。
 *
 * 纯函数：把本次分析 result 里**已经算出的**组名 / 检验名 / 数值填进 labels.json
 * 的模板句（template 字段，占位符 {name}，与 solution.js 的模板约定一致）。
 *
 * 纪律：
 *   - 只做字符串替换，不重算统计量、不改显著性判定、不下因果结论；
 *   - 某个方法拿不到填模板所需的字段时，直接不出这条解读（不凭空造句）；
 *   - 输出带「模板解读」角标，让用户知道这是模板而非人工结论。
 *
 * 模板句的 code / 占位符清单见 labels.json 的 analysis.interpret.* 条目。
 */
import { term, msg } from './app.js';

/* 检验 key → labels.json 里的术语 code（名称一律从术语表取）。 */
const TEST_TERMS = {
  t_test: {
    student: 'stats.student_t',
    welch: 'stats.welch',
    paired: 'stats.paired_t',
    lognormal_welch: 'stats.lognormal_welch_t',
    lognormal_t: 'stats.lognormal_t',
    ratio_paired: 'stats.ratio_paired_t',
    mannwhitney: 'stats.mann_whitney',
    wilcoxon: 'stats.wilcoxon',
    kolmogorov_smirnov: 'stats.kolmogorov_smirnov',
  },
  one_sample_test: {
    t: 'stats.one_sample_t',
    wilcoxon: 'stats.wilcoxon',
  },
  rank_test: {
    mannwhitney: 'stats.mann_whitney',
    kruskal: 'stats.kruskal',
  },
  variance_homogeneity: {
    levene: 'stats.levene',
    bartlett: 'stats.bartlett',
    fligner: 'stats.fligner',
  },
  normality: {
    shapiro: 'stats.shapiro',
    normaltest: 'stats.normaltest',
    anderson: 'stats.anderson',
  },
  multiple_comparison: {
    tukey: 'stats.tukey',
    dunn: 'stats.dunn',
    games_howell: 'stats.games_howell',
    dunnett: 'stats.dunnett',
  },
};

function escapeHtml(value) {
  const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => map[ch]);
}

function has(data, key) {
  return Object.prototype.hasOwnProperty.call(data, key);
}

function pickAt(value, index) {
  return Array.isArray(value) ? value[index] : undefined;
}

/** 按 {name} 占位符插值；替换进去的值做 HTML 转义。 */
function fill(template, values) {
  return String(template).replace(/\{(\w+)\}/g, (_, key) => {
    const value = values[key];
    return value === undefined || value === null ? '' : escapeHtml(value);
  });
}

/**
 * 生成结果页的解读段落。
 *
 * @param {Object} result 后端返回的 result（resultHtml 的 data.result）
 * @param {string} methodKey 分析方法 key（t_test / anova / describe ...）
 * @param {Object} labelsByCode labels.json 的 code → 条目
 * @param {{fmt?: Function, pStars?: Function}} [helpers] 数值格式化 / 星号函数（来自 analysis.js）
 * @returns {string} HTML 片段；字段不足或没有模板时返回空串
 */
export function interpretationHtml(result, methodKey, labelsByCode, helpers = {}) {
  const data = result || {};
  const labels = labelsByCode || {};
  const method = methodKey || data.method || '';
  const fmt = helpers.fmt || ((value) => (
    value === undefined || value === null || value === '' ? '—' : String(value)
  ));
  const pStars = helpers.pStars || (() => '');
  const formatP = helpers.formatP || ((value) => fmt(value));
  const template = (code) => {
    const entry = labels[code];
    return (entry && String(entry.template || '')) || '';
  };
  const term = (code, fallback) => {
    const entry = labels[code];
    return (entry && entry.zh) || fallback || code;
  };
  /* null = 后端判为「不可计算」（与结果摘要同口径）；undefined 不出现。 */
  const stat = (value) => (value === null ? term('analysis_interpretations.l90_0') : fmt(value));
  const starText = (p) => {
    if (p === null || p === undefined || p === '') return '';
    const stars = pStars(p);
    return stars ? `（${stars}）` : '';
  };
  const testName = (test) => {
    const key = String(test || '').toLowerCase();
    const code = TEST_TERMS[method] && TEST_TERMS[method][key];
    return code ? term(code, test) : (test || '');
  };
  /* b-764：解读要回答「检验是否通过 / 组间有无显著差异」，需要 α。
     α 优先取 helpers.alpha（来自 manifest.params.alpha），再退回结果里的 data.alpha；
     都没有时按 Prism 默认 0.05（与 pStars 同一口径）。这是阈值，不是「方向」。 */
  const alphaNumber = (value) => {
    const number = Number(value);
    return Number.isFinite(number) && number > 0 && number < 1 ? number : null;
  };
  const alpha = alphaNumber(helpers.alpha) || alphaNumber(data.alpha) || 0.05;
  /* 显著性判定：p < α = 显著/拒绝原假设；p ≥ α = 不显著/不拒绝；p 缺失 = 无法判定。 */
  const verdict = (p) => {
    if (p === null || p === undefined || p === '') return 'unknown';
    const value = Number(p);
    if (!Number.isFinite(value) || value < 0 || value > 1) return 'unknown';
    return value < alpha ? 'sig' : 'ns';
  };
  const pText = (p) => {
    /* null = 后端判为「不可计算」（与 stat()/摘要 pStat() 同口径）；不能留空，否则出「p = 。」 */
    if (p === null) return term('analysis_interpretations.l90_0', '不可计算');
    if (p === undefined || p === '') return '—';
    return formatP(p);
  };
  const ctx = { template, term, fmt, stat, pText, starText, testName, alpha, verdict };

  const sentences = buildSentences(method, data, ctx);
  if (!sentences.length) return '';
  return (
    `<div class="analysis-interpretation" id="analysis-interpretation" data-method="${escapeHtml(method)}">` +
    `<h3>${escapeHtml(term('analysis.interpret.title', '解读'))} ` +
    `<span class="analysis-interpretation-badge">` +
    `${escapeHtml(term('analysis.interpret.badge', '模板解读'))}</span></h3>` +
    sentences.map((text) => `<p>${text}</p>`).join('') +
    '</div>'
  );
}

function buildSentences(method, data, ctx) {
  const { template, fmt, stat, pText, starText, testName, alpha, verdict } = ctx;
  const out = [];
  const emit = (code, values) => {
    const tpl = template(code);
    if (tpl) out.push(fill(tpl, values));
  };
  const alphaText = fmt(alpha);

  /* 差异类检验的结论：两组逐一比较 / 多组整体。返回判定（sig / ns / unknown）。 */
  const pairVerdict = (group1, group2, p) => {
    const kind = verdict(p);
    if (kind === 'unknown') {
      emit('analysis.interpret.verdict_unknown', {});
      return kind;
    }
    emit(`analysis.interpret.verdict_pair_${kind}`, {
      group1,
      group2,
      p_value: pText(p),
      alpha: alphaText,
    });
    return kind;
  };
  const multiVerdict = (groupNames, p) => {
    const kind = verdict(p);
    if (kind === 'unknown') {
      emit('analysis.interpret.verdict_unknown', {});
      return kind;
    }
    emit(`analysis.interpret.verdict_multi_${kind}`, {
      group_names: groupNames,
      p_value: pText(p),
      alpha: alphaText,
    });
    return kind;
  };
  /* 前提类检验的结论：p ≥ α 不拒绝原假设 = 前提成立；p < α 拒绝 = 前提不成立。 */
  const premiseVerdict = (premise, testNameText, p) => {
    const kind = verdict(p);
    if (kind === 'unknown') {
      emit('analysis.interpret.verdict_premise_unknown', {
        premise,
        test_name: testNameText,
      });
      return kind;
    }
    emit(`analysis.interpret.verdict_premise_${kind === 'sig' ? 'violated' : 'met'}`, {
      premise,
      test_name: testNameText,
      p_value: pText(p),
      alpha: alphaText,
    });
    return kind;
  };
  const directionUnavailable = () => emit('analysis.interpret.direction_unavailable', {});
  /* b-1112：多重比较解读抽成公共片段，独立 MC 与 ANOVA 合并结果共用同一套模板。 */
  const mcTestName = (test) => {
    const key = String(test || '').toLowerCase();
    const code = TEST_TERMS.multiple_comparison[key];
    return code ? ctx.term(code, test) : (test || '');
  };
  const emitMc = (mc, options = {}) => {
    const groups = Array.isArray(mc.groups) ? mc.groups : [];
    const pairs = Array.isArray(mc.pairs) ? mc.pairs : [];
    if (!groups.length || !pairs.length) return;
    emit('analysis.interpret.mc_head', {
      group_names: groups.join('、'),
      k: groups.length,
      test_name: mcTestName(mc.test),
      alpha: fmt(mc.alpha),
      pair_count: pairs.length,
    });
    let sawSig = false;
    pairs.forEach((item) => {
      if (!item || !has(item, 'p_value')) return;
      emit('analysis.interpret.mc_pair', {
        group1: item.group1,
        group2: item.group2,
        p_value: pText(item.p_value),
        stars: starText(item.p_value),
      });
      if (pairVerdict(item.group1, item.group2, item.p_value) === 'sig') sawSig = true;
    });
    /* 校正 p 值只回答「这一对是否显著」，不提供差异方向；有显著对时诚实说明一次。
       ANOVA 合并时若整体检验已发过说明，则不再重复（options.suppressDirection）。 */
    if (sawSig && !options.suppressDirection) directionUnavailable();
  };

  switch (method) {
    case 't_test': {
      const groups = Array.isArray(data.groups) ? data.groups : [];
      if (groups.length !== 2 || !Array.isArray(data.n)
        || !has(data, 'statistic') || !has(data, 'p_value')) return out;
      emit('analysis.interpret.t_test', {
        group1: groups[0],
        group2: groups[1],
        n1: fmt(pickAt(data.n, 0)),
        n2: fmt(pickAt(data.n, 1)),
        test_name: testName(data.test),
        statistic: stat(data.statistic),
        df: fmt(data.df),
        p_value: pText(data.p_value),
        stars: starText(data.p_value),
      });
      const kind = pairVerdict(groups[0], groups[1], data.p_value);
      if (kind === 'sig') {
        const code = String(data.test || '').toLowerCase();
        const directional = ['student', 'welch', 'paired',
          'lognormal_welch', 'lognormal_t', 'ratio_paired'].includes(code);
        if (!directional) {
          /* 秩 / K-S 统计量无方向语义，不拿符号硬推。 */
          directionUnavailable();
          return out;
        }
        /* 方向只从「检验统计量的符号」推：t>0 表示第一组均值更高（Welch / Student
           的 t=(x̄₁−x̄₂)/SE）。b-1587：配对 t 按 Prism 口径取正、不再带方向，
           方向改看均值差（A−B）。b-1592：difference.estimate 会随
           difference_order=second_minus_first 翻成 B−A，不能直接当方向；始终优先
           按 mean[0]−mean[1] 判定，缺均值时才按 difference_order 归一 estimate。 */
        let signed = Number(data.statistic);
        if (String(code) === 'paired') {
          const meanDiff = Number(pickAt(data.mean, 0)) - Number(pickAt(data.mean, 1));
          if (Number.isFinite(meanDiff) && meanDiff !== 0) {
            signed = meanDiff;
          } else {
            const estRaw = data.difference && typeof data.difference === 'object'
              ? Number(data.difference.estimate) : NaN;
            const order = String(data.difference_order || '').toLowerCase();
            const est = order === 'second_minus_first' ? -estRaw : estRaw;
            signed = Number.isFinite(est) ? est : 0;
          }
        }
        if (Number.isFinite(signed) && signed !== 0) {
          const [higher, lower] = signed > 0 ? [groups[0], groups[1]] : [groups[1], groups[0]];
          emit('analysis.interpret.direction_higher', {
            test_name: testName(data.test),
            higher,
            lower,
          });
        } else {
          directionUnavailable();
        }
      }
      return out;
    }

    case 'one_sample_test': {
      const rows = Array.isArray(data.results) && data.results.length
        ? data.results : [data];
      rows.forEach((row) => {
        if (!row || !has(row, 'statistic') || !has(row, 'p_value')) return;
        emit('analysis.interpret.one_sample', {
          group: row.group || '',
          n: fmt(row.n),
          mean: fmt(row.mean),
          test_name: testName(row.test || data.test),
          pop_mean: fmt(data.pop_mean),
          statistic: stat(row.statistic),
          p_value: pText(row.p_value),
          stars: starText(row.p_value),
          alpha: alphaText,
        });
        const kind = verdict(row.p_value);
        if (kind === 'sig') emit('analysis.interpret.one_sample_verdict_sig', {});
        else if (kind === 'ns') emit('analysis.interpret.one_sample_verdict_ns', {});
        else emit('analysis.interpret.verdict_unknown', {});
      });
      return out;
    }

    case 'rank_test': {
      const groups = Array.isArray(data.groups) ? data.groups : [];
      if (!groups.length || !has(data, 'statistic') || !has(data, 'p_value')) return out;
      emit('analysis.interpret.rank_test', {
        group_names: groups.join('、'),
        k: groups.length,
        test_name: testName(data.test),
        statistic: stat(data.statistic),
        p_value: pText(data.p_value),
        stars: starText(data.p_value),
      });
      const kind = groups.length === 2
        ? pairVerdict(groups[0], groups[1], data.p_value)
        : multiVerdict(groups.join('、'), data.p_value);
      /* 秩统计量（U / H）没有方向信息，不拿均值大小硬凑差异方向。 */
      if (kind === 'sig') directionUnavailable();
      return out;
    }

    case 'variance_homogeneity': {
      const groups = Array.isArray(data.groups) ? data.groups : [];
      if (!groups.length || !has(data, 'statistic') || !has(data, 'p_value')) return out;
      emit('analysis.interpret.variance', {
        group_names: groups.join('、'),
        k: groups.length,
        test_name: testName(data.test),
        statistic: stat(data.statistic),
        p_value: pText(data.p_value),
        stars: starText(data.p_value),
      });
      premiseVerdict(
        ctx.term('analysis.premise.variance', '方差齐性'),
        testName(data.test),
        data.p_value,
      );
      return out;
    }

    case 'normality': {
      const groups = Array.isArray(data.groups) ? data.groups : [];
      groups.forEach((item) => {
        if (!item || !has(item, 'statistic') || !has(item, 'p_value')) return;
        emit('analysis.interpret.normality_row', {
          group: item.group,
          n: fmt(item.n),
          test_name: testName(item.test || data.test),
          statistic: stat(item.statistic),
          p_value: pText(item.p_value),
          stars: starText(item.p_value),
        });
        premiseVerdict(
          ctx.term('analysis.premise.normality', '正态性'),
          testName(item.test || data.test),
          item.p_value,
        );
      });
      return out;
    }

    case 'multiple_comparison': {
      emitMc(data);
      return out;
    }

    case 'anova': {
      if (!has(data, 'statistic') || !has(data, 'p_value')
        || !has(data, 'df_between') || !has(data, 'df_within')) return out;
      const groups = Array.isArray(data.summary) ? data.summary : (data.groups || []);
      emit('analysis.interpret.anova', {
        k: groups.length || fmt(undefined),
        statistic: stat(data.statistic),
        df_between: fmt(data.df_between),
        df_within: fmt(data.df_within),
        p_value: pText(data.p_value),
        stars: starText(data.p_value),
        alpha: fmt(data.alpha),
      });
      const names = Array.isArray(data.groups)
        ? data.groups
        : groups.map((item) => (item && item.group ? item.group : item));
      const kind = multiVerdict(names.join('、'), data.p_value);
      /* F 统计量恒非负，ANOVA 本身不给组间方向。 */
      if (kind === 'sig') directionUnavailable();
      /* b-1112：同一分析里的多重比较结果复用同一套解读模板（方向说明不重复发）。 */
      if (data.multiple_comparisons && typeof data.multiple_comparisons === 'object') {
        emitMc(data.multiple_comparisons, { suppressDirection: kind === 'sig' });
      }
      return out;
    }

    case 'describe': {
      const groups = Array.isArray(data.groups) ? data.groups : [];
      groups.forEach((item) => {
        if (!item || !has(item, 'mean')) return;
        emit('analysis.interpret.describe_row', {
          group: item.group,
          n: fmt(item.n),
          mean: fmt(item.mean),
          sd: fmt(item.sd),
          median: fmt(item.median),
          min: fmt(item.min),
          max: fmt(item.max),
        });
      });
      return out;
    }

    case 'linear_regression': {
      const curves = Array.isArray(data.curves) ? data.curves : [];
      curves.forEach((item) => {
        if (!item || !has(item, 'r_squared')) return;
        emit('analysis.interpret.regression_row', {
          sample: item.sample,
          n: fmt(item.n),
          slope: fmt(item.slope),
          intercept: fmt(item.intercept),
          r_squared: stat(item.r_squared),
          f_stat: stat(item.f_stat),
          p_value: pText(item.p_value),
          stars: starText(item.p_value),
        });
        const kind = verdict(item.p_value);
        if (kind === 'unknown') {
          emit('analysis.interpret.verdict_unknown', {});
          return;
        }
        emit(
          kind === 'sig'
            ? 'analysis.interpret.verdict_slope_sig'
            : 'analysis.interpret.verdict_slope_ns',
          { sample: item.sample, p_value: pText(item.p_value), alpha: alphaText },
        );
        if (kind === 'sig') {
          /* 回归的方向来自斜率符号本身（事实），不额外推断因果。 */
          const slope = Number(item.slope);
          if (Number.isFinite(slope) && slope !== 0) {
            emit(
              slope > 0
                ? 'analysis.interpret.direction_positive'
                : 'analysis.interpret.direction_negative',
              { slope: fmt(item.slope) },
            );
          } else {
            directionUnavailable();
          }
        }
      });
      return out;
    }

    case 'dose_response': {
      const rows = Array.isArray(data.ed) ? data.ed : [];
      rows.forEach((item) => {
        if (!item || item.estimate === undefined || item.estimate === null) return;
        emit('analysis.interpret.dose_response', {
          curve: item.curve,
          p: item.p,
          estimate: fmt(item.estimate),
          se: fmt(item.se),
          lower: fmt(item.lower),
          upper: fmt(item.upper),
        });
      });
      return out;
    }

    default:
      return out;
  }
}
