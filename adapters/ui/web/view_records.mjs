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
    /* b-1535：每条记录独立标签页——标签 key 决定渲染什么：
       key=null → 记录概览列表（实验记录节点）；
       key=record:<record_id> → 该记录页（预填可编辑，保存走 revise）；
       key=record:new:<seq> → 新建记录页（与旧记录同一渲染器）。 */
    const key = (tab && tab.key) || '';
    if (key.startsWith('record:')) {
      if (typeof host.renderRecordPage === 'function') return host.renderRecordPage(tab);
      return undefined;
    }
    /* b-639：子项的录入面板只在被点开时打开一次；之后切标签回来不重开，
       避免把正在填的表单冲掉。 */
    const recordKind = tab && tab.recordKind;
    if (tab) tab.recordKind = null;
    return host.renderRecordList(recordKind);
  },
  statusText(ctx) {
    const count = (ctx.shell && ctx.shell.recordsCount) || 0;
    return `${ctx.term('shell.view.records', 'records')} ${count}`;
  },
  tree: {
    kind: 'records_entry',
    /* b-1535：树里「实验记录」节点打开概览；其记录子节点（kind=record_entry）
       打开该记录的独立标签页。RNA 测量录入 / qPCR结果录入 子入口已删除。
       b-1545：实验记录节点本身只展开 / 折叠，概览由首位子节点 records_overview 打开。 */
    kinds: ['records_overview', 'record_entry'],
    activate(node, host) {
      /* 入口挂在实验节点下（b-583）：先切到该实验再打开本视图，
         列表据此按实验过滤（照 RNA 视图的 activate 形态）。 */
      host.selectExperiment(node.expId);
      if (node.recordId) {
        /* b-1535 attempt-3：具体记录节点也走默认 chooseTab 行为——已打开就切过去，
           未打开就覆盖 / 替换当前活动标签；只有 Ctrl / 中键（host.forceNew）才新开标签。 */
        host.activateSelf({
          forceNew: Boolean(host.forceNew),
          key: `record:${node.recordId}`,
          title: node.label || undefined,
        });
        return;
      }
      /* b-1545：点「实验记录概览」子节点走默认 chooseTab 行为——已有概览标签（无 key）
         就切过去，没有就替换当前活动标签，不强制新开；只有 Ctrl / 中键才新开。 */
      host.activateSelf({
        forceNew: host.forceNew,
      });
    },
  },
}, { builtin: true });
