"""比色法检测项（assay）描述符与注册表（P3a）。

设计前提（用户 2026-12-05 拍板）：

- **描述符是代码，不是模板文件**。新增检测指标由 AI 写一个插件模块，在模块里构造
  :class:`AssaySpec` 并调用 :func:`register_assay`；不给人预留 JSON/YAML 填写表。
- **描述符自包含**：一个 assay 运行所需的全部事实都写在描述符里——数值口径
  （上样量、开/关曲线孔角色、试剂行、附加量项、派生行、条件行）、静态元数据
  （kind / role / recipe / prepare_note / source）、显示名、能力位、目的归属。
  它**不读** ``reagent_catalog.json`` / ``labels.json`` / ``count.py`` 常量或任何其它
  宿主文件，因此把这几个 assay 模块原样拷到仓外空目录仍可注册并算出同样结果。
- **每个 assay 一个独立模块**：见 ``core/calculators/assays/<key>.py``，导入即注册。
  本模块只装描述符与注册表，不 import 任何 assay 模块，可单独导入。

注册表形状照 ``core.design.entity`` 的 Compound / Reagent 注册表：显式 dict、
重复 key 立即报错、不做 import 自动扫描。唯一区别：``registered_assays`` 返回
**注册顺序**而不是排序后的键——检测项的规范顺序（BCA → MDA → SOD → GPx → CAT）
由注册顺序承载，排序会打乱它。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from . import registry_sources

#: 能力位：一个 assay 能出现在哪些「集合」里，用于区分语义不同的白名单。
#:
#: - ``countable``：可进计数（``count.ALL_ASSAYS`` / 试剂体积计算）；
#: - ``plate_annotatable``：可在板上标注（``objects.plate_assays()``）；
#: - ``goal_selectable``：可被实验目的勾选（``assays.ALLOWED_ASSAYS`` /
#:   ``REQUIRED_ASSAYS``）。
#:
#: 三者当前对 5 个比色法检测项都为真，但白名单语义本就不同（qPCR / 「无关」只可
#: 板标注，「裂解」只是目录分组），故显式建模而不是合并成一个集合。


@dataclass(frozen=True)
class AssayCapabilities:
    countable: bool = True
    plate_annotatable: bool = False
    goal_selectable: bool = True


@dataclass(frozen=True)
class PurposeSpec:
    """该 assay 在某个实验目的下的归属。

    ``required=True`` 表示该目的下由目的派生、用户不可取消（BCA 之于
    ``antioxidant_capacity``）；``required=False`` 表示用户可勾选。
    """

    purpose: str
    required: bool = False


@dataclass(frozen=True)
class AmountTerm:
    """附加量项：线性加到某条试剂行的 ``required_ul`` 与 ``total_ul`` 上，``loss`` 不变。

    ``basis``：``"unit_tche"`` = units × tche；``"tche"`` = tche。
    SOD 的 ``extra = 10·units·tche + 60·tche`` 由此表达。
    """

    basis: str
    ul: float


@dataclass(frozen=True)
class ReagentSpec:
    """一条试剂行；同一类型承载三种形态（按字段判别）：

    - **逐孔计算行**：``per_well_ul`` 有值（``c`` 为 ``"c"`` 动态或整数固定）；
    - **派生行**：``derived_from`` 指向同 assay 前面某条试剂，按 ``ratio_num/ratio_den``
      从父行每孔量 × 孔数派生，``rounding``（ceil）在 ``rounding_layer``（total）层做；
    - **固定行**：``fixed_ul`` 有值，不乘孔数；``only_if_standard_curve`` 为真时只在
      开标准曲线时出现。

    ``kind`` / ``role`` / ``recipe`` / ``prepare_note`` / ``source`` 是静态展示元数据，
    自包含地写在这里（P3b 会从描述符读它们，而不再读 reagent_catalog.json）。
    """

    name: str
    per_well_ul: float | None = None
    c: str | int = "c"
    is_primary: bool = False
    ceil_total: bool = False
    measure: str = "per_well"
    extra_terms: tuple[AmountTerm, ...] = ()
    # 派生行
    derived_from: str | None = None
    ratio_num: float = 0.0
    ratio_den: float = 0.0
    rounding: str = "ceil"
    rounding_layer: str = "total"
    # 固定行
    fixed_ul: float | None = None
    only_if_standard_curve: bool = False
    # 静态元数据（P3b 展示用）
    kind: str = "take"
    role: str = "standalone"
    recipe: str = ""
    prepare_note: str = ""
    source: str = ""

    @property
    def line_kind(self) -> str:
        """计算形态：``derived`` / ``fixed`` / ``per_well``。"""
        if self.derived_from is not None:
            return "derived"
        if self.fixed_ul is not None:
            return "fixed"
        return "per_well"


@dataclass(frozen=True)
class AssaySpec:
    """一个检测项的完整描述符（自包含）。

    ``reagents`` 的顺序就是计算结果里试剂行的顺序：逐孔行与派生行按列表顺序输出，
    固定行按它在列表中的位置输出（BCA 的派生行排在主工作液之后、标准液固定行最后）。
    ``catalog_only`` 是只在静态目录里出现、不参与计算的试剂（如「标准品稀释液」）。
    """

    key: str
    display_name: str
    sample_ul_per_well: float
    curve_wells: tuple[int, int]
    no_curve_wells: tuple[int, int]
    reagents: tuple[ReagentSpec, ...]
    catalog_only: tuple[ReagentSpec, ...] = ()
    capabilities: AssayCapabilities = field(default_factory=AssayCapabilities)
    purposes: tuple[PurposeSpec, ...] = ()
    #: 计数侧无条件的兜底必测（BCA）：compute_count 即使调用方没选也会计入。
    always_counted: bool = False
    #: 每个实验单元、每个技术重复额外消耗的样品孔数（SOD 空白3 = 1）。
    extra_blank_sample_wells_per_unit: float = 0.0
    title: str = ""
    description: str = ""
    #: 刻意偏离说明书等需要给人看的说明（如 MDA 9 点的依据）。
    notes: str = ""

    # ---- 定量计算口径（b-740，取值全部来自 b-739 的试剂盒原文）----
    #: 标准曲线浓度点（按浓度升序；无标准曲线时为空）。只描述**曲线口径**，
    #: 与 ``curve_wells``（规划孔数）是两件事，可因用户拍板而不一致。
    standard_curve_points: tuple[float, ...] = ()
    standard_curve_unit: str = ""
    #: 测量波长 / 参比波长（nm）；``None`` = 无。
    measurement_wavelength_nm: float | None = None
    reference_wavelength_nm: float | None = None
    #: 结果单位（如 ``mg/mL`` / ``U/mg 蛋白``）。
    result_unit: str = ""
    #: GPx 公式常量：TNB 在 A412 的摩尔消光系数（µM⁻¹cm⁻¹）与 96 孔光径（cm）。
    epsilon_per_uM_cm: float | None = None
    path_length_cm: float | None = None
    #: 反应体系总体积（ml）；GPx/SOD 的体积归一用。
    reaction_volume_ml: float | None = None
    #: 默认稀释倍数（CAT 的 250，可改）。
    default_dilution_factor: float | None = None
    #: 公式说明——**只是给人看的文案，绝不参与求值**（计算见
    #: ``core.calculators.assays.antioxidant`` 的显式纯函数）。
    calculation: str = ""

    # ---- 呈现侧（P3b）：只影响试剂计划的文案/顺序/导出，不参与数值计算 ----
    #: 孔位角色依据（开标准曲线时）：来源与说明。
    well_role_basis_source: str = ""
    well_role_basis_note: str = ""
    #: 关标准曲线时的说明；``None`` = 沿用 ``well_role_basis_note``。
    well_role_basis_note_no_curve: str | None = None
    #: 试剂计划里置顶（如 BCA 先算，其余按请求顺序）。
    pin_first: bool = False
    #: 开标准曲线时附带的专属提示（``code``, ``text``）；``None`` = 无。
    standard_curve_hint: tuple[str, str] | None = None
    #: 裂解分项说明模板，``{per_unit_ul}`` 为每单元取样量（整数）；空 = 不写。
    breakdown_note: str = ""
    #: 导出「为什么该指标只测一次」时选它（每管合并上清只测一次，如 BCA）。
    pooled_measure_once: bool = False
    #: 仅标准曲线才需要的目录项名称（补充试剂行上的 ``only_if_standard_curve``）。
    standard_curve_only_reagents: tuple[str, ...] = ()


class UnknownAssay(LookupError):
    """``key`` 没有对应的 assay 描述符。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的检测指标 {key!r}；已注册：{', '.join(self.registered) or '（无）'}"
        )


