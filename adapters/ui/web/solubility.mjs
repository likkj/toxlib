/* 溶解度显示纯函数（b-696）：无 DOM、无副作用，供 app.js 绑定与 node --test 断言。
 * 新形状是 {value, unit}，单位取 PubChem 原文；历史实体是纯 number（旧口径只存
 * 数值、单位不可信），这里只加标注、**不做乘除换算**（docs/architecture/14 §5.1）。 */

/** 历史数据（纯数值）追加的说明。 */
export const LEGACY_UNIT_TEXT = ''; // 文案由调用方从术语表取
/** 新形状但原文没给单位时的说明。 */
export const NO_UNIT_TEXT = ''; // 文案由调用方从术语表取

export function formatSolubility(
  value,
  legacyText = '',
  noUnitText = '',
) {
  if (value === null || value === undefined || value === '') return null;
  if (typeof value === 'number') return `${value}（${legacyText}）`;
  if (typeof value === 'object' && typeof value.value === 'number') {
    return value.unit ? `${value.value} ${value.unit}` : `${value.value}（${noUnitText}）`;
  }
  return null;
}
