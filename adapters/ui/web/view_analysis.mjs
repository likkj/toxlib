/* Experiment analysis view descriptor (b-596). */
import { registerView } from './view_registry.mjs';
import { renderAnalysisView } from './analysis.js';

registerView({
  id: 'analysis',
  sectionId: 'view-analysis',
  titleCode: 'shell.view.analysis',
  /* b-611：右栏「本页信息」在分析视图下要能列出统计术语；只引用 labels.json 的 code，
   * 定义 / 英文 / 别名都从那里读（b-441 的机制不变）。 */
  glossary: [
    'stats.welch',
    'stats.student_t',
    'stats.paired_t',
    'stats.mann_whitney',
    'stats.kruskal',
    'stats.levene',
    'stats.bartlett',
    'stats.fligner',
    'stats.normaltest',
    'stats.anderson',
    'stats.shapiro',
    'stats.normality',
    'stats.variance_homogeneity',
    'stats.tukey',
    'stats.dunn',
    'stats.games_howell',
    'stats.dunnett',
    'stats.multiple_comparison',
    'stats.ec50',
    'stats.dose_response',
    'stats.confidence_level',
    'stats.confidence_interval',
    'stats.p_value',
    'stats.significance_stars',
    'stats.anova',
  ],
  tool: {
    order: 9,
    labelCode: 'shell.tool.analysis',
    needsProject: true,
  },
  onShow(tab, host) {
    renderAnalysisView(host);
  },
  statusText(ctx) {
    return ctx.term('shell.view.analysis', 'analysis');
  },
  tree: {
    kind: 'analysis_entry',
    activate(node, host) {
      /* 入口挂在实验节点下：先切到该实验再打开本视图，记录列表按该实验过滤。 */
      host.selectExperiment(node.expId);
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
