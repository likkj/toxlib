/* qPCR 分析视图（b-522）：树节点步骤由核心实验目的描述符下发（b-542）。 */
import { registerView, statusCode } from './view_registry.mjs';

registerView({
  id: 'qpcr',
  sectionId: 'view-qpcr',
  titleCode: 'shell.view.qpcr',
  glossary: [
    'qpcr.reference_gene', 'qpcr.housekeeping', 'qpcr.calibrator',
    'qpcr.dct', 'qpcr.ddct', 'qpcr.relative_expression',
    'qpcr.undetected', 'qpcr.zero_amp', 'qpcr.ct_pseudo',
    'qpcr.amplification_efficiency', 'qpcr.ntc', 'qpcr.nrt',
    'qpcr.melt_curve', 'qpcr.amplification_curve',
  ],
  tool: {
    order: 5,
    labelCode: 'shell.tool.qpcr',
    needsProject: true,
    needsExperiment: true,
  },
  actions: [{ action: 'qpcr' }],
  // qPCR 走独立配液段，试剂计划页不读 count 三框（b-473）。
  reagentCountFields: false,
  onShow(tab, host) {
    host.qpcrView.open();
  },
  statusText: statusCode('shell.view.qpcr'),
  tree: {
    kind: 'qpcr',
    /* b-639：qPCR 分析入口收进「实验记录」节点下，kind 用独立别名；
       分析视图本身不变，菜单 / 欢迎页仍按 id 打开。 */
    kinds: ['qpcr_analysis'],
    activate(node, host) {
      host.selectExperiment(node.expId);
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
