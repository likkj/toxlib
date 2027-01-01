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

/* b-1604 F04：宽表录入模式。death = 直接填死亡数（旧行为）；survival = 填存活数，
 * 换算 ndead = ntested − nsurvival。probit 输入端永远只吃死亡数，存活数只是录入口径。 */
export const LC50_ENTRY_MODES = Object.freeze(['death', 'survival']);

export function normalizeEntryMode(mode) {
  return String(mode === null || mode === undefined ? '' : mode).trim().toLowerCase() === 'survival'
    ? 'survival'
    : 'death';
}

function outcomeKeyOf(mode) {
  return normalizeEntryMode(mode) === 'survival' ? 'nsurvival' : 'ndead';
}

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
  const outcome = outcomeKeyOf(options.entryMode);
  const requested = Number(options.rowCount);
  const rowCount = Number.isFinite(requested) && requested > 0 ? Math.floor(requested) : 1;
  const rows = Array.from({ length: rowCount }, () => ({
    ntested: columns.map(() => ''),
    [outcome]: columns.map(() => ''),
  }));
  return { columns, rows };
}

/** 追加一行（与现有列等宽、沿用现有行的结果列名）。返回新对象，不改入参。 */
export function addWideRow(wide) {
  const model = wide || { columns: [], rows: [] };
  const width = (model.columns || []).length;
  const rows = model.rows || [];
  const template = rows[0] && typeof rows[0] === 'object' ? rows[0] : null;
  const keys = template ? Object.keys(template) : ['ntested', outcomeKeyOf(model.entryMode)];
  const blank = {};
  keys.forEach((key) => {
    blank[key] = Array.from({ length: width }, () => '');
  });
  return {
    columns: (model.columns || []).slice(),
    rows: [...rows, blank],
  };
}

/** 删掉最后一行；只剩一行时不再删。返回新对象，不改入参。 */
export function removeWideRow(wide) {
  const model = wide || { columns: [], rows: [] };
  const rows = (model.rows || []).slice();
  if (rows.length > 1) rows.pop();
  return { columns: (model.columns || []).slice(), rows };
}

/**
 * b-1604 F04：切换录入模式（death ↔ survival），已有计数按 ntested − 另一侧互换。
 * 两侧数值缺一或结果非法时该格置空（不猜）；返回新 model，不改入参。
 */
