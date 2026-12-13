/* 通用「数值 + 单位」控件（b-407）。
 *
 * 一个数字输入框右侧紧贴单位下拉，读起来就是「1 mg/mL」「10 mL」；单位不是
 * 独立字段。label / hint / 无障碍文案 / 单位选项全部取术语表，HTML 里不硬写
 * 单位串。后续试剂库表单（library/reagents）直接调 ``unitField`` 即可复用。
 *
 * 键盘：输入框可打字；Tab 到单位下拉；方向键换单位、Enter 确认（原生 select）。
 */

import * as app from './app.js';

function entry(code) {
  return app.state.labels[code] || {};
}

function unitValues(code) {
  const values = entry(code).values;
  return values && typeof values === 'object' ? values : {};
}

/** 按术语表的 values 填满一个已有的单位下拉（供不便整体重建的静态字段复用）。 */
export function fillUnitOptions(select, optionsCode, preferred) {
  if (!select) return;
  const values = unitValues(optionsCode);
  select.innerHTML = '';
  Object.keys(values).forEach((value) => {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = values[value];
    select.appendChild(option);
  });
  if (preferred && values[preferred] !== undefined) select.value = preferred;
}

/**
 * 生成完整的 ``.field``：label + 数字框 + 紧贴的单位下拉 + hint。
 *
 * @param {object} spec
 * @param {string} spec.fieldCode     主字段术语 code（label / hint 来源）
 * @param {string} spec.inputId       数字输入框 id
 * @param {string} spec.unitId        单位下拉 id
 * @param {string} spec.unitLabelCode 单位下拉的无障碍 name 术语 code
 * @param {string} spec.optionsCode   单位选项列表术语 code（values）
 * @param {string} [spec.placeholder] 数字框占位
 * @param {string} [spec.defaultUnit] 初始单位
 * @param {string} [spec.value]       初始数值
 * @returns {HTMLDivElement}
 */
export function unitField(spec) {
  const term = entry(spec.fieldCode);
  const unitTerm = entry(spec.unitLabelCode);
  const values = unitValues(spec.optionsCode);

  const field = document.createElement('div');
  field.className = 'field';
  field.dataset.field = spec.fieldCode;

  const label = document.createElement('label');
  label.htmlFor = spec.inputId;
  label.textContent = term.zh || '';
  field.appendChild(label);

  const row = document.createElement('div');
  row.className = 'unit-field';

  const input = document.createElement('input');
  input.id = spec.inputId;
  input.type = 'text';
  input.inputMode = 'decimal';
  input.placeholder = spec.placeholder || '';
  if (spec.value !== undefined && spec.value !== null) input.value = String(spec.value);
  row.appendChild(input);

  const select = document.createElement('select');
  select.id = spec.unitId;
  select.className = 'unit-field-unit';
  select.setAttribute('aria-label', unitTerm.zh || app.term('unit_field.l77_0'));
  if (unitTerm.help) select.title = unitTerm.help;
  Object.keys(values).forEach((value) => {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = values[value];
    select.appendChild(option);
  });
  if (spec.defaultUnit && values[spec.defaultUnit] !== undefined) {
    select.value = spec.defaultUnit;
  }
  row.appendChild(select);

  field.appendChild(row);

  const hint = document.createElement('p');
  hint.className = 'hint';
  hint.textContent = term.help || '';
  field.appendChild(hint);

  return field;
}

/** 把 ``unitField`` 生成的控件挂到宿主位置（宿主元素本身被替换）。 */
export function mountUnitField(host, spec) {
  if (!host) return null;
  const node = unitField(spec);
  host.replaceWith(node);
  return node;
}