_ASSAYS: dict[str, AssaySpec] = {}

#: 内置描述符是否已触发注册（``ensure_builtin_assays`` 用；不依赖自动扫描）。
_BUILTINS_LOADED = False


def _validate(spec: AssaySpec) -> None:
    if not isinstance(spec.key, str) or not spec.key:
        raise ValueError("assay 描述符必须有非空 key")
    if spec.sample_ul_per_well <= 0:
        raise ValueError(f"{spec.key}: sample_ul_per_well 必须为正数")
    for name, wells in (
        ("curve_wells", spec.curve_wells),
        ("no_curve_wells", spec.no_curve_wells),
    ):
        if len(wells) != 2 or any(int(v) < 0 for v in wells):
            raise ValueError(f"{spec.key}: {name} 必须是两个非负整数")
    points = spec.standard_curve_points
    if points:
        if any(float(v) < 0 for v in points):
            raise ValueError(f"{spec.key}: standard_curve_points 不能有负浓度")
        if list(points) != sorted(points):
            raise ValueError(f"{spec.key}: standard_curve_points 必须按浓度升序")
    for name, value in (
        ("measurement_wavelength_nm", spec.measurement_wavelength_nm),
        ("reference_wavelength_nm", spec.reference_wavelength_nm),
    ):
        if value is not None and not 200.0 <= float(value) <= 1000.0:
            raise ValueError(f"{spec.key}: {name} 必须在 200–1000 nm 之间")
    seen: list[str] = []
    for line in spec.reagents:
        if line.name in seen:
            raise ValueError(f"{spec.key}: 试剂行 {line.name!r} 重复")
        if line.derived_from is not None:
            if line.derived_from not in seen:
                raise ValueError(
                    f"{spec.key}: 派生行 {line.name!r} 的父试剂 {line.derived_from!r} "
                    "必须先于它出现"
                )
            if not line.ratio_den:
                raise ValueError(f"{spec.key}: 派生行 {line.name!r} 的 ratio_den 不能为 0")
            if line.rounding != "ceil" or line.rounding_layer != "total":
                raise ValueError(
                    f"{spec.key}: 暂只支持 ceil 于 total 层取整"
                    f"（{line.name!r}: {line.rounding}/{line.rounding_layer}）"
                )
        elif line.fixed_ul is not None:
            if line.fixed_ul <= 0:
                raise ValueError(f"{spec.key}: 固定行 {line.name!r} 的 fixed_ul 必须为正数")
        elif line.per_well_ul is None:
            raise ValueError(
                f"{spec.key}: 试剂行 {line.name!r} 既无 per_well_ul、也无固定/派生来源"
            )
        seen.append(line.name)


