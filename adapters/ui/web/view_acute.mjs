/* 急性设计视图（b-522）
 * b-773（6-2）：设计字段与 LC50 录入按用户拍板拆到树上的「设计」子树与「实验记录」子树；
 * 本视图保留**判据检查 + 浓度列表**（`/api/acute/check` 那套），不再占菜单 / 工具卡入口，
 * 由设计页急性区块的「判据检查」按钮打开（单一入口，避免两个入口干同一件事）。 */
import { registerView, statusCode } from './view_registry.mjs';

registerView({
  id: 'acute',
  sectionId: 'view-acute',
  titleCode: 'shell.view.acute',
  glossary: [
    'acute.phase', 'acute.observation_hours', 'acute.observation',
    'acute.exposure_mode', 'acute.renewal_frequency', 'acute.vehicle',
    'acute.vehicle_concentration', 'acute.group_dose', 'acute.group_n',
    'acute.animals_per_unit', 'acute.total_animals', 'acute.applicability',
    'acute.not_applicable', 'acute.control_type', 'acute.deferred',
    'acute.override', 'acute.reference_value', 'acute.rule_id',
    'acute.separation_factor',
  ],
  onShow(tab, host) {
    host.acuteView.open(host);
  },
  statusText: statusCode('shell.view.acute'),
}, { builtin: true });
