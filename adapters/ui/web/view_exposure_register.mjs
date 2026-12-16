/* 环境暴露登记视图（b-1051）：只登记基准 + 共享库提示 + 结果。 */
import { registerView, statusCode } from './view_registry.mjs';

registerView({
  id: 'exposure-register',
  sectionId: 'view-exposure-register',
  titleCode: 'shell.view.exposure_register',
  glossary: [
    'exposure.add.compound', 'exposure.add.medium', 'exposure.basis',
    'exposure.conc', 'exposure.doi_check',
  ],
  onShow(tab, host) {
    host.exposureView.openRegister();
  },
  statusText: statusCode('shell.view.exposure_register'),
  tree: {
    kind: 'exposure_register_entry',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
