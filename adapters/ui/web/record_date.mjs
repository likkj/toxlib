/* 实验日期文本解析与展示（b-1535 attempt-3）。
 *
 * 记录页「实验日期」是普通文本输入框：
 *   - 单日：任意非减号分隔，如 2026/1/1、2026.1.1、2026年1月1日；
 *   - 区间：`2026.1.1-2026.2.2`（减号只作起止连接符，前后任一段不合法即报错）；
 *   - 落盘 date=开始日（YYYY-MM-DD），date_end=结束日（可选）；单日 date_end 为空；
 *   - 展示：已存 ISO 日期 → `2026.1.1` / `2026.1.1-2026.2.2`（非减号分隔，重新解析安全）。
 */

const SINGLE_RE = /^(\d{4})[^-\d]+(\d{1,2})[^-\d]+(\d{1,2})[^-\d]*$/;
const ISO_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

function daysInMonth(year, month) {
  if (month === 2) {
    const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
    return leap ? 29 : 28;
  }
  return [31, 0, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
}

function pad2(value) {
  return String(value).padStart(2, '0');
}

function parseSingleDate(text) {
  const raw = String(text == null ? '' : text).trim();
  if (!raw) return { error: '日期不能为空' };
  const match = SINGLE_RE.exec(raw);
  if (!match) {
    return { error: '日期需用任意非减号分隔的年月日，如 2026.1.1 或 2026/1/1' };
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12) return { error: `月份不合法：${raw}` };
  if (day < 1 || day > daysInMonth(year, month)) return { error: `日期不存在：${raw}` };
  return { iso: `${match[1]}-${pad2(month)}-${pad2(day)}` };
}

/**
 * 解析实验日期文本。
 * @returns {{date: string, dateEnd: string, error: string}}
 *   date/dateEnd 为 ISO（YYYY-MM-DD，空串表示未填）；error 非空表示格式不合法。
 */
export function parseRecordDateInput(value) {
  const text = String(value == null ? '' : value).trim();
  if (!text) return { date: '', dateEnd: '', error: '' };
  const parts = text.split('-');
  if (parts.length > 1) {
    if (parts.length !== 2) {
      return {
        date: '',
        dateEnd: '',
        error: '日期区间只能用一个减号连接开始日与结束日（如 2026.1.1-2026.2.2）',
      };
    }
    const left = parseSingleDate(parts[0]);
    const right = parseSingleDate(parts[1]);
    if (left.error || right.error) {
      return {
        date: '',
        dateEnd: '',
        error: '减号前后都必须是合法日期（如 2026.1.1-2026.2.2）',
      };
    }
    if (right.iso < left.iso) {
      return { date: '', dateEnd: '', error: '结束日期不能早于开始日期' };
    }
    return { date: left.iso, dateEnd: right.iso, error: '' };
  }
  const single = parseSingleDate(text);
  if (single.error) return { date: '', dateEnd: '', error: single.error };
  return { date: single.iso, dateEnd: '', error: '' };
}

/** ISO 日期 → 展示用非减号分隔文本（2026-01-01 → 2026.1.1）；非法输入原样返回。 */
export function formatDateDisplay(iso) {
  const text = String(iso == null ? '' : iso).trim();
  if (!text) return '';
  const match = ISO_RE.exec(text);
  if (!match) return text;
  return `${match[1]}.${Number(match[2])}.${Number(match[3])}`;
}

/** ISO 起止 → 输入框展示文本（单日或 起-止）。 */
export function formatDateRangeDisplay(date, dateEnd) {
  const start = formatDateDisplay(date);
  const end = formatDateDisplay(dateEnd);
  if (!start) return '';
  return end ? `${start}-${end}` : start;
}

/** 列表 / 展示用 ISO 区间文本（2026-01-01 ~ 2026-02-02）。 */
export function formatDateRangeList(date, dateEnd) {
  const start = String(date == null ? '' : date).trim();
  const end = String(dateEnd == null ? '' : dateEnd).trim();
  if (!start) return '';
  return end && end !== start ? `${start} ~ ${end}` : start;
}

/** 兼容：ISO 字符串是否合法（用于外部草稿写回）。 */
export function isIsoDate(value) {
  return ISO_RE.test(String(value == null ? '' : value).trim());
}

export const __test__ = { parseSingleDate };
