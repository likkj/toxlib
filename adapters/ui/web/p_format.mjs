/* P 值格式化纯函数（b-1128）。
 *
 * 三种样式（默认 GP）：
 *   - GP：小数点后 4 位、带前导零；P<0.0001 显示 "< .0001"；
 *     星号 <0.0001=****、<0.001=***、<0.01=**、<0.05=*、其余 ns。
 *   - APA：小数点后 3 位、无前导零；P<0.001 显示 "< .001"；
 *     星号最高 ***（不出现 ****）。
 *   - NEJM：小数点后 3 位、带前导零；P<0.001 显示 "< .001"；
 *     星号最高 ***（不出现 ****）。
 *
 * 星号一律按传入的原始数值判定（不是按显示文本）。本模块不依赖 DOM / 术语表，
 * 供摘要、解读与测试共用。未核细节（如 GP 的 "< .0001" 空格写法）以任务书口径为准。
 *
 * digits 入参（b-1132）：P 值小数位由 style 唯一决定（GP 4 位 / APA 3 位 / NEJM 3 位），
 * formatP 与 pStars 均**明确忽略** digits（保留形参仅为兼容旧调用签名）。
 * 「有效数字」p_digits 只作用于非 P 数值（analysis.js 的 fmt(value, digits)），不进 P 值显示。
 */

export const P_STYLES = ['gp', 'apa', 'nejm'];
export const DEFAULT_P_STYLE = 'gp';
export const DEFAULT_P_DIGITS = 4;

export function normalizePStyle(style) {
  const value = String(style || '').trim().toLowerCase();
  return P_STYLES.includes(value) ? value : DEFAULT_P_STYLE;
}

export function normalizePDigits(digits) {
  if (digits === undefined || digits === null || digits === '') return DEFAULT_P_DIGITS;
  const number = Number(digits);
  if (!Number.isFinite(number) || number < 1 || number > 15) return DEFAULT_P_DIGITS;
  return Math.trunc(number);
}

/** 该样式是否允许 **** 档（GP 允许；APA / NEJM 没有 ****）。 */
export function hasStarStyle(style) {
  return normalizePStyle(style) === 'gp';
}

function validP(value) {
  if (value === null || value === undefined || value === '') return null;
  const number = Number(value);
  if (!Number.isFinite(number) || number < 0 || number > 1) return null;
  return number;
}

/** 按样式格式化 P 值；非法 / 缺失返回 "—"。小数位与阈值写法只由 style 决定，digits 被忽略。 */
export function formatP(value, style = DEFAULT_P_STYLE, digits) {
  const number = validP(value);
  if (number === null) return '—';
  const resolved = normalizePStyle(style);
  if (resolved === 'apa') {
    if (number < 0.001) return '< .001';
    const text = number.toFixed(3);
    return text.startsWith('0.') ? text.slice(1) : text;
  }
  if (resolved === 'nejm') {
    if (number < 0.001) return '< .001';
    return number.toFixed(3);
  }
  if (number < 0.0001) return '< .0001';
  return number.toFixed(4);
}

/** 别名：显式表明输入是 P 值（digits 同样被忽略，同 formatP）。 */
export function formatPValue(value, style = DEFAULT_P_STYLE, digits) {
  return formatP(value, style, digits);
}

/** 按原始数值判星号；非法 / 缺失返回空串。digits 被忽略（星号阈值不含位数参数）。 */
export function pStars(value, style = DEFAULT_P_STYLE, digits) {
  const number = validP(value);
  if (number === null) return '';
  const resolved = normalizePStyle(style);
  const canFour = hasStarStyle(resolved);
  if (number < 0.0001 && canFour) return '****';
  if (number < 0.001) return '***';
  if (number < 0.01) return '**';
  if (number < 0.05) return '*';
  return 'ns';
}

/** 从 manifest.params 之类对象取出格式选项（缺省 gp / 4）。 */
export function pFormatOptions(params) {
  const source = params || {};
  return {
    pStyle: normalizePStyle(source.p_style),
    pDigits: normalizePDigits(source.p_digits),
  };
}
