/* 分析结果标签页（b-613）：共享 DOM（index.html 的 #view-analysis-result），
 * 标签身份 = resultTabKey（方法 + 记录批次），由 openTab 的 key 选项携带。
 * 结果数据存在 analysis.js 的内存 Map 里，切回标签时从这里重画，不重复请求。 */
import { registerView } from './view_registry.mjs';
import { renderAnalysisResult } from './analysis.js';

registerView({
  id: 'analysis-result',
  sectionId: 'view-analysis-result',
  titleCode: 'shell.view.analysis_result',
  /* 结果只在内存里：别把「上次编辑是分析结果」恢复成一个没有数据的空标签。 */
  persistEditor: false,
  /* b-706：结果页右栏的术语跟着「这次跑出来的东西」走——检验方法名、
   * Levene / Shapiro 假设检验、ANOVA 的 F 检验、p 值 / 星号 / 95% CI、
   * EC50 与剂量-效应；不复用分析视图那串设计期术语（多重比较、Tukey/Dunnett 等）。 */
  glossary: [
    'stats.welch',
    'stats.student_t',
    'stats.paired_t',
    'stats.mann_whitney',
    'stats.kruskal',
    'stats.levene',
    'stats.shapiro',
    'stats.anova',
    'stats.p_value',
    'stats.significance_stars',
    'stats.confidence_interval',
    'stats.ec50',
    'stats.dose_response',
  ],
  onShow(tab, host) {
    renderAnalysisResult(tab, host);
  },
  statusText(ctx) {
    const tab = (ctx.shell.tabs || []).find((item) => item.id === ctx.shell.activeTabId);
    return `${ctx.term('shell.view.analysis', '分析')}：${tab ? tab.title : '—'}`;
  },
}, { builtin: true });
