/* Experiment records view descriptor (b-559). */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'records',
  sectionId: 'view-records',
  titleCode: 'shell.view.records',
  glossary: [
    'records.experiment',
    'records.kind',
    'records.kind.general',
    'records.kind.qpcr',
    'records.date',
    'records.operator',
    'records.purpose',
    'records.summary',
    'records.rows',
    'records.refs',
  ],
  habits: [
    'habit.records.cell',
    'habit.records.navigate',
    'habit.records.selection',
    'habit.records.paste',
    'habit.records.row_detail',
    'habit.records.photo',
    'habit.records.open',
  ],
  tool: {
    order: 8,
    labelCode: 'shell.tool.records',
    needsProject: true,
  },
  onShow(tab, host) {
    /* b-639：子项的录入面板只在被点开时打开一次；之后切标签回来不重开，
       避免把正在填的表单冲掉。 */
    const recordKind = tab && tab.recordKind;
    if (tab) tab.recordKind = null;
    host.renderRecordList(recordKind);
  },
  statusText(ctx) {
    const count = (ctx.shell && ctx.shell.recordsCount) || 0;
    return `${ctx.term('shell.view.records', 'records')} ${count}`;
  },
  tree: {
    kind: 'records_entry',
    /* b-639：实验记录节点的两个录入子项与主入口共用本视图；activate 把节点的
       recordKind（rna / qpcr）带进标签页，记录视图据此直接打开对应录入面板。
       b-1109：LC50 录入迁入记录表单（kind=lc50 面板），lc50_entry 别名移除。 */
    kinds: ['rna_entry', 'qpcr_entry'],
    activate(node, host) {
      /* 入口挂在实验节点下（b-583）：先切到该实验再打开本视图，
         列表据此按实验过滤（照 RNA 视图的 activate 形态）。 */
      host.selectExperiment(node.expId);
      host.activateSelf({ forceNew: host.forceNew, recordKind: node.recordKind });
    },
  },
}, { builtin: true });
