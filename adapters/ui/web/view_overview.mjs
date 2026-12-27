/* 实验概览视图（b-522）：逻辑 id overview 的 DOM section 是 view-experiment。 */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'overview',
  sectionId: 'view-experiment',
  titleCode: 'shell.view.overview',
  glossary: [
    'experiment.goal', 'experiment.indicators', 'units', 'bio_repeats',
    'group.tech_repeats', 'plate.id', 'run', 'shell.overview.run_consistent',
  ],
  actions: [{ action: 'overview' }],
  restorable: true,
  onShow(tab, host) {
    host.renderOverview();
    host.refreshRunsIfContextChanged();
  },
  statusText(ctx) {
    const detail = ctx.shell.overviewDetail;
    if (!detail) return '';
    return (
      `${ctx.term('shell.overview.goal', '实验目的')}：${ctx.app.experimentTypeLabel(detail.goal)} · ` +
      `${ctx.term('shell.overview.indicators', '检测指标')}：${(detail.selected || []).join(' / ') || '—'}`
    );
  },
  tree: {
    /* b-1512：实验概览由实验子树首位子节点 overview_entry 打开；实验父节点只展开折叠。 */
    kind: 'overview_entry',
    async activate(node, host) {
      const token = host.navToken();
      host.selectExperiment(node.expId);
      await host.app.loadPlates();
      if (host.navToken() !== token) return;
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
