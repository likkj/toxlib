/* 设置 → 关于「开源参考与致谢」数据（b-1157，1.4.0）。
 *
 * 与 docs/references/open_source_refs.md 映射表及 labels.json / messages.json
 * 的参考标注保持一致：项目名 + URL + 许可 + 参考日期 2026-12-18。
 * 仅列代码与界面实际标注过的参考项目；全部按独立实现或公式 / 语义 /
 * 运行时依赖参考使用，不复制任何第三方源码或文案。GPL / AGPL 项目在
 * 对应 usage 文案内标明边界。默认折叠展示，展开后每项给可点击项目地址。
 */
export const OPEN_SOURCE_REFS = Object.freeze([
  Object.freeze({
    name: 'scipy',
    url: 'https://github.com/scipy/scipy',
    license: 'BSD-3-Clause',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.scipy',
  }),
  Object.freeze({
    name: 'statsmodels',
    url: 'https://github.com/statsmodels/statsmodels',
    license: 'BSD-3-Clause',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.statsmodels',
  }),
  Object.freeze({
    name: 'scikit-posthocs',
    url: 'https://github.com/maximtrp/scikit-posthocs',
    license: 'MIT',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.scikit_posthocs',
  }),
  Object.freeze({
    name: 'matplotlib',
    url: 'https://github.com/matplotlib/matplotlib',
    license: 'PSF-based',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.matplotlib',
  }),
  Object.freeze({
    name: 'effectsize',
    url: 'https://github.com/easystats/effectsize',
    license: 'MIT',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.effectsize',
  }),
  Object.freeze({
    name: 'pingouin',
    url: 'https://github.com/raphaelvallat/pingouin',
    license: 'GPL-3.0',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.pingouin',
  }),
  Object.freeze({
    name: 'rstatix',
    url: 'https://github.com/kassambara/rstatix',
    license: 'GPL-2',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.rstatix',
  }),
  Object.freeze({
    name: 'lme4',
    url: 'https://github.com/lme4/lme4',
    license: 'GPL-2|3',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.lme4',
  }),
  Object.freeze({
    name: 'lmerTest',
    url: 'https://github.com/runehaubo/lmerTestR',
    license: 'GPL-2',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.lmertest',
  }),
  Object.freeze({
    name: 'pbkrtest',
    url: 'https://github.com/cran/pbkrtest',
    license: 'GPL-2',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.pbkrtest',
  }),
  Object.freeze({
    name: 'emmeans',
    url: 'https://github.com/rvlenth/emmeans',
    license: 'GPL-2|3',
    date: '2026-12-18',
    usageCode: 'about.open_source_refs.item.emmeans',
  }),
]);
