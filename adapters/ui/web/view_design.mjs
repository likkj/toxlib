/* 实验设计视图（b-522）：designEditor 标记供设计快捷键 / 保存分支识别。 */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'design',
  sectionId: 'view-design',
  titleCode: 'shell.view.design',
  glossary: [
    'shell.design.groups', 'shell.design.group_label', 'shell.design.group_animals',
    'shell.design.group_role', 'shell.design.group_dose',
    'shell.design.group_dose_unit', 'shell.design.phase',
    'shell.design.observation_hours', 'shell.design.vehicle',
    'shell.design.route', 'shell.design.duration', 'shell.design.observation',
    'shell.design.protocol', 'shell.design.n_per_group', 'design.autosave',
    'design.undo_snapshot',
    /* b-812：慢性设计术语 */
    'chronic.period', 'chronic.duration_days', 'chronic.dosing_frequency',
    'chronic.observation_timepoints', 'chronic.endpoints',
  ],
  habits: [
    'habit.design.undo',
    'habit.design.redo',
  ],
  restorable: true,
  designEditor: true,
  onShow(tab, host) {
    host.renderDesign();
  },
  statusText(ctx) {
    if (!ctx.shell.designDetail) return '';
    const viewData = ctx.designRows(ctx.shell.designDetail.design);
    return (
      `${ctx.term('shell.design.groups', '设计组')} ${viewData.groups.length} · ` +
      `${ctx.term('shell.overview.biological', '生物学重复数')} ${viewData.biological == null ? '—' : viewData.biological} · ` +
      `${ctx.term('shell.overview.technical', '技术重复数')} ${viewData.technical == null ? '—' : viewData.technical}`
    );
  },
  tree: {
    kind: 'design',
    /* b-773：设计子树「急性设计」（host=design）与通用设计视图是同一页——别名到本视图，
       activate 时让设计页滚到急性区块，而不是再开一个页面。
       b-812：慢性设计子树同理，滚到慢性区块。 */
    kinds: ['acute_design', 'chronic_design'],
    activate(node, host) {
      host.selectExperiment(node.expId);
      host.shell.designDetail = null;
      host.shell.designFocus =
        node.kind === 'acute_design'
          ? 'acute'
          : node.kind === 'chronic_design'
            ? 'chronic'
            : null;
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
