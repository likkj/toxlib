/* 环境暴露换算视图（b-1051）：选基准 + 填参数 + 换算结果。 */
import { registerView, statusCode } from './view_registry.mjs';

registerView({
  id: 'exposure-convert',
  sectionId: 'view-exposure-convert',
  titleCode: 'shell.view.exposure_convert',
  glossary: [
    'exposure.baseline', 'exposure.foc', 'exposure.koc', 'exposure.kd',
    'exposure.logkow', 'exposure.method', 'exposure.c_free', 'exposure.c_total',
    'exposure.doc', 'exposure.multipliers',
  ],
  onShow(tab, host) {
    host.exposureView.openConvert();
  },
  statusText: statusCode('shell.view.exposure_convert'),
  tree: {
    kind: 'exposure_convert_entry',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
