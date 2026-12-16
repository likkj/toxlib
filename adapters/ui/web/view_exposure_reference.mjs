/* 环境暴露引用视图（b-1051）：选基准与实验 + 引用到实验 / 项目。 */
import { registerView, statusCode } from './view_registry.mjs';

registerView({
  id: 'exposure-reference',
  sectionId: 'view-exposure-reference',
  titleCode: 'shell.view.exposure_reference',
  glossary: [
    'exposure.baseline', 'exposure.doi_check', 'exposure.add.medium', 'exposure.basis',
  ],
  onShow(tab, host) {
    host.exposureView.openReference();
  },
  statusText: statusCode('shell.view.exposure_reference'),
  tree: {
    kind: 'exposure_ref_entry',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