def register_assay(spec: AssaySpec, *, replace: bool = False) -> None:
    """显式注册一个 assay 描述符；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``replace=True`` 是 P6 插件的覆盖语义：同 key 已注册时**换掉**旧描述符
    （字典顺序不变，``registered_assays`` 的规范顺序因此稳定），并立即对之后所有
    ``get_assay`` / ``compute_count`` / 试剂计划生效。默认 ``False`` 与改动前逐字一致。
    """
    _validate(spec)
    verdict = registry_sources.adjudicate(
        "assay", spec.key, spec, replace=replace, existing=_ASSAYS.get(spec.key)
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"检测指标 {spec.key!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _ASSAYS[spec.key] = spec


def registered_assays() -> list[str]:
    """已注册 assay 的键，**按注册顺序**（即规范顺序）；不是字典序。"""
    return list(_ASSAYS)


def registered_assay_specs() -> list[AssaySpec]:
    """已注册的 assay 描述符，按注册顺序。"""
    return list(_ASSAYS.values())


def get_assay(key: str) -> AssaySpec:
    """按 key 取描述符；未注册抛 :class:`UnknownAssay`（带已注册列表）。"""
    try:
        return _ASSAYS[key]
    except KeyError:
        raise UnknownAssay(key, registered_assays()) from None


def assays_with(*, countable: bool | None = None,
                plate_annotatable: bool | None = None,
                goal_selectable: bool | None = None) -> list[str]:
    """按能力位筛出 assay 键（注册顺序）。只传需要的条件，未传的不筛。"""
    result: list[str] = []
    for key in _ASSAYS:
        caps = _ASSAYS[key].capabilities
        if countable is not None and caps.countable != countable:
            continue
        if plate_annotatable is not None and caps.plate_annotatable != plate_annotatable:
            continue
        if goal_selectable is not None and caps.goal_selectable != goal_selectable:
            continue
        result.append(key)
    return result


def purposes_for(key: str) -> tuple[PurposeSpec, ...]:
    """该 assay 的目的归属（``PurposeSpec`` 序列）。"""
    return get_assay(key).purposes


def ensure_builtin_assays() -> None:
    """导入内置 assay 模块触发自注册（幂等）。

    延迟 import ``core.calculators.assays``：本模块因此不依赖任何 assay 数据，
    可被自包含测试单独导入。已经在 ``core.calculators.__init__`` 里注册过时为空操作。
    """
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    import core.calculators.assays  # noqa: F401  # 导入即注册内置描述符
    _BUILTINS_LOADED = True


__all__ = [
    "AssayCapabilities",
    "PurposeSpec",
    "AmountTerm",
    "ReagentSpec",
    "AssaySpec",
    "UnknownAssay",
    "register_assay",
    "registered_assays",
    "registered_assay_specs",
    "get_assay",
    "assays_with",
    "purposes_for",
    "ensure_builtin_assays",
]
