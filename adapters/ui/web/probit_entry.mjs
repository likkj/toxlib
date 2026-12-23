/* 急性 probit / LC50 的两块宽表录入（b-746）。
 *
 * 用户 2026-12-07 拍板：急性 probit 用「专用两块宽表」——受试数表 + 死亡数表，
 * 行 = 重复 / 受试（每行一个受试者或一个计数），列 = 剂量组。本模块只做**纯变换**：
 * 宽表 → 7 列长表、提交前校验、params 组装；不碰 document（node 直接 import）。
 *
 * 为什么走长表：GUI 的 ``/api/analysis/run`` 会把 rows 经 ``build_stats_input``
 * 规范成 7 列长表，三元组行只能走直接 run_analysis / CLI（b-745 实测）。所以
 * 两块宽表按「行 = 重复（replicate=1..n）」**逐重复**展开成「每个 (剂量, 重复)
 * 受试数 / 死亡数两行」的 7 列长表，再带 params 调 run_analysis（092252）。后端
 * ``triplets_from_long_rows`` 校验每个 (dose, replicate) 两侧 series 成对出现，
 * 再按剂量求和成三元组（旧记录 replicate 缺失或 `'1'` 归为 `'1'`，结果不变）。
 *
 * 剂量放哪一列：默认 ``dose_column='group'``（group 放剂量数值本身）。理由：
 * ``_probit_triplets`` 默认从 group 取 dose，且分析页 XY 表也把 X（剂量）放 group，
 * 与仓里既有口径一致；sample 留空。
 */
import { term } from './app.js';

const DEFAULT_NTESTED_SERIES = 'shell.acute.series_ntested';
const DEFAULT_NDEAD_SERIES = 'shell.acute.series_ndead';
const DEFAULT_DOSE_COLUMN = 'group';
const DEFAULT_LOG_BASE = 10;
const DEFAULT_LEVEL = 0.5;

/** 把 design.groups 里「剂量为正数」的组映射成宽表列（剂量 / 单位 / 标签）。 */
export function positiveDoseGroups(groups) {
  return (groups || [])
    .map((group) => ({
      dose: Number(group && group.dose),
      unit: (group && group.dose_unit) || '',
      label: (group && (group.label || group.id)) || '',
    }))
    .filter((group) => Number.isFinite(group.dose) && group.dose > 0);
}

/**
 * b-1403（092250）：LC50 两块宽表默认行数。设计里有 ``replicates.biological`` (>0)
 * 时取它；否则默认 **1 行**（每行一个重复，1 行时整列按合计填；加行按钮供分重复填）。
 */
export function defaultLc50RowCount(biological) {
  const bio = Number(biological);
  if (Number.isFinite(bio) && bio >= 1) return Math.floor(bio);
  return 1;
}

/**
 * 按设计组造默认宽表：列 = 正数剂量组；行数由调用方给（默认 1，见 defaultLc50RowCount）。
 * 单元格一律留空，UI 用「按列求和预览」显示合计（每个剂量组的总受试数 / 总死亡数）。
 */
export function defaultWideTable(groups, options = {}) {
  const columns = positiveDoseGroups(groups);
  const requested = Number(options.rowCount);
  const rowCount = Number.isFinite(requested) && requested > 0 ? Math.floor(requested) : 1;
  const rows = Array.from({ length: rowCount }, () => ({
    ntested: columns.map(() => ''),
    ndead: columns.map(() => ''),
  }));
  return { columns, rows };
}

/** 追加一行（与现有列等宽）。返回新对象，不改入参。 */
export function addWideRow(wide) {
  const model = wide || { columns: [], rows: [] };
  const width = (model.columns || []).length;
  return {
    columns: (model.columns || []).slice(),
    rows: [
      ...(model.rows || []),
      { ntested: Array.from({ length: width }, () => ''), ndead: Array.from({ length: width }, () => '') },
    ],
  };
}

/** 删掉最后一行；只剩一行时不再删。返回新对象，不改入参。 */
export function removeWideRow(wide) {
  const model = wide || { columns: [], rows: [] };
  const rows = (model.rows || []).slice();
  if (rows.length > 1) rows.pop();
  return { columns: (model.columns || []).slice(), rows };
}

