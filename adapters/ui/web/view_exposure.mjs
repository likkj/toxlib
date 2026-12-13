/* 环境暴露基准视图（b-522）：树「试剂」分组下的常驻入口。 */
import { registerView, statusCode } from './view_registry.mjs';

registerView({
  id: 'exposure',
  sectionId: 'view-exposure',
  titleCode: 'shell.view.exposure',
  glossary: [
    'exposure.baseline', 'exposure.add.medium', 'exposure.basis',
    'exposure.foc', 'exposure.koc', 'exposure.kd', 'exposure.logkow',
    'exposure.method', 'exposure.c_free', 'exposure.c_total', 'exposure.doc',
    'exposure.multipliers', 'exposure.doi_check', 'exposure.pending_verification',
  ],
  tool: {
    order: 2,
    labelCode: 'shell.tool.exposure',
    needsProject: true,
  },
  actions: [{ action: 'exposure' }],
  onShow(tab, host) {
    host.exposureView.open();
  },
  statusText: statusCode('shell.view.exposure'),
  tree: {
    kind: 'exposure_entry',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
});