export function switchEntryMode(wide, mode) {
  const model = wide || { columns: [], rows: [] };
  const columns = (model.columns || []).slice();
  const target = normalizeEntryMode(mode);
  const rows = (model.rows || []).map((row) => {
    const hasSurvival = Boolean(row && Array.isArray(row.nsurvival));
    const hasDead = Boolean(row && Array.isArray(row.ndead));
    const declared = model.entryMode ? normalizeEntryMode(model.entryMode) : '';
    const sourceMode = declared || (hasSurvival && !hasDead ? 'survival' : 'death');
    const sourceKey = outcomeKeyOf(sourceMode);
    const ntested = columns.map((_, colIndex) => cellText(row && row.ntested && row.ntested[colIndex]));
    const outcome = columns.map((_, colIndex) => {
      const text = cellText(row && row[sourceKey] && row[sourceKey][colIndex]);
      if (text === '') return '';
      if (sourceMode === target) return text;
      const tested = countOf(ntested[colIndex]);
      const value = countOf(text);
      if (typeof tested !== 'number' || Number.isNaN(tested)) return '';
      if (typeof value !== 'number' || Number.isNaN(value)) return '';
      const converted = tested - value;
      return converted >= 0 ? String(converted) : '';
    });
    if (target === 'survival') return { ntested, nsurvival: outcome };
    return { ntested, ndead: outcome };
  });
  return { columns, rows };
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

/** 每个剂量列按列求和：受试数合计 / 死亡数合计，并记录各列填了几格。
 *  b-1604 F04：``options.entryMode='survival'`` 时填的是存活数，ndead 按
 *  ntested − nsurvival 换算（只对两侧都填的格累加）；顺带给出 nsurvival / survivalFilled。 */
export function collectWideTable(wide, options = {}) {
  const model = wide || { columns: [], rows: [] };
  const columns = model.columns || [];
  const rows = model.rows || [];
  const mode = normalizeEntryMode(options.entryMode || model.entryMode);
  return columns.map((column, colIndex) => {
    let ntested = 0;
    let ndead = 0;
    let nsurvival = 0;
    let testedFilled = 0;
    let deadFilled = 0;
    let survivalFilled = 0;
    rows.forEach((row) => {
      const tested = countOf(row && row.ntested && row.ntested[colIndex]);
      const testedOk = typeof tested === 'number' && !Number.isNaN(tested);
      if (testedOk) {
        ntested += tested;
        testedFilled += 1;
      }
      if (mode === 'survival') {
        const survival = countOf(row && row.nsurvival && row.nsurvival[colIndex]);
        if (typeof survival === 'number' && !Number.isNaN(survival)) {
          nsurvival += survival;
          survivalFilled += 1;
          if (testedOk) {
            ndead += tested - survival;
            deadFilled += 1;
          }
        }
      } else {
        const dead = countOf(row && row.ndead && row.ndead[colIndex]);
        if (typeof dead === 'number' && !Number.isNaN(dead)) {
          ndead += dead;
          deadFilled += 1;
        }
      }
    });
    return {
      dose: column.dose,
      unit: column.unit || '',
      label: column.label || '',
      ntested,
      ndead,
      nsurvival,
      testedFilled,
      deadFilled,
      survivalFilled,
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
  const mode = normalizeEntryMode(options.entryMode || model.entryMode);
  const columns = model.columns || [];
  const rows = model.rows || [];
  const out = [];
  columns.forEach((column, colIndex) => {
    const dose = column && column.dose;
    const unit = (column && column.unit) || '';
    const groupLabel = (column && column.label) || '';
    rows.forEach((row, rowIndex) => {
      const testedText = cellText(row && row.ntested && row.ntested[colIndex]);
      let deadText = '';
      if (mode === 'survival') {
        const survivalText = cellText(row && row.nsurvival && row.nsurvival[colIndex]);
        if (testedText !== '' && survivalText !== '') {
          const tested = countOf(testedText);
          const survival = countOf(survivalText);
          if (
            typeof tested === 'number' && !Number.isNaN(tested)
            && typeof survival === 'number' && !Number.isNaN(survival)
          ) {
            deadText = String(tested - survival);
          }
        }
        if (testedText === '' && survivalText === '') return;
      } else {
        deadText = cellText(row && row.ndead && row.ndead[colIndex]);
        if (testedText === '' && deadText === '') return;
      }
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
  const mode = normalizeEntryMode(options.entryMode || (wide && wide.entryMode));
  const outcomeKey = outcomeKeyOf(mode);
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

  // 每格必须是非负整数（受试数 / 死亡数 / 存活数都是计数）。
  rows.forEach((row, rowIndex) => {
    columns.forEach((column, colIndex) => {
      ['ntested', outcomeKey].forEach((kind) => {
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
      if (mode === 'survival') {
        const tested = countOf(row && row.ntested && row.ntested[colIndex]);
        const survival = countOf(row && row.nsurvival && row.nsurvival[colIndex]);
        if (isCount(tested) && isCount(survival) && survival > tested) {
          issues.push({
            code: 'probit_survival_exceeds',
            dose: column && column.dose,
            row: rowIndex + 1,
          });
        }
      }
    });
  });

  const aggregates = collectWideTable(model, { entryMode: mode });
  let active = 0;
  aggregates.forEach((cell) => {
    if (cell.testedFilled === 0 && cell.deadFilled === 0 && cell.survivalFilled === 0) return;
    active += 1;
    if (cell.testedFilled === 0) {
      // 有死亡数（或存活数）却没受试数 → 这档没法算比例。
      issues.push({ code: 'probit_tested_required', dose: cell.dose });
      return;
    }
    if (cell.ntested <= 0) {
      issues.push({ code: 'probit_tested_positive', dose: cell.dose });
    }
    if (mode === 'death' && cell.ndead > cell.ntested) {
      issues.push({ code: 'probit_dead_exceeds', dose: cell.dose });
    }
  });
  if (active < 3) {
    issues.push({ code: 'probit_need_three_doses', count: active });
  }
  return issues;
}

/* ── b-1604 F04：BC / VC 等剂量 0 对照（存记录顶层 lc50.controls，不进 probit）── */

export const LC50_CONTROL_FIELDS = Object.freeze(['label', 'dose', 'unit', 'ntested', 'nsurvival', 'note']);

export function emptyControl() {
  return { label: '', dose: '0', unit: '', ntested: '', nsurvival: '', note: '' };
}

function normalizeControlRow(item) {
  const src = item && typeof item === 'object' ? item : {};
  return {
    label: cellText(src.label),
    dose: cellText(src.dose) === '' ? '0' : cellText(src.dose),
    unit: cellText(src.unit),
    ntested: cellText(src.ntested),
    nsurvival: cellText(src.nsurvival),
    note: cellText(src.note),
  };
}

/** b-1609 C2：对照行是否全空（仅 dose 默认 0 不算填写）。全空行保存 / draft.apply 前丢弃，
 *  与后端 normalize_lc50「label 非空」口径一致（后端只收有内容的行）。 */
export function isBlankControl(item) {
  const row = normalizeControlRow(item);
  return row.label === '' && row.unit === '' && row.ntested === ''
    && row.nsurvival === '' && row.note === '' && (row.dose === '' || row.dose === '0');
}

export function normalizeControls(list) {
  return (Array.isArray(list) ? list : [])
    .map(normalizeControlRow)
    .filter((row) => !isBlankControl(row));
}

export function addControl(controls) {
  return [...normalizeControls(controls), emptyControl()];
}

export function removeControl(controls, index) {
  const next = normalizeControls(controls);
  if (index >= 0 && index < next.length) next.splice(index, 1);
  return next;
}

/** 对照行校验：标签必填、剂量必须为 0、受试数/存活数为非负整数且存活 ≤ 受试。 */
export function validateControls(controls) {
  /* 不先过滤全空行：报错行号与 UI 表格行号对应；全空行在校验时跳过、保存时丢弃。 */
  const list = (Array.isArray(controls) ? controls : []).map(normalizeControlRow);
  const issues = [];
  list.forEach((row, rowIndex) => {
    if (isBlankControl(row)) return;
    if (row.label === '') {
      issues.push({ code: 'lc50_control_label_required', index: rowIndex + 1 });
    }
    const doseText = row.dose === '' ? '0' : row.dose;
    if (Number(doseText) !== 0) {
      issues.push({ code: 'lc50_control_dose_invalid', index: rowIndex + 1 });
    }
    const tested = row.ntested === '' ? null : countOf(row.ntested);
    const survival = row.nsurvival === '' ? null : countOf(row.nsurvival);
    if (tested !== null && !isCount(tested)) {
      issues.push({ code: 'lc50_control_cell_not_count', index: rowIndex + 1 });
    }
    if (survival !== null && !isCount(survival)) {
      issues.push({ code: 'lc50_control_cell_not_count', index: rowIndex + 1 });
    }
    if (isCount(tested) && isCount(survival) && survival > tested) {
      issues.push({ code: 'lc50_control_survival_exceeds', index: rowIndex + 1 });
    }
  });
  return issues;
}

/** 记录顶层 lc50 对象里的 F04 扩展字段（entry_mode / controls）；缺省回落 death / []。 */
export function lc50ExtrasOf(saved) {
  const src = saved && typeof saved === 'object' ? saved : {};
  return {
    entryMode: normalizeEntryMode(src.entry_mode),
    controls: normalizeControls(src.controls),
  };
}

/* ── b-1604 F04：旧 1 行聚合记录 → 按重复拆分的提示与纯变换 ───────────────── */

/** 设计有 biological > 1 且记录只有 1 行宽表（旧聚合记录）→ 建议拆分。 */
export function shouldSuggestLc50Split(wide, biological) {
  const model = wide || { rows: [] };
  const rows = Array.isArray(model.rows) ? model.rows : [];
  const count = Number(biological);
  return rows.length === 1 && Number.isFinite(count) && Math.floor(count) > 1;
}

function cloneWideRow(row) {
  const out = {};
  Object.keys(row || {}).forEach((key) => {
    out[key] = Array.isArray(row[key]) ? row[key].slice() : [];
  });
  return out;
}

/**
 * 把 1 行聚合宽表按重复数拆成 n 行（不静默写回原记录：只改表单草稿，用户保存才落盘）。
 * 每格能整除就均分，否则置空并记入 skippedCells（由用户手工补）；其它形状原样返回。
 */
export function splitAggregateWideTable(wide, count) {
  const model = wide || { columns: [], rows: [] };
  const columns = (model.columns || []).slice();
  const rows = Array.isArray(model.rows) ? model.rows : [];
  const parts = Number(count);
  if (!Number.isFinite(parts) || Math.floor(parts) < 2 || rows.length !== 1) {
    return {
      model: { columns, rows: rows.map((row) => cloneWideRow(row)) },
      skippedCells: [],
    };
  }
  const splits = Math.floor(parts);
  const source = rows[0] || {};
  const keys = Object.keys(source);
  const outRows = Array.from({ length: splits }, () => {
    const row = {};
    keys.forEach((key) => {
      row[key] = columns.map(() => '');
    });
    return row;
  });
  const skippedCells = [];
  keys.forEach((key) => {
    columns.forEach((_, colIndex) => {
      const text = cellText(source[key] && source[key][colIndex]);
      if (text === '') return;
      const value = countOf(text);
      if (!isCount(value) || value % splits !== 0) {
        skippedCells.push({ key, column: colIndex + 1 });
        return;
      }
      const part = String(value / splits);
      outRows.forEach((row) => {
        row[key][colIndex] = part;
      });
    });
  });
  return { model: { columns, rows: outRows }, skippedCells };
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