function cellText(raw) {
  return raw === null || raw === undefined ? '' : String(raw).trim();
}

/** 空串 → null；非数字 → NaN；否则数字。死亡数 / 受试数都应是计数。 */
function countOf(raw) {
  const text = cellText(raw);
  if (text === '') return null;
  const value = Number(text);
  return Number.isFinite(value) ? value : NaN;
}

/** 每个剂量列按列求和：受试数合计 / 死亡数合计，并记录各列填了几格。 */
export function collectWideTable(wide) {
  const model = wide || { columns: [], rows: [] };
  const columns = model.columns || [];
  const rows = model.rows || [];
  return columns.map((column, colIndex) => {
    let ntested = 0;
    let ndead = 0;
    let testedFilled = 0;
    let deadFilled = 0;
    rows.forEach((row) => {
      const tested = countOf(row && row.ntested && row.ntested[colIndex]);
      const dead = countOf(row && row.ndead && row.ndead[colIndex]);
      if (typeof tested === 'number' && !Number.isNaN(tested)) {
        ntested += tested;
        testedFilled += 1;
      }
      if (typeof dead === 'number' && !Number.isNaN(dead)) {
        ndead += dead;
        deadFilled += 1;
      }
    });
    return {
      dose: column.dose,
      unit: column.unit || '',
      label: column.label || '',
      ntested,
      ndead,
      testedFilled,
      deadFilled,
    };
  });
}

function makeLongRow({ doseColumn, dose, groupLabel, series, value, unit, replicate }) {
  const row = {
    group: '',
    series,
    value,
    unit: unit || '',
    replicate: replicate === null || replicate === undefined ? '1' : String(replicate),
    sample: '',
    note: '',
  };
  if (doseColumn === 'sample') {
    row.sample = dose;
    row.group = groupLabel || String(dose);
  } else {
    row.group = dose;
  }
  return row;
}

/**
 * 两块宽表 → 7 列长表（092252 逐重复落盘）。宽表第 r 行（0 起）对应
 * ``replicate=String(r+1)``：该行在某个剂量列只要有一侧非空，就出两行（先受试数
 * 后死亡数），空白侧写 ``null``（**不按 0 补**）；两侧都空则该 (行, 剂量) 不出行。
 * 分析入口 ``triplets_from_long_rows`` 对 (dose, replicate) 两侧 series 成对校验，
 * 缺行或缺值都算缺侧并报错。输出顺序：剂量列优先、列内按行序升序、每行先受试数
 * 后死亡数；单行宽表时与旧输出一致（replicate='1'）。
 */
export function expandToLongRows(wide, options = {}) {
  const ntestedSeries = options.ntestedSeries || term(DEFAULT_NTESTED_SERIES);
  const ndeadSeries = options.ndeadSeries || term(DEFAULT_NDEAD_SERIES);
  const doseColumn = options.doseColumn || DEFAULT_DOSE_COLUMN;
  const model = wide || { columns: [], rows: [] };
  const columns = model.columns || [];
  const rows = model.rows || [];
  const out = [];
  columns.forEach((column, colIndex) => {
    const dose = column && column.dose;
    const unit = (column && column.unit) || '';
    const groupLabel = (column && column.label) || '';
    rows.forEach((row, rowIndex) => {
      const testedText = cellText(row && row.ntested && row.ntested[colIndex]);
      const deadText = cellText(row && row.ndead && row.ndead[colIndex]);
      if (testedText === '' && deadText === '') return;
      const replicate = String(rowIndex + 1);
      out.push(makeLongRow({
        doseColumn,
        dose,
        groupLabel,
        series: ntestedSeries,
        value: testedText === '' ? null : Number(testedText),
        unit,
        replicate,
      }));
      out.push(makeLongRow({
        doseColumn,
        dose,
        groupLabel,
        series: ndeadSeries,
        value: deadText === '' ? null : Number(deadText),
        unit,
        replicate,
      }));
    });
  });
  return out;
}

/** replicate 比较：数值优先（'1','2','10'），非数值回退 localeCompare。 */
function compareReplicateKeys(left, right) {
  const a = Number(left);
  const b = Number(right);
  if (Number.isFinite(a) && Number.isFinite(b)) return a - b;
  return String(left).localeCompare(String(right));
}

