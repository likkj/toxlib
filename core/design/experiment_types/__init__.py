"""实验类型注册表（M2a；b-387 起**按实验目的注册**）。

依据 ``docs/architecture/09_对象模型与板模型.md`` §7：一个 ``type_key`` 恰好一个实现。
2026-12-03 用户拍板：实验类型按**目的**划分（急性毒性 / 抗氧化能力 / 基因表达定量 /
其他），检测指标是目的下的子集。``bca`` 不再是独立类型，BCA 由
``antioxidant_capacity`` 的 ``required_assays`` 派生（见 ``core/design/assays.py``）。

**显式 dict 注册表，不做 import 自动扫描**（I-11）；未知目的拒绝并列出已注册值。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..ports import CalculatorRef, ExperimentType, MethodTemplateRef, RuleSetRef
from ..assays import PURPOSES, _descriptor_assays
from .. import registry_sources


@dataclass(frozen=True)
class ExperimentTypeInfo:
    """``ExperimentType`` 的注册项。

    描述符只装路由真正用到的静态事实：计算器、试剂计划路径、文件对话框类型、
    结果页归属、默认勾选指标；指标集合由目的固定。
    """

    type_key: str
    #: 界面显示名（b-528）：`/api/labels` 的 `experiment.goal` 与概览都从这里派生。
    #: 空串表示回落到 `type_key`（注册项应显式给出，避免界面露出内部键）。
    display_name: str = ""
    #: 该目的是否提供「检测指标」选择器（R15，b-770）。这是注册表声明，前端照它
    #: 显隐，**不判 purpose 字面串**。``False`` = 这个目的的指标勾选从 UI 移除
    #: （勾了也没有计算器消费）；与「没有可勾项所以隐藏空块」是两条独立理由。
    assay_picker: bool = True
    calculator_ref: Optional[CalculatorRef] = None
    ruleset_ref: Optional[RuleSetRef] = None
    method_template_ref: Optional[MethodTemplateRef] = None
    allowed_assays: tuple[str, ...] = ()
    required_assays: tuple[str, ...] = ()
    #: 试剂计划路径：``"count"`` / ``"qpcr-prep"``；``None`` = 不产试剂计划。
    reagent_plan: Optional[str] = None
    #: 文件对话框预置类型 ``(label, pattern)``；空 = 无预置（退回默认过滤器）。
    file_types: tuple[tuple[str, str], ...] = ()
    #: 出现在哪些结果页（目前只有 ``"qpcr-results"``）。
    result_views: tuple[str, ...] = ()
    #: 新建实验未显式给指标时的默认勾选。
    default_assays: tuple[str, ...] = ()
    #: 实验节点下的**有序树步骤** ``(kind, label_code, host)``（b-542 / b-769）：
    #: kind 与前端视图描述符的 ``tree.kind`` / ``tree.kinds`` 对应，label_code 取
    #: ``/api/labels``，host 指明这一条挂在哪（见 ``STEP_HOST_*``）。顺序即树里的显示顺序；
    #: 空 = 前端回落为单「设计」步骤。步骤只表达「有哪些入口」，不表达业务计算。
    #:
    #: b-769（方案 A）：树是**扁平列表 + host 字段**，只支持一层——条目要么挂在实验节点
    #: 顶层（``host="top"``），要么挂到某个宿主节点下（``design`` / ``records`` /
    #: ``analysis``）。旧式 2 元组 ``(kind, label_code)`` 等价于 ``host="top"``，读侧仍兼容。
    #: 「按目的显隐」天然由本字段决定：某目的不声明某个 kind，它就不出现；前端不判断
    #: 实验目的字面串。
    tree_steps: tuple[tuple[str, str, str], ...] = ()
    #: 该目的在设计页显示的全部设计字段（B-2，b-762）。键是 ``design`` 的实际键名
    #: （``groups`` / ``animals_per_group`` / ``dose`` / ``route`` / ``reagent_refs`` ...）；
    #: 前端从 ``/api/experiment-types`` 读这份声明决定显隐，**不判 purpose 字面串**。
    design_fields: tuple[str, ...] = ()
    #: ``design_fields`` 中必填的子集；``validation._validate_design`` 按同一份声明校验。
    required_design_fields: tuple[str, ...] = ()

    def ruleset(self) -> Optional[RuleSetRef]:
        return self.ruleset_ref

    def calculator(self) -> Optional[CalculatorRef]:
        return self.calculator_ref

    def method_template(self) -> Optional[MethodTemplateRef]:
        return self.method_template_ref


class UnknownExperimentType(LookupError):
    """未注册的实验目的；``registered`` 为当时的已注册值。"""

    def __init__(self, type_key: str, registered: list[str]) -> None:
        self.type_key = type_key
        self.registered = list(registered)
        super().__init__(
            f"未注册的实验目的 {type_key!r}；已注册：{', '.join(self.registered)}"
        )


#: qPCR 数据文件选择器的预置过滤器（``dialog_files`` 的 purpose=qpcr）。
_QPCR_FILE_TYPES = (
    ("qPCR 数据（.xls / .csv）", "*.xls *.xlsx *.csv"),
    ("所有文件", "*.*"),
)


#: 树步骤的宿主（b-769 · 方案 A）。``tree_steps`` 每个条目带一个 host：
#:
#: - ``"top"``     —— 挂在实验节点顶层（旧式 2 元组的缺省语义）；
#: - ``"design"``  —— 挂在「设计」步骤节点下（设计子树）；
#: - ``"records"`` —— 挂在固定的「实验记录」入口节点下（录入子项）；
#: - ``"analysis"``—— 挂在固定的「分析」入口节点下（分析子项）。
#:
#: 只支持一层：host 指向宿主，宿主自己不能再是 host。除 ``top`` 外的宿主由前端按
#: 节点 kind 匹配——``design`` 是顶层步骤，``records`` / ``analysis`` 是前端固定挂的入口。
STEP_HOST_TOP = "top"
STEP_HOST_DESIGN = "design"
STEP_HOST_RECORDS = "records"
STEP_HOST_ANALYSIS = "analysis"
STEP_HOSTS = (STEP_HOST_TOP, STEP_HOST_DESIGN, STEP_HOST_RECORDS, STEP_HOST_ANALYSIS)


def normalize_tree_steps(
    steps: tuple[tuple[str, ...], ...] | None,
) -> tuple[tuple[str, str, str], ...]:
    """把 ``tree_steps`` 归一到 3 元组 ``(kind, label_code, host)``。

    兼容旧式 2 元组：``(kind, label_code)`` 视为 ``host="top"``。host 为空串同样取 ``top``。
    未知 host 直接报错（插件声明错误在读取时暴露，而不是静默挂到错误位置）。
    """
    normalized: list[tuple[str, str, str]] = []
    for index, step in enumerate(steps or (), start=1):
        if not isinstance(step, (tuple, list)) or len(step) not in (2, 3):
            raise ValueError(f"tree_steps[{index}] 必须是 (kind, label_code[, host])：{step!r}")
        kind, label_code = step[0], step[1]
        host = (step[2] if len(step) == 3 else "") or STEP_HOST_TOP
        if host not in STEP_HOSTS:
            raise ValueError(
                f"tree_steps[{index}] 的 host 未知：{host!r}；可用：{', '.join(STEP_HOSTS)}"
            )
        normalized.append((str(kind), str(label_code), host))
    return tuple(normalized)


def _info(
    purpose: str,
    calculator: Optional[str] = None,
    *,
    display_name: str = "",
    assay_picker: bool = True,
    allowed_assays: Optional[tuple[str, ...]] = None,
    required_assays: Optional[tuple[str, ...]] = None,
    reagent_plan: Optional[str] = None,
    file_types: tuple[tuple[str, str], ...] = (),
    result_views: tuple[str, ...] = (),
    default_assays: tuple[str, ...] = (),
    tree_steps: tuple[tuple[str, ...], ...] = (),
    design_fields: tuple[str, ...] = (),
    required_design_fields: tuple[str, ...] = (),
) -> ExperimentTypeInfo:
    if allowed_assays is None and required_assays is None:
        derived_allowed, derived_required = _descriptor_assays(purpose)
    else:
        derived_allowed = tuple(allowed_assays or ())
        derived_required = tuple(required_assays or ())
    return ExperimentTypeInfo(
        purpose,
        display_name=display_name,
        assay_picker=assay_picker,
        calculator_ref=calculator,
        allowed_assays=derived_allowed,
        required_assays=derived_required,
        reagent_plan=reagent_plan,
        file_types=tuple(file_types),
        result_views=tuple(result_views),
        default_assays=tuple(default_assays),
        tree_steps=normalize_tree_steps(tree_steps),
        design_fields=tuple(design_fields),
        required_design_fields=tuple(required_design_fields),
    )


#: 实验节点下的步骤形状（b-542 / b-769）：kind 与视图描述符的 ``tree.kind`` /
#: ``tree.kinds`` 一致，host 指明挂在哪一层。
_DESIGN_STEP = ("design", "shell.tree.design", STEP_HOST_TOP)
#: 「计算试剂」：只有声明的 reagent_plan 的目的才有这一步。
_REAGENT_STEP = ("reagent_plan", "shell.tree.reagent_plan", STEP_HOST_TOP)
#: 「板」入口（b-863）：只有确实走 96 孔板链路的目的才声明这一步——比色法指标
#: 带 ``plate_annotatable`` 的目的（抗氧化能力）与 qPCR（QuantStudio 板适配器）。
#: 不声明就不出现板节点，也就没有「0 块板」这种孤儿 tooltip；前端只按
#: ``tree_steps`` 渲染，不写「板为空就隐藏」的临时判断，也不判 purpose 字面串。
_PLATE_STEP = ("plates", "shell.tree.plates", STEP_HOST_TOP)
#: 实验记录节点下的两个录入子项（b-639 / b-769 显式 host）：只有显式登记它们的目的
#: （目前是 qPCR）才会在树里出现。``rna_entry`` / ``qpcr_entry`` 以 ``_entry`` 结尾，
#: 前端去掉后缀作为记录层录入面板键（rna / qpcr）。
_RNA_ENTRY_STEP = ("rna_entry", "shell.tree.rna_entry", STEP_HOST_RECORDS)
_QPCR_ENTRY_STEP = ("qpcr_entry", "shell.tree.qpcr_entry", STEP_HOST_RECORDS)
#: 分析节点下的子项（b-643）：分析消费实验记录的数据。
_QPCR_ANALYSIS_STEP = ("qpcr_analysis", "shell.tree.qpcr", STEP_HOST_ANALYSIS)
#: 急性设计子树（b-773 · 6-2）：急性专属设计字段与判据检查入口，挂在「设计」步骤下。
_ACUTE_DESIGN_STEP = ("acute_design", "shell.tree.acute_design", STEP_HOST_DESIGN)
#: 慢性设计子树（b-812）：周期 / 给药频率 / 观察时点 / 终点的编辑入口，挂在「设计」步骤下。
_CHRONIC_DESIGN_STEP = ("chronic_design", "shell.tree.chronic_design", STEP_HOST_DESIGN)
#: 半致死（LC50）结果录入（b-773 · 6-2）：挂在「实验记录」节点下，与 RNA / qPCR 录入同级。
_LC50_ENTRY_STEP = ("lc50_entry", "shell.tree.lc50_entry", STEP_HOST_RECORDS)

#: 设计字段键（B-2 口径，b-762）。键名与 ``Design`` / ``DesignGroup`` 的落盘键一致；
#: ``groups`` 代表设计组表本身（``animals_per_group`` / ``role`` / ``dose`` 都在组行里）。
#: ``other`` 的最小默认集＝分组 / 组内动物数 / 角色 / 剂量 / 重复（R17），其中剂量列
#: 自带单位选择，所以 ``dose_unit`` 跟 ``dose`` 一起声明。
_GENERAL_DESIGN_FIELDS = ("groups", "animals_per_group", "role", "dose", "dose_unit", "replicates")
#: 四个目的共同的必填子集：没有组或没有重复数，设计不成立（与 ``_validate_design``
#: 的既有结构校验同口径，注册表声明只是把同一事实数据化）。
_REQUIRED_DESIGN_FIELDS = ("groups", "replicates")

#: 慢性设计字段（b-812，用户 2026-12-08 拍板）。**不复用 ``observation``**——那个键在
#: ``ACUTE_DESIGN_KEYS`` 里，声明它会整块点亮急性 UI。慢性用自己的键名：
#:
#: - ``period``：周期档位闭集 ``subchronic_28d`` / ``subchronic_90d`` / ``chronic``；
#: - ``dosing_frequency``：给药频率自由文本（前端给预设 + 自定义）；
#: - ``observation_timepoints``：观察时点（整数天）列表，只存结构、不自动展开日程；
#: - ``endpoints``：终点清单 ``[{name, unit, timepoints}]``，``name`` 与记录 ``series`` 字字对齐；
#: - ``duration_days`` / ``protocol``：b-812 起打通写路径（此前全应用无入口）。
_CHRONIC_DESIGN_KEYS = (
    "period",
    "dosing_frequency",
    "observation_timepoints",
    "endpoints",
    "duration_days",
    "protocol",
)

#: 显式注册表（09 §7）：键是实验目的。
REGISTRY: dict[str, ExperimentType] = {
    "acute_toxicity": _info(
        "acute_toxicity",
        display_name="急性毒性",
        # b-773（6-2）：「设计」下挂急性设计子树；「实验记录」下挂 LC50 结果录入。
        # 其它目的不声明这两项，树里天然不出现（选基因定量就看不到半致死）。
        # b-863：本目的按动物分组 / 剂量 / 观察与 LC50 建模，设计字段里没有板或孔
        # 概念，也不走比色法板链路 → 不声明 _PLATE_STEP。
        tree_steps=(_DESIGN_STEP, _ACUTE_DESIGN_STEP, _LC50_ENTRY_STEP),
        # 按急性视图实际编辑的字段声明（b-762）：route 在急性页可写，其余是急性判据输入。
        design_fields=(
            "groups", "animals_per_group", "role", "dose", "dose_unit", "replicates",
            "route", "phase", "observation_hours", "observation", "exposure_mode",
            "renewal_frequency", "animals_per_unit", "vehicle", "acute_enabled_rules",
            # b-773：组级急性字段也在设计页编辑（只在声明它们的目的下显示）。
            "control_type", "uses_vehicle", "vehicle_concentration", "vehicle_unit",
            # b-863：与 antioxidant_capacity / qpcr 同形的实验级母液 + 组级工作液关联。
            "reagent_refs",
        ),
        required_design_fields=_REQUIRED_DESIGN_FIELDS,
    ),
    "antioxidant_capacity": _info(
        "antioxidant_capacity",
        calculator="count",
        display_name="抗氧化能力",
        reagent_plan="count",
        # b-863：本目的全部指标（BCA / MDA / SOD / GPx / CAT）在描述符里都声明
        # ``plate_annotatable=True``，读数按 96 孔板对齐（core/calculators/assays/
        # alignment.py）→ 声明板入口。
        tree_steps=(_DESIGN_STEP, _REAGENT_STEP, _PLATE_STEP),
        design_fields=_GENERAL_DESIGN_FIELDS + ("reagent_refs",),
        required_design_fields=_REQUIRED_DESIGN_FIELDS,
    ),
    "qpcr": _info(
        "qpcr",
        calculator="qpcr",
        display_name="基因表达定量",
        # qPCR 不是比色法 assay、不注册到 assay 注册表，指标在这里显式声明。
        allowed_assays=("qPCR",),
        required_assays=(),
        reagent_plan="qpcr-prep",
        file_types=_QPCR_FILE_TYPES,
        result_views=("qpcr-results",),
        default_assays=("qPCR",),
        # b-863：qPCR 走 QuantStudio 板文件适配器（core/calculators/plate/adapters/
        # quantstudio_xls），板 ``assay`` 取值也含 qPCR → 声明板入口。
        tree_steps=(
            _DESIGN_STEP,
            _REAGENT_STEP,
            _PLATE_STEP,
            _RNA_ENTRY_STEP,
            _QPCR_ENTRY_STEP,
            _QPCR_ANALYSIS_STEP,
        ),
        design_fields=_GENERAL_DESIGN_FIELDS + ("reagent_refs",),
        required_design_fields=_REQUIRED_DESIGN_FIELDS,
    ),
    "other": _info(
        "other",
        display_name="其他 / 自定义",
        # R15（b-770）：占位目的不提供指标选择器——它的 allowed 由 assay 描述符
        # 派生（BCA/MDA/SOD/GPx/CAT），但那些勾选没有计算器消费，所以按目的声明
        # 移除整块，而不是靠「allowed 为空」推断。
        assay_picker=False,
        # b-863：占位目的一律按「不堆能力」处理——设计字段只有动物分组一类的通用集，
        # 没有板 / 孔概念，也不提供指标选择；板链路无法确证 → 未核，先不声明
        # _PLATE_STEP（见 issues/design/板入口按目的声明_待讨论.md）。
        tree_steps=(_DESIGN_STEP,),
        # A8：占位目的不堆能力——只声明最小默认设计字段（R17）。
        design_fields=_GENERAL_DESIGN_FIELDS,
        required_design_fields=_REQUIRED_DESIGN_FIELDS,
    ),
    "chronic_toxicity": _info(
        "chronic_toxicity",
        display_name="慢性毒性",
        # 用户 2026-12-08：慢性按「四目的 × 四段矩阵」多一行，设计 / 记录 / 分析 / 结果
        # 四段全做；不做计算器、不做试剂计划、不做专用结果面板、不判合规。
        # 因此 calculator_ref / reagent_plan / result_views / ruleset_ref 全部留空
        # （``_info`` 没有 ruleset 传参通道，也不为它改签名）。
        assay_picker=False,
        # b-863：慢性按动物分组 / 周期 / 给药频率 / 终点记录，没有板或孔概念，
        # 也不做计算器 → 不声明 _PLATE_STEP。
        tree_steps=(_DESIGN_STEP, _CHRONIC_DESIGN_STEP),
        design_fields=_GENERAL_DESIGN_FIELDS
        + ("route",)
        # b-863：与 antioxidant_capacity / qpcr 同形的实验级母液 + 组级工作液关联。
        + ("reagent_refs",)
        + _CHRONIC_DESIGN_KEYS,
        # 必填只到结构层面（有组、有重复数）；周期 / 时点 / 终点不设必填——
        # 软件只记录与汇总，不替用户判定设计是否合规。
        required_design_fields=_REQUIRED_DESIGN_FIELDS,
    ),
}


def register(experiment_type: ExperimentType, *, replace: bool = False) -> None:
    """显式注册一个目的；默认重复注册立即报错（09 §7）。

    ``replace=True`` 允许插件覆盖内置字面量项（``REGISTRY`` 里那 4 项）或先注册的项；
    ``purposes()`` / ``get_type()`` / ``/api/experiment-types`` 都读同一个字典，
    因此替换立即生效。默认 ``False`` 行为不变。
    """
    verdict = registry_sources.adjudicate(
        "experiment_type",
        experiment_type.type_key,
        experiment_type,
        replace=replace,
        existing=REGISTRY.get(experiment_type.type_key),
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(
            f"实验目的 {experiment_type.type_key!r} 已注册，不能重复注册"
        )
    if verdict == registry_sources.APPLY:
        REGISTRY[experiment_type.type_key] = experiment_type


def registered_types() -> list[str]:
    """已注册目的键（排序）。"""
    return sorted(REGISTRY)


def get_type(type_key: str) -> ExperimentType:
    """取注册项；未注册抛 ``UnknownExperimentType``（带已注册列表）。"""
    try:
        return REGISTRY[type_key]
    except KeyError:
        raise UnknownExperimentType(type_key, registered_types()) from None


# --------------------------------------------------------------------------- #
# b-397 扩展位 ⑥：目的 → 指标 / 计算器 的显式入口
# --------------------------------------------------------------------------- #
def allowed_assays_for(type_key: str) -> tuple[str, ...]:
    """该目的允许用户勾选的指标（``ExperimentTypeInfo.allowed_assays``）。"""
    return tuple(getattr(get_type(type_key), "allowed_assays", ()) or ())


def required_assays_for(type_key: str) -> tuple[str, ...]:
    """由该目的派生、用户不可取消的必测指标。"""
    return tuple(getattr(get_type(type_key), "required_assays", ()) or ())


def effective_assays_for(type_key: str, selected: Optional[list[str]] = None) -> list[str]:
    """计算输入：``selected ∪ required_assays``，按规范顺序去重。"""
    from ..assays import effective_assays

    return effective_assays(type_key, selected)


def resolve_calculator(type_key: str):
    """把注册项的 ``calculator_ref`` 解析成计算器实现（无则 ``None``）。

    这是 ``calculator_ref`` 字符串的**唯一解析入口**（b-397）；调用方不再自己比字符串。
    未注册的 ``calculator_ref`` 抛 ``core.calculators.registry.UnknownCalculator``。
    """
    from core.calculators.registry import get_calculator

    return get_calculator(getattr(get_type(type_key), "calculator", lambda: None)())


def reagent_plan_for(type_key: str) -> Optional[str]:
    """该目的的试剂计划路径（``count`` / ``qpcr-prep`` / ``None``）。"""
    return getattr(get_type(type_key), "reagent_plan", None)


def file_types_for(type_key: str) -> tuple[tuple[str, str], ...]:
    """该目的的文件对话框预置类型；空 = 无预置。"""
    return tuple(getattr(get_type(type_key), "file_types", ()) or ())


def result_views_for(type_key: str) -> tuple[str, ...]:
    """该目的出现在哪些结果页。"""
    return tuple(getattr(get_type(type_key), "result_views", ()) or ())


def default_assays_for(type_key: str) -> tuple[str, ...]:
    """新建实验未显式给指标时的默认勾选。"""
    return tuple(getattr(get_type(type_key), "default_assays", ()) or ())


def tree_steps_for(type_key: str) -> tuple[tuple[str, str, str], ...]:
    """实验节点下的有序树步骤 ``(kind, label_code, host)``（b-542 / b-769）。

    读侧归一：插件直接构造 ``ExperimentTypeInfo`` 时若给的是旧式 2 元组，这里补
    ``host="top"``，调用方拿到的永远是 3 元组。
    """
    return normalize_tree_steps(getattr(get_type(type_key), "tree_steps", ()) or ())


def design_fields_for(type_key: str) -> tuple[str, ...]:
    """该目的在设计页显示的全部设计字段（B-2，b-762）；未声明 = 空，前端不按目的猜。"""
    return tuple(getattr(get_type(type_key), "design_fields", ()) or ())


def required_design_fields_for(type_key: str) -> tuple[str, ...]:
    """``design_fields`` 中必填的子集；``_validate_design`` 按同一份声明校验。"""
    return tuple(getattr(get_type(type_key), "required_design_fields", ()) or ())


def assay_picker_for(type_key: str) -> bool:
    """该目的是否提供「检测指标」选择器（R15，b-770）；未声明默认提供。"""
    return bool(getattr(get_type(type_key), "assay_picker", True))


def display_name_for(type_key: str) -> str:
    """该目的的界面显示名（b-528）：注册项未给则回落到 ``type_key``。"""
    return getattr(get_type(type_key), "display_name", "") or type_key


__all__ = [
    "ExperimentTypeInfo",
    "UnknownExperimentType",
    "REGISTRY",
    "PURPOSES",
    "STEP_HOST_TOP",
    "STEP_HOST_DESIGN",
    "STEP_HOST_RECORDS",
    "STEP_HOST_ANALYSIS",
    "STEP_HOSTS",
    "normalize_tree_steps",
    "register",
    "registered_types",
    "get_type",
    "allowed_assays_for",
    "required_assays_for",
    "effective_assays_for",
    "resolve_calculator",
    "reagent_plan_for",
    "file_types_for",
    "result_views_for",
    "default_assays_for",
    "tree_steps_for",
    "design_fields_for",
    "required_design_fields_for",
    "assay_picker_for",
    "display_name_for",
]
