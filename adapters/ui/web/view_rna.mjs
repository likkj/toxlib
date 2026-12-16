/* RNA 结果录入视图（b-542）：从 qPCR 视图里拆出的独立视图与独立树节点。
 * 存储与 API 完全复用（Experiment.rna_measurements / assets/rna/ / /api/qpcr/rna）。 */
import { registerView, statusCode } from './view_registry.mjs';

registerView({
  id: 'rna',
  sectionId: 'view-rna',
  titleCode: 'shell.view.rna',
  glossary: [
    'qpcr.concentration', 'qpcr.a260_280',
    'qpcr.a260_230', 'qpcr.measured_date', 'qpcr.rna_source', 'qpcr.photo',
  ],
  onShow(tab, host) {
    host.rnaView.open(host);
  },
  statusText: statusCode('shell.view.rna'),
  tree: {
    kind: 'rna',
    activate(node, host) {
      /* 独立视图自己选实验：先把当前实验切到被点的那个，再打开本视图。 */
      host.selectExperiment(node.expId);
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