function replicateKeyOf(row) {
  const text = cellText(row && row.replicate);
  return text === '' ? '1' : text;
}

/**
 * 从已落盘的长表还原两块宽表（b-1109：编辑 kind=lc50 记录时回填；092252 逐重复）。
 * 按 replicate 分组还原多行（数值优先排序）；同 (replicate, dose, series) 的
 * 多行按数值累加，与分析的按剂量聚合口径一致。replicate 为空 / 旧记录恒 `'1'`
 * 归为 `'1'` → 仍还原为 1 行。前两个 series 名依次视作受试数 / 死亡数（与
 * expandToLongRows 的输出顺序一致）。没有可用行时返回空模型。
 */
export function wideTableFromRows(rows, options = {}) {
  const list = Array.isArray(rows) ? rows : [];
  const seriesOrder = [];
  const buckets = new Map();
  list.forEach((row) => {
    if (!row) return;
    const dose = Number(row.group);
    if (!Number.isFinite(dose) || dose <= 0) return;
    const series = row.series === null || row.series === undefined ? '' : String(row.series);
    if (!seriesOrder.includes(series)) seriesOrder.push(series);
    const key = replicateKeyOf(row);
    if (!buckets.has(key)) buckets.set(key, new Map());
    const byDose = buckets.get(key);
    if (!byDose.has(dose)) {
      byDose.set(dose, {
        dose,
        unit: row.unit || '',
        label: '',
        values: new Map(),
      });
    }
    const cell = byDose.get(dose);
    if (!cell.unit && row.unit) cell.unit = row.unit;
    if (row.value === null || row.value === undefined || cellText(row.value) === '') return;
    const numeric = Number(row.value);
    if (Number.isFinite(numeric)) {
      cell.values.set(series, (cell.values.get(series) || 0) + numeric);
    }
  });
  const ntestedSeries = options.ntestedSeries || seriesOrder[0] || '';
  const ndeadSeries = options.ndeadSeries || seriesOrder[1] || '';
  const byReplicate = [...buckets.entries()].sort((left, right) =>
    compareReplicateKeys(left[0], right[0]));
  const doseCells = new Map();
  byReplicate.forEach(([, byDose]) => {
    byDose.forEach((cell, dose) => {
      const existing = doseCells.get(dose);
      if (!existing) {
        doseCells.set(dose, { dose, unit: cell.unit, label: '' });
      } else if (!existing.unit && cell.unit) {
        existing.unit = cell.unit;
      }
    });
  });
  const columns = [...doseCells.values()].sort((left, right) => left.dose - right.dose);
  const wideRows = byReplicate.map(([, byDose]) => {
    const row = { ntested: [], ndead: [] };
    columns.forEach((column) => {
      const cell = byDose.get(column.dose);
      const tested = cell ? cell.values.get(ntestedSeries) : undefined;
      const dead = cell ? cell.values.get(ndeadSeries) : undefined;
      row.ntested.push(tested === undefined ? '' : String(tested));
      row.ndead.push(dead === undefined ? '' : String(dead));
    });
    return row;
  });
  return { model: { columns, rows: wideRows }, ntestedSeries, ndeadSeries };
}

function isCount(value) {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && Number.isInteger(value);
}

/**
 * 提交前校验（UI 在提交前拦）。返回 ``[{code, dose?, column?}]``，由 UI 转中文。
 * 覆盖：档位数 ≥3、剂量唯一且为正、series 名非空且不同、每档受试数为正、
 * 每格是非负整数、死亡数 ≤ 受试数。空列（两个表都不填）视为该组不做，跳过。
 */
