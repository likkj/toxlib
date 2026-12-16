/* 试剂计划视图（b-522）：右栏名词索引排除 plan-glossary 已列条目。
 * b-542：实验节点下新增「计算试剂」树入口；kind 不能复用 'reagent'
 * （那已被 view_reagents 的试剂叶节点占用，viewForTreeKind 每 kind 至多一个视图）。 */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'reagent',
  sectionId: 'view-reagent',
  titleCode: 'shell.view.reagent',
  glossary: [
    'reagent.plan', 'shell.reagent.recipe', 'shell.reagent.product',
    'shell.reagent.lysate_title', 'shell.reagent.why_once',
    'glossary.folds', 'glossary.supernatant',
  ],
  glossaryExclude(ctx) {
    return ctx.app.GLOSSARY_CODES;
  },
  tool: {
    order: 1,
    labelCode: 'shell.tool.reagent',
    needsProject: true,
    needsExperiment: true,
  },
  actions: [{ action: 'reagent' }],
  restorable: true,
  onShow(tab, host) {
    host.app.loadReagentDesign();
  },
  tree: {
    kind: 'reagent_plan',
    activate(node, host) {
      /* 先切实验：activateView 不会自动切，否则读到 app.state.exp 的旧值。 */
      host.selectExperiment(node.expId);
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
  statusText(ctx) {
    const detail = ctx.app.state.reagentDesign;
    if (!detail) return '';
    return (
      `${ctx.term('shell.overview.indicators', '检测指标')}：${(detail.selected || []).join(' / ') || '—'} · ` +
      `${ctx.term('shell.overview.run_calc', '计算器版本')}：${ctx.shell.calcVersion || '—'}`
    );
  },
}, { builtin: true });
