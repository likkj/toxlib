/* 欢迎视图（b-522） */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'welcome',
  sectionId: 'view-welcome',
  titleCode: 'shell.welcome',
  actions: [{ action: 'welcome' }],
  persistEditor: false,
  onShow(tab, host) {
    host.renderRecent();
  },
}, { builtin: true });
