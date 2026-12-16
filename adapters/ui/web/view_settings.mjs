/* 设置视图（b-522）：三个菜单动作共用一个视图，靠 tab 指定页签。 */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'settings',
  sectionId: 'view-settings',
  titleCode: 'shell.tab.settings',
  habits: [
    'habit.settings.record',
    'habit.settings.search',
  ],
  actions: [
    { action: 'settings', ignoreForceNew: true },
    { action: 'about', tab: 'about', ignoreForceNew: true },
    { action: 'shortcuts', tab: 'shortcuts', ignoreForceNew: true },
  ],
  onShow(tab, host) {
    host.settingsPanel.open();
  },
}, { builtin: true });