export function validateProbitInput(wide, options = {}) {
  const ntestedSeries = (options.ntestedSeries || term(DEFAULT_NTESTED_SERIES)).trim();
  const ndeadSeries = (options.ndeadSeries || term(DEFAULT_NDEAD_SERIES)).trim();
  const issues = [];
  if (!ntestedSeries || !ndeadSeries) {
    issues.push({ code: 'probit_series_required' });
  } else if (ntestedSeries === ndeadSeries) {
    issues.push({ code: 'probit_series_same' });
  }

  const model = wide || { columns: [], rows: [] };
  const columns = model.columns || [];
  const rows = model.rows || [];

  // 剂量必须唯一且为正（后端要对数转换，log(0) 无定义）。
  const seenDoses = new Set();
  columns.forEach((column) => {
    const dose = Number(column && column.dose);
    if (!Number.isFinite(dose) || dose <= 0) {
      issues.push({ code: 'probit_dose_invalid', dose: column && column.dose });
    } else if (seenDoses.has(dose)) {
      issues.push({ code: 'probit_dose_duplicate', dose });
    } else {
      seenDoses.add(dose);
    }
  });

  // 每格必须是非负整数（受试数 / 死亡数都是计数）。
  rows.forEach((row, rowIndex) => {
    columns.forEach((column, colIndex) => {
      ['ntested', 'ndead'].forEach((kind) => {
        const raw = cellText(row && row[kind] && row[kind][colIndex]);
        if (raw === '') return;
        if (!isCount(countOf(raw))) {
          issues.push({
            code: 'probit_cell_not_count',
            dose: column && column.dose,
            row: rowIndex + 1,
          });
        }
      });
    });
  });

  const aggregates = collectWideTable(model);
  let active = 0;
  aggregates.forEach((cell) => {
    if (cell.testedFilled === 0 && cell.deadFilled === 0) return;
    active += 1;
    if (cell.testedFilled === 0) {
      // 有死亡数却没受试数 → 这档没法算比例。
      issues.push({ code: 'probit_tested_required', dose: cell.dose });
      return;
    }
    if (cell.ntested <= 0) {
      issues.push({ code: 'probit_tested_positive', dose: cell.dose });
    }
    if (cell.ndead > cell.ntested) {
      issues.push({ code: 'probit_dead_exceeds', dose: cell.dose });
    }
  });
  if (active < 3) {
    issues.push({ code: 'probit_need_three_doses', count: active });
  }
  return issues;
}

function normalizeLogBase(raw) {
  const text = String(raw === null || raw === undefined ? '' : raw).trim().toLowerCase();
  if (text === 'e' || text === 'ln' || text === 'natural') return 'e';
  if (text === '') return DEFAULT_LOG_BASE;
  const number = Number(text);
  if (Number.isFinite(number) && number > 1) return number;
  return DEFAULT_LOG_BASE;
}

/**
 * 从记录顶层的 lc50 对象取录入参数（b-1109 attempt-2）；缺字段 / 老记录回落
 * 默认 10 / 0.5，不抛错。返回面板状态里的 {logBase, level}。
 */
export function lc50ParamsOf(saved) {
  const src = saved && typeof saved === 'object' ? saved : {};
  const logBase = normalizeLogBase(
    src.log_base === undefined || src.log_base === null ? DEFAULT_LOG_BASE : src.log_base,
  );
  const rawLevel = src.level === undefined || src.level === null ? DEFAULT_LEVEL : Number(src.level);
  const level = Number.isFinite(rawLevel) && rawLevel > 0 && rawLevel < 1
    ? rawLevel
    : DEFAULT_LEVEL;
  return { logBase, level };
}

function normalizeLevel(raw) {
  const value = Number(raw);
  if (!Number.isFinite(value) || value <= 0 || value >= 1) return DEFAULT_LEVEL;
  return value;
}

/**
 * 组装 run_analysis 的 params：series 名、dose_column、log_base、level，另按需带
 * figure / alpha。series 名来自 UI 输入框（用户可改口径），不硬编码。
 */
export function buildProbitParams(options = {}) {
  const params = {
    ndead_series: (options.ndeadSeries || term(DEFAULT_NDEAD_SERIES)).trim(),
    ntested_series: (options.ntestedSeries || term(DEFAULT_NTESTED_SERIES)).trim(),
    dose_column: options.doseColumn || DEFAULT_DOSE_COLUMN,
    log_base: normalizeLogBase(options.logBase),
    level: normalizeLevel(options.level),
  };
  if (options.alpha !== undefined && options.alpha !== null) {
    const alpha = Number(options.alpha);
    if (Number.isFinite(alpha) && alpha > 0 && alpha < 1) params.alpha = alpha;
  }
  if (options.figure !== undefined) params.figure = Boolean(options.figure);
  return params;
}
