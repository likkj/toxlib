"""实验记录的数据契约（b-557）。

一条记录 = **一次实验**，分两组字段：

1. **过程信息**：``experiment`` / ``kind`` / ``date`` / ``operator`` / ``purpose`` /
   ``summary`` / ``notes`` / ``method`` / ``instrument`` / ``photos`` / ``refs``；
2. **数据**：一张通用长表（列见 ``DATA_COLUMNS``）。

``experiment`` 是**必填**字段，存所属实验的 ``exp_id``；实验归属由它表达，不编进
``record_id`` 或目录名（b-583）。

``kind`` 是**元信息标签**（闭集），不是不同通道：``general`` / ``rna`` / ``qpcr``
都走同一条记录通道 ``experiment_records``（用户 2026-12-05 判据：不逐个建模板）。
``rna`` 在 b-583 曾移出闭集，b-631 按用户拍板加回：RNA 测量以「一条记录 = 一批」
的形态并入记录层（照片 / 日期 / 来源对批内所有行生效），不再写
``experiment.toxj`` 的 ``rna_measurements`` 字段。

``refs`` 只存引用、不复制内容（``02_项目文件与分级`` §5「引用快照」口径的裁剪版）：
``plates[]`` 是板 id，``reagents[]`` 是试剂 id，``entities[]`` 是实体 id，
``samples[]`` 是自由字符串。``raw[]``（b-752）是**原始仪器文件的项目内相对路径**
（如 ``assets/raw/<实验id>/2026-11-19_xxx.xls``）——它同样只存引用，不内联字节；
文件名本身是可追溯的原名，内容由 ``study.assets`` 的 ``AssetRef.sha256`` 兜底。
``records[]``（b-769）是**同一条通道里的记录 id**：把「结果录入」这类记录与它所属的
实验记录关联起来，一条记录可关联多条。

``method`` / ``instrument`` 是记录层的**测量方法 / 仪器**自由文本（b-585，可空）；
``photos`` 是记录层的**照片引用**（b-585），每项 ``{path, sha256}``：``path`` 是项目内
相对路径（照片复制进 ``assets/records/``），``sha256`` 是内容摘要。这三个字段**只在
通用记录层**，RNA 面板的记录形状不动。

长表列 ``group, series, value`` 与外部绘图工具的 ``series_long`` 形态对齐（b-554 Q7），
投影到外部工具时可直接对上；列不按指标分表。

本模块只放数据契约与纯函数，**不做落盘**（原则 1 判据④）；具体读写由
``adapters/storage/`` 的通道 provider 实现，分隔文本编解码在
``core/design/adapters/long_table.py``（原则 1 许可的 ``core/*/adapters`` 例外）。
"""

from __future__ import annotations

import math
import re
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, Iterable, Optional

from core.design.rich_text import rich_text_plain, sanitize_rich_html

#: 记录内容版本（与 manifest 同版本号）。
SCHEMA_VERSION = "1.0"

#: ``kind`` 闭集：元信息标签，不代表通道。
#: b-1109：LC50 录入迁入实验记录表单，新增 ``lc50``（记录内容 = 受试数 / 死亡数两块宽表
#: 展开后的 7 列长表）；旧的 ``kind=general`` + ``refs.records`` 关联记录仍可读、可分析。
#: b-1550：抗氧化酶活性（酶标仪导出文件导入 + 自动计算 BCA/MDA/SOD/GPx/CAT）。
RECORD_KINDS = ("general", "rna", "qpcr", "lc50", "antioxidant_enzyme")
DEFAULT_KIND = "general"

#: 数据长表的列（内部真源，按此顺序落盘）。
DATA_COLUMNS = ("group", "series", "value", "unit", "replicate", "sample", "note")

#: 必填列：键必须存在；``value`` 可为空（空值落成 ``None`` 以便识别）。
REQUIRED_DATA_COLUMNS = ("group", "series", "value")

#: 结构化引用可用的字段（只存 id / 自由字符串）。
REF_FIELDS = ("plates", "reagents", "entities", "samples")

#: 记录间关联字段（b-769 · R1）：值是**同一条通道里的记录 id**列表。语义与其它引用一致
#: ——只存引用不复制内容；与 ``raw`` 一样**给出且非空**时才出现在结果里，老记录不因缺它
#: 而变化、修订也不凭空多写该键。
#:
#: 数据层**不校验被引用的 id 是否存在**（与 ``plates`` / ``reagents`` 同口径）：存在性由
#: 写入场景决定，GUI 只列同实验的当前版本记录；悬空 id 在界面显示为「不在库中」并原样
#: 保留。也不禁止引用自身——那是「一条记录指向自己」的坏数据，但不影响读写。
#: b-1109：LC50 录入迁入记录表单后新记录不再写 ``refs.records``；该字段只为旧 LC50 记录
#: 兼容保留（读回 / 反查 ``linked_records`` / 修订沿用旧 refs）。
RECORD_REF_FIELD = "records"

#: 原始仪器文件引用字段（b-752）：值是**项目内相对路径**，不是 id。
#: 单独命名 ``raw`` 而不是塞进 ``samples``：它是「该记录来自哪个原始文件」的
#: 追溯键，语义与样本自由字符串不同；也便于读侧只认这一个字段。
RAW_REF_FIELD = "raw"

#: ``normalize_refs`` 接受的字段全集（``refs.raw`` / ``refs.records`` 可选；
#: 老记录没有它们照样合法）。
REF_FIELDS_KNOWN = REF_FIELDS + (RAW_REF_FIELD, RECORD_REF_FIELD)

#: 过程信息字段。
META_FIELDS = (
    "experiment",
    "kind",
    "date",
    #: b-1535 attempt-3：实验日期区间结束日（可选；date 为开始日；单日记录不落该键）。
    "date_end",
    "operator",
    "purpose",
    "summary",
    #: 观察时点（b-812）：整数天；慢性的「一篇记录 = 一个观察时点」。可选、可空，
    #: 老记录没有它照样合法。分析合并多篇记录时由宿主注入行内（见 ``sample``）。
    "timepoint",
    "notes",
    "method",
    "instrument",
    "photos",
    "refs",
    #: b-1535：记录页改版新增的可选文本（标题 + 四部分自由文本）；空值不落键，
    #: 旧记录无这些字段照样合法。
    "title",
    "objective_text",
    "materials_text",
    "results_text",
    "analysis_text",
)

#: b-1535：记录页四部分自由文本字段（可选，字符串）。
RECORD_TEXT_FIELDS = (
    "title",
    "objective_text",
    "materials_text",
    "results_text",
    "analysis_text",
)

#: 照片引用的字段（记录层）。
PHOTO_FIELDS = ("path", "sha256")

#: LC50 / probit 录入参数（b-1109 attempt-2）：可选顶层对象，仅 kind=lc50 记录写入。
#: 老记录 / 其他 kind 缺该键不受影响，读侧回落默认 10 / 0.5。
#: b-1604 F04：新增可选的 entry_mode（death / survival，仅录入口径，长表仍只存死亡数）
#: 与 controls（BC / VC 等剂量 0 对照，可序列化、UI 可编辑，**不进 probit**）。
LC50_FIELDS = ("log_base", "level", "entry_mode", "controls")
LC50_ENTRY_MODES = ("death", "survival")
LC50_CONTROL_FIELDS = ("label", "dose", "unit", "ntested", "nsurvival", "note")
DEFAULT_LC50_LOG_BASE = 10
DEFAULT_LC50_LEVEL = 0.5

#: 抗氧化酶活性检测参数（b-1550）：顶层可选 ``antioxidant`` 对象的 assay 闭集与字段。
#: 仅 kind=antioxidant_enzyme 记录写入；旧记录 / 其他 kind 缺该键仍合法。
ANTIOXIDANT_ASSAYS = ("BCA", "MDA", "SOD", "GPx", "CAT")
ANTIOXIDANT_FIELDS = (
    "assay",
    "reading_key",
    "params",
    "controls",
    "standard",
    "protein_record_id",
    "warnings",
    "source_block",
    # b-1554：多导入项（有序）；顶层旧字段保留为第一项镜像。
    "imports",
)
ANTIOXIDANT_STANDARD_FIELDS = (
    "concentrations",
    "responses",
    "slope",
    "intercept",
    "r_squared",
)
#: b-1554：antioxidant.imports 单项字段闭集与孔状态闭集。
ANTIOXIDANT_IMPORT_FIELDS = (
    "name",
    "file",
    "plate",
    "assay",
    "reading_key",
    "block",
    "source_block",
    "params",
    "control_groups",
    "standard_concentrations",
    "standard",
    "controls",
    "results",
    "warnings",
    "qc",
    "wells",
    "well_activities",
    "protein_record_id",
)
ANTIOXIDANT_WELL_STATUSES = (
    "sample",
    "sc",
    "blank",
    "unmatched",
    "unmapped",
    "missing",
)

#: 数据禁用标记（b-880）：记录级 ``exclusions`` 数组的元素字段。
#:
#: 语义坐标**只用落盘长表的 （表号, 组, 指标, 重复）**——绝不用网格序号
#: （``row:col:sub``）。网格序号会随形状切换 / 删行删列漂移，用它持久化会让禁用
#: 标记命中另一格、均值 / SD 静默算错（b-879 审核 failed[0]）。长表里一个格子
#: 对应一行 ``(group, series, replicate)``，三种网格形状都映射到这同一组语义坐标：
#:
#: - 列表（``list``）：``group``=列标题、``series``=整表指标名、``replicate``=行序+1；
#: - XY / 分组：``group``=行标题、``series``=列标题、``replicate``=子列序+1。
#:
#: ``sub`` 不必单独存：列表里恒为 0，XY / 分组里等于 ``replicate-1``，已被
#: ``replicate`` 覆盖。`series` 在列表里可能为空（旧记录未填指标名），匹配时按
#: 表号 + 组 + 重复即可（见 ``adapters/ui/server.py`` 的剔除逻辑）。
EXCLUSION_FIELDS = (
    "table",
    "group",
    "series",
    "replicate",
    "ordinal",
    "reason",
    "disabled_at",
)


def _optional_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_date(value: Any) -> Optional[str]:
    """日期归一到 ``YYYY-MM-DD``；空值为 ``None``。

    格式契约见 ``contracts/experiment.record.schema.json`` 的 ``date.pattern``
    ``^\\d{4}-\\d{2}-\\d{2}$``〔事实〕。这里用 ``strptime`` 比 pattern 更严：
    同时拒绝 ``2026-13-45`` 这类形状合法但日期不存在的值；输出经 ``isoformat``
    归一，写进 record.json 的永远是两位月日的 ISO 文本。
    """
    text = _optional_text(value)
    if text is None:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ValueError(f"date 需要 YYYY-MM-DD：{text!r}") from None


def normalize_kind(kind: Any) -> str:
    """把 ``kind`` 归一到闭集；空值取默认 ``general``。"""
    value = _optional_text(kind) or DEFAULT_KIND
    if value not in RECORD_KINDS:
        raise ValueError(
            f"未知实验记录 kind：{value!r}；可用：{', '.join(RECORD_KINDS)}"
        )
    return value


def normalize_raw_refs(values: Any) -> list[str]:
    """把 ``refs.raw`` 归一成**项目内相对路径**列表；空值为空数组。

    合法形态：``assets/raw/<实验id>/<原名>.xls`` 这类以 ``/`` 分隔、相对项目根的路径。
    拒绝绝对路径（``/...`` / ``C:/...``）、``..`` 与反斜杠——这三类都可能指向项目外
    或在不同平台产生歧义。老记录没有 ``raw`` 字段时调用方传 ``None``，得到空数组。
    """
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        raise ValueError("refs.raw 必须是数组")
    cleaned: list[str] = []
    for index, item in enumerate(values, start=1):
        text = _optional_text(item)
        if text is None:
            continue
        if "\\" in text:
            raise ValueError(
                f"refs.raw[{index}] 必须是项目内相对路径（用 /，不能含反斜杠）：{text!r}"
            )
        pure = PurePosixPath(text)
        drive = len(text) > 1 and text[1] == ":"
        if pure.is_absolute() or drive or ".." in pure.parts:
            raise ValueError(
                f"refs.raw[{index}] 必须是项目内相对路径（不能绝对、不能含 ..）：{text!r}"
            )
        cleaned.append(text)
    return cleaned


def normalize_refs(refs: Any) -> dict[str, list[str]]:
    """把 ``refs`` 归一成字符串列表；未知字段报错。

    既有四类字段（``plates`` / ``reagents`` / ``entities`` / ``samples``）的校验语义
    不变；``raw``（b-752）在**给出且非空**时才出现在结果里，老记录不因缺它而变化。
    """
    if refs is None:
        refs = {}
    if not isinstance(refs, dict):
        raise ValueError("refs 必须是对象")
    unknown = sorted(set(refs) - set(REF_FIELDS_KNOWN))
    if unknown:
        raise ValueError(
            f"refs 含未知字段：{', '.join(unknown)}；可用：{', '.join(REF_FIELDS_KNOWN)}"
        )
    normalized: dict[str, list[str]] = {}
    for field in REF_FIELDS:
        raw = refs.get(field) or []
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, (list, tuple)):
            raise ValueError(f"refs.{field} 必须是数组")
        cleaned: list[str] = []
        for item in raw:
            text = _optional_text(item)
            if text is not None:
                cleaned.append(text)
        normalized[field] = cleaned
    raw_values = normalize_raw_refs(refs.get(RAW_REF_FIELD))
    if raw_values:
        normalized[RAW_REF_FIELD] = raw_values
    record_values = _normalize_id_list(refs.get(RECORD_REF_FIELD), RECORD_REF_FIELD)
    if record_values:
        normalized[RECORD_REF_FIELD] = record_values
    return normalized


def _normalize_id_list(values: Any, field: str) -> list[str]:
    """把 ``refs.<field>`` 归一成非空字符串列表（``records`` 用；b-769）。"""
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"refs.{field} 必须是数组")
    cleaned: list[str] = []
    for item in values:
        text = _optional_text(item)
        if text is not None:
            cleaned.append(text)
    return cleaned


def normalize_experiment(value: Any) -> str:
    """所属实验的 ``exp_id``：**必填**，空值报可读错误（b-583）。"""
    text = _optional_text(value)
    if text is None:
        raise ValueError("experiment 必填：请给出所属实验的 exp_id")
    return text


_SHA256_RE = re.compile(r"[0-9a-f]{64}")


def normalize_photos(photos: Any) -> list[dict[str, str]]:
    """把 ``photos`` 归一成 ``[{path, sha256}]``；空值为空数组。

    ``path`` 必须是项目内相对路径字符串，``sha256`` 必须是 64 位小写十六进制。
    """
    if photos is None:
        return []
    if not isinstance(photos, (list, tuple)):
        raise ValueError("photos 必须是数组")
    normalized: list[dict[str, str]] = []
    for index, item in enumerate(photos, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"photos[{index}] 必须是对象")
        unknown = sorted(set(item) - set(PHOTO_FIELDS))
        if unknown:
            raise ValueError(
                f"photos[{index}] 含未知字段：{', '.join(unknown)}；可用：{', '.join(PHOTO_FIELDS)}"
            )
        path = _optional_text(item.get("path"))
        if path is None:
            raise ValueError(f"photos[{index}].path 不能为空")
        digest = _optional_text(item.get("sha256"))
        if digest is None or not _SHA256_RE.fullmatch(digest):
            raise ValueError(f"photos[{index}].sha256 需要 64 位小写十六进制")
        normalized.append({"path": path, "sha256": digest})
    return normalized


def normalize_timepoint(value: Any) -> Optional[int]:
    """观察时点（b-812）：非负整数天；空值为 ``None``。

    慢性的「一篇记录 = 一个观察时点」，所以它是**记录级**字段而不是长表列
    （长表加列会破坏既有 ``data.csv`` 的逐字表头）。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("timepoint 必须是整数天")
    try:
        day = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"timepoint 必须是整数天：{value!r}") from None
    if day < 0:
        raise ValueError(f"timepoint 必须是非负整数天：{value!r}")
    return day


def normalize_exclusions(values: Any) -> list[dict[str, Any]]:
    """把记录级数据禁用标记归一成 ``[{table, group, series, replicate, reason, disabled_at}]``。

    ``None`` / 缺省 → 空数组（**老记录没有该字段照样合法**，不报错、不重写）。
    每项必须有 ``table``（正整数）与 ``group``（非空）；``series`` / ``replicate`` /
    ``reason`` / ``disabled_at`` 归一成字符串（可空）；``ordinal`` 是**同名格序号**
    （b-883，1 起，缺省 1）——重复组名 / 指标名时用它唯一定位，老记录缺它按第 1 个
    同名项处理。未知字段报错，避免拼写错误被静默吞掉。语义坐标的稳定性见 ``EXCLUSION_FIELDS`` 的说明。
    """
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ValueError("exclusions 必须是数组")
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(values, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"exclusions[{index}] 必须是对象")
        unknown = sorted(set(item) - set(EXCLUSION_FIELDS))
        if unknown:
            raise ValueError(
                f"exclusions[{index}] 含未知字段：{', '.join(unknown)}；"
                f"可用：{', '.join(EXCLUSION_FIELDS)}"
            )
        try:
            table = int(item.get("table") or 1)
        except (TypeError, ValueError):
            raise ValueError(f"exclusions[{index}].table 必须是表号：{item.get('table')!r}") from None
        if table < 1:
            raise ValueError(f"exclusions[{index}].table 必须是正整数：{table}")
        group = _optional_text(item.get("group"))
        if group is None:
            raise ValueError(f"exclusions[{index}].group 不能为空")
        raw_ordinal = item.get("ordinal")
        if raw_ordinal is None or (isinstance(raw_ordinal, str) and not raw_ordinal.strip()):
            ordinal = 1
        else:
            try:
                ordinal = int(raw_ordinal)
            except (TypeError, ValueError):
                raise ValueError(
                    f"exclusions[{index}].ordinal 必须是同名格序号：{raw_ordinal!r}"
                ) from None
        if ordinal < 1:
            raise ValueError(f"exclusions[{index}].ordinal 必须是正整数：{ordinal}")
        normalized.append(
            {
                "table": table,
                "group": group,
                "series": _optional_text(item.get("series")) or "",
                "replicate": _optional_text(item.get("replicate")) or "",
                "ordinal": ordinal,
                "reason": _optional_text(item.get("reason")) or "",
                "disabled_at": _optional_text(item.get("disabled_at")) or "",
            }
        )
    return normalized


def _normalize_lc50_number(number: float, raw: Any) -> int | float | str:
    if not math.isfinite(number) or number <= 1:
        raise ValueError(
            f"lc50.log_base 必须是大于 1 的数或 'e'：{raw!r}"
        )
    if number == 10:
        return 10
    if abs(number - math.e) < 1e-12:
        return "e"
    return int(number) if float(number).is_integer() else number


def _normalize_lc50_controls(value: Any) -> Optional[list[dict[str, Any]]]:
    """b-1604 F04：lc50.controls = 剂量 0 对照（BC / VC 等）列表。

    每项 ``{label, dose, unit, ntested, nsurvival, note}``：label 必填、dose 必须为 0、
    ntested / nsurvival 若给出须为非负整数且存活 ≤ 受试。只存记录与展示，不进 probit。
    """
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError("lc50.controls 必须是数组")
    if len(value) > 200:
        raise ValueError("lc50.controls 最多 200 行")
    out: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        prefix = f"lc50.controls[{index}]"
        if not isinstance(item, dict):
            raise ValueError(f"{prefix} 必须是对象")
        unknown = sorted(set(item) - set(LC50_CONTROL_FIELDS))
        if unknown:
            raise ValueError(
                f"{prefix} 含未知字段：{', '.join(unknown)}；可用：{', '.join(LC50_CONTROL_FIELDS)}"
            )
        label = _optional_text(item.get("label"))
        if label is None:
            raise ValueError(f"{prefix}.label 不能为空")
        raw_dose = item.get("dose", 0)
        if isinstance(raw_dose, bool):
            raise ValueError(f"{prefix}.dose 必须为 0（对照）")
        try:
            dose = float(raw_dose if raw_dose not in (None, "") else 0)
        except (TypeError, ValueError):
            raise ValueError(f"{prefix}.dose 必须为 0（对照）") from None
        if not math.isfinite(dose) or dose != 0:
            raise ValueError(f"{prefix}.dose 必须为 0（对照）")
        entry: dict[str, Any] = {"label": label, "dose": 0}
        for key in ("unit", "note"):
            text = _optional_text(item.get(key))
            if text is not None:
                entry[key] = text
        counts: dict[str, int | float] = {}
        for key in ("ntested", "nsurvival"):
            raw = item.get(key)
            if raw is None or raw == "":
                continue
            if isinstance(raw, bool):
                raise ValueError(f"{prefix}.{key} 必须是非负整数：{raw!r}")
            try:
                number = float(raw)
            except (TypeError, ValueError):
                raise ValueError(f"{prefix}.{key} 必须是非负整数：{raw!r}") from None
            if not math.isfinite(number) or number < 0 or not float(number).is_integer():
                raise ValueError(f"{prefix}.{key} 必须是非负整数：{raw!r}")
            counts[key] = int(number) if number.is_integer() else number
        if "ntested" in counts and "nsurvival" in counts and counts["nsurvival"] > counts["ntested"]:
            raise ValueError(f"{prefix} 存活数不能大于受试数")
        entry.update(counts)
        out.append(entry)
    return out


def normalize_lc50(value: Any) -> Optional[dict[str, Any]]:
    """把 LC50 / probit 录入参数归一成 ``{log_base, level}``；``None`` 返回 ``None``。

    b-1109 attempt-2：``log_base`` 接受大于 1 的数值（10 仍是 10；自然对数归一成
    ``'e'``）或等价字符串；``level`` 是 (0, 1) 之间的数。缺字段按默认 10 / 0.5
    补齐——仅当调用方给出 ``lc50`` 对象时才落键，老记录 / 其他 kind 不写该键。
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("lc50 必须是对象：{log_base, level}")
    unknown = sorted(set(value) - set(LC50_FIELDS))
    if unknown:
        raise ValueError(
            f"lc50 含未知字段：{', '.join(unknown)}；可用：{', '.join(LC50_FIELDS)}"
        )
    raw_log = value.get("log_base", DEFAULT_LC50_LOG_BASE)
    if isinstance(raw_log, str):
        text = raw_log.strip().lower()
        if text in ("e", "ln", "natural"):
            log_base: int | float | str = "e"
        else:
            try:
                log_base = _normalize_lc50_number(float(text), raw_log)
            except ValueError as exc:
                if "lc50.log_base" in str(exc):
                    raise
                raise ValueError(
                    f"lc50.log_base 必须是大于 1 的数或 'e'：{raw_log!r}"
                ) from None
    elif isinstance(raw_log, bool):
        raise ValueError(f"lc50.log_base 必须是大于 1 的数或 'e'：{raw_log!r}")
    else:
        try:
            log_base = _normalize_lc50_number(float(raw_log), raw_log)
        except (TypeError, ValueError) as exc:
            if "lc50.log_base" in str(exc):
                raise
            raise ValueError(
                f"lc50.log_base 必须是大于 1 的数或 'e'：{raw_log!r}"
            ) from None
    raw_level = value.get("level", DEFAULT_LC50_LEVEL)
    if isinstance(raw_level, bool):
        raise ValueError(f"lc50.level 必须是 0 到 1 之间的数：{raw_level!r}")
    try:
        level = float(raw_level)
    except (TypeError, ValueError):
        raise ValueError(f"lc50.level 必须是 0 到 1 之间的数：{raw_level!r}") from None
    if not (math.isfinite(level) and 0 < level < 1):
        raise ValueError(f"lc50.level 必须是 0 到 1 之间的数：{raw_level!r}")
    normalized: dict[str, Any] = {"log_base": log_base, "level": level}
    if "entry_mode" in value and value.get("entry_mode") not in (None, ""):
        mode = str(value.get("entry_mode")).strip().lower()
        if mode not in LC50_ENTRY_MODES:
            raise ValueError(
                f"lc50.entry_mode 只能是 {' / '.join(LC50_ENTRY_MODES)}：{value.get('entry_mode')!r}"
            )
        normalized["entry_mode"] = mode
    if "controls" in value:
        controls = _normalize_lc50_controls(value.get("controls"))
        if controls is not None:
            normalized["controls"] = controls
    return normalized


_ANTIOXIDANT_NUMBER_MAP = ("params", "controls")


def _normalize_antioxidant_numbers(
    value: Any, field: str, *, prefix: str = "antioxidant"
) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{prefix}.{field} 必须是对象（键 → 数字）")
    normalized: dict[str, float] = {}
    for key, raw in value.items():
        name = _optional_text(key)
        if name is None:
            raise ValueError(f"{prefix}.{field} 的键不能为空")
        if isinstance(raw, bool):
            raise ValueError(f"{prefix}.{field}.{name} 必须是数字：{raw!r}")
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise ValueError(
                f"{prefix}.{field}.{name} 必须是数字：{raw!r}"
            ) from None
        if not math.isfinite(number):
            raise ValueError(f"{prefix}.{field}.{name} 必须是有限数字：{raw!r}")
        normalized[name] = number
    return normalized


def _normalize_antioxidant_string_map(
    value: Any, field: str, *, prefix: str = "antioxidant"
) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{prefix}.{field} 必须是对象（键 → 文本）")
    normalized: dict[str, str] = {}
    for key, raw in value.items():
        name = _optional_text(key)
        if name is None:
            raise ValueError(f"{prefix}.{field} 的键不能为空")
        text = _optional_text(raw)
        if text is None:
            raise ValueError(f"{prefix}.{field}.{name} 必须是非空文本：{raw!r}")
        normalized[name] = text
    return normalized


def _normalize_antioxidant_warnings(
    value: Any, *, prefix: str = "antioxidant"
) -> list[str]:
    raw = value
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{prefix}.warnings 必须是字符串数组")
    return [text for item in raw if (text := _optional_text(item)) is not None]


def _normalize_antioxidant_standard(
    value: Any, *, prefix: str = "antioxidant"
) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{prefix}.standard 必须是对象")
    unknown = sorted(set(value) - set(ANTIOXIDANT_STANDARD_FIELDS))
    if unknown:
        raise ValueError(
            f"{prefix}.standard 含未知字段：{', '.join(unknown)}；"
            f"可用：{', '.join(ANTIOXIDANT_STANDARD_FIELDS)}"
        )
    normalized: dict[str, Any] = {}
    for key in ("concentrations", "responses"):
        if key not in value or value.get(key) is None:
            continue
        raw_list = value.get(key)
        if not isinstance(raw_list, (list, tuple)):
            raise ValueError(f"{prefix}.standard.{key} 必须是数字数组")
        numbers: list[float] = []
        for item in raw_list:
            if isinstance(item, bool):
                raise ValueError(f"{prefix}.standard.{key} 含非数字：{item!r}")
            try:
                number = float(item)
            except (TypeError, ValueError):
                raise ValueError(
                    f"{prefix}.standard.{key} 含非数字：{item!r}"
                ) from None
            if not math.isfinite(number):
                raise ValueError(f"{prefix}.standard.{key} 含非有限数字：{item!r}")
            numbers.append(number)
        normalized[key] = numbers
    for key in ("slope", "intercept", "r_squared"):
        if key not in value or value.get(key) is None:
            continue
        raw = value.get(key)
        if isinstance(raw, bool):
            raise ValueError(f"{prefix}.standard.{key} 必须是数字：{raw!r}")
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{prefix}.standard.{key} 必须是数字：{raw!r}") from None
        if not math.isfinite(number):
            raise ValueError(f"{prefix}.standard.{key} 必须是有限数字：{raw!r}")
        normalized[key] = number
    return normalized


def _normalize_antioxidant_results(
    value: Any, *, prefix: str = "antioxidant"
) -> dict[str, dict[str, Any]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{prefix}.results 必须是对象（组名 → 结果）")
    normalized: dict[str, dict[str, Any]] = {}
    for label, raw in value.items():
        name = _optional_text(label)
        if name is None:
            raise ValueError(f"{prefix}.results 的组名不能为空")
        if not isinstance(raw, dict):
            raise ValueError(f"{prefix}.results.{name} 必须是对象")
        unknown = sorted(set(raw) - {"value", "unit", "warnings"})
        if unknown:
            raise ValueError(
                f"{prefix}.results.{name} 含未知字段：{', '.join(unknown)}"
            )
        if "value" not in raw or raw.get("value") is None:
            raise ValueError(f"{prefix}.results.{name}.value 必填")
        raw_value = raw.get("value")
        if isinstance(raw_value, bool):
            raise ValueError(f"{prefix}.results.{name}.value 必须是数字：{raw_value!r}")
        try:
            number = float(raw_value)
        except (TypeError, ValueError):
            raise ValueError(
                f"{prefix}.results.{name}.value 必须是数字：{raw_value!r}"
            ) from None
        if not math.isfinite(number):
            raise ValueError(
                f"{prefix}.results.{name}.value 必须是有限数字：{raw_value!r}"
            )
        entry: dict[str, Any] = {"value": number}
        unit = _optional_text(raw.get("unit"))
        if unit is not None:
            entry["unit"] = unit
        if raw.get("warnings") is not None or "warnings" in raw:
            entry["warnings"] = _normalize_antioxidant_warnings(
                raw.get("warnings"), prefix=f"{prefix}.results.{name}"
            )
        normalized[name] = entry
    return normalized


def _normalize_antioxidant_qc(
    value: Any, *, prefix: str = "antioxidant"
) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{prefix}.qc 必须是对象")
    unknown = sorted(
        set(value) - {"matched", "unmatched", "unmapped", "missing_in_result"}
    )
    if unknown:
        raise ValueError(f"{prefix}.qc 含未知字段：{', '.join(unknown)}")
    normalized: dict[str, Any] = {}
    if value.get("matched") is not None:
        raw = value.get("matched")
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
            raise ValueError(f"{prefix}.qc.matched 必须是非负整数：{raw!r}")
        normalized["matched"] = raw
    for key in ("unmatched", "unmapped", "missing_in_result"):
        if value.get(key) is None:
            continue
        raw = value.get(key)
        if not isinstance(raw, (list, tuple)):
            raise ValueError(f"{prefix}.qc.{key} 必须是字符串数组")
        normalized[key] = [
            text for item in raw if (text := _optional_text(item)) is not None
        ]
    return normalized


def _normalize_antioxidant_wells(
    value: Any, *, prefix: str = "antioxidant"
) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{prefix}.wells 必须是对象（孔名 → 状态）")
    normalized: dict[str, str] = {}
    for key, raw in value.items():
        well = _optional_text(key)
        if well is None:
            raise ValueError(f"{prefix}.wells 的孔名不能为空")
        status = _optional_text(raw)
        if status not in ANTIOXIDANT_WELL_STATUSES:
            raise ValueError(
                f"{prefix}.wells.{well} 必须是 "
                f"{'/'.join(ANTIOXIDANT_WELL_STATUSES)} 之一：{raw!r}"
            )
        normalized[well] = status
    return normalized


def normalize_antioxidant_import(
    value: Any, index: int = 1, *, prefix: Optional[str] = None
) -> dict[str, Any]:
    """校验并归一一个导入项（b-1554）；保持字段原样、不重排数组。"""
    where = prefix or f"antioxidant.imports[{index}]"
    if not isinstance(value, dict):
        raise ValueError(f"{where} 必须是对象")
    unknown = sorted(set(value) - set(ANTIOXIDANT_IMPORT_FIELDS))
    if unknown:
        raise ValueError(
            f"{where} 含未知字段：{', '.join(unknown)}；"
            f"可用：{', '.join(ANTIOXIDANT_IMPORT_FIELDS)}"
        )
    assay_text = _optional_text(value.get("assay"))
    if assay_text is None:
        raise ValueError(f"{where}.assay 必填")
    assay = next(
        (name for name in ANTIOXIDANT_ASSAYS if name.lower() == assay_text.lower()),
        None,
    )
    if assay is None:
        raise ValueError(
            f"{where}.assay 未知：{assay_text!r}；可用：{', '.join(ANTIOXIDANT_ASSAYS)}"
        )
    plate = _optional_text(value.get("plate"))
    if plate is None:
        raise ValueError(f"{where}.plate 必填")
    normalized: dict[str, Any] = {"assay": assay, "plate": plate}
    for key in ("name", "file", "reading_key", "block", "source_block"):
        text = _optional_text(value.get(key))
        if text is not None:
            normalized[key] = text
    for field in ("params", "controls", "standard_concentrations", "well_activities"):
        numbers = _normalize_antioxidant_numbers(
            value.get(field), field, prefix=where
        )
        if numbers:
            normalized[field] = numbers
    control_groups = _normalize_antioxidant_string_map(
        value.get("control_groups"), "control_groups", prefix=where
    )
    if control_groups:
        normalized["control_groups"] = control_groups
    standard = _normalize_antioxidant_standard(value.get("standard"), prefix=where)
    if standard:
        normalized["standard"] = standard
    results = _normalize_antioxidant_results(value.get("results"), prefix=where)
    if results:
        normalized["results"] = results
    if "protein_record_id" in value:
        normalized["protein_record_id"] = _optional_text(value.get("protein_record_id"))
    if value.get("warnings") is not None:
        normalized["warnings"] = _normalize_antioxidant_warnings(
            value.get("warnings"), prefix=where
        )
    qc = _normalize_antioxidant_qc(value.get("qc"), prefix=where)
    if qc:
        normalized["qc"] = qc
    wells = _normalize_antioxidant_wells(value.get("wells"), prefix=where)
    if wells:
        normalized["wells"] = wells
    return normalized


def normalize_antioxidant_imports(value: Any) -> list[dict[str, Any]]:
    """归一 ``antioxidant.imports``：至少 1 项、顺序保留、导入名称唯一。"""
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError("antioxidant.imports 必填且至少 1 项")
    items = [
        normalize_antioxidant_import(item, index=index)
        for index, item in enumerate(value, start=1)
    ]
    seen: set[str] = set()
    for item in items:
        name = item.get("name")
        if name is None:
            continue
        if name in seen:
            raise ValueError(f"antioxidant.imports 名称重复：{name}")
        seen.add(name)
    return items


def normalize_antioxidant(value: Any) -> Optional[dict[str, Any]]:
    """把抗氧化酶活性对象归一成 ``{assay, reading_key?, params?, ...}``；``None`` 返回 ``None``。

    b-1550：``assay`` 必填且在 ``ANTIOXIDANT_ASSAYS`` 内；``params`` / ``controls`` 是
    数字映射；``standard`` 是标曲摘要；``warnings`` 是字符串数组。其余可选字段缺省
    不落键（旧记录 / 其他 kind 不写该键）。
    b-1554：可含有序 ``imports[]``（每项完整导入）；顶层旧字段保留为第一项镜像，
    同时给顶层 assay 与 imports 时要求一致。旧单对象输入输出形状不变。
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("antioxidant 必须是对象：{assay, ...}")
    unknown = sorted(set(value) - set(ANTIOXIDANT_FIELDS))
    if unknown:
        raise ValueError(
            f"antioxidant 含未知字段：{', '.join(unknown)}；"
            f"可用：{', '.join(ANTIOXIDANT_FIELDS)}"
        )
    imports: Optional[list[dict[str, Any]]] = None
    if "imports" in value and value.get("imports") is not None:
        imports = normalize_antioxidant_imports(value.get("imports"))
    assay_text = _optional_text(value.get("assay"))
    if assay_text is None:
        if imports is None:
            raise ValueError("antioxidant.assay 必填")
        assay = imports[0]["assay"]
    else:
        assay = next(
            (name for name in ANTIOXIDANT_ASSAYS if name.lower() == assay_text.lower()),
            None,
        )
        if assay is None:
            raise ValueError(
                f"antioxidant.assay 未知：{assay_text!r}；可用：{', '.join(ANTIOXIDANT_ASSAYS)}"
            )
        if imports is not None and imports[0]["assay"] != assay:
            raise ValueError(
                f"antioxidant.assay（{assay}）与 imports[0].assay"
                f"（{imports[0]['assay']}）不一致"
            )
    source = imports[0] if imports else {}
    normalized: dict[str, Any] = {"assay": assay}
    if "reading_key" in value:
        reading_key = _optional_text(value.get("reading_key"))
    elif imports:
        reading_key = _optional_text(source.get("reading_key"))
    else:
        reading_key = None
    if reading_key is not None:
        normalized["reading_key"] = reading_key
    for field in _ANTIOXIDANT_NUMBER_MAP:
        if field in value:
            numbers = _normalize_antioxidant_numbers(value.get(field), field)
        elif imports:
            numbers = dict(source.get(field) or {})
        else:
            numbers = {}
        if numbers:
            normalized[field] = numbers
    if "standard" in value:
        standard = _normalize_antioxidant_standard(value.get("standard"))
    elif imports:
        standard = _normalize_antioxidant_standard(source.get("standard"))
    else:
        standard = {}
    if standard:
        normalized["standard"] = standard
    if "protein_record_id" in value:
        protein_id = _optional_text(value.get("protein_record_id"))
        normalized["protein_record_id"] = protein_id
    elif imports and "protein_record_id" in source:
        normalized["protein_record_id"] = source.get("protein_record_id")
    if value.get("warnings") is not None:
        normalized["warnings"] = _normalize_antioxidant_warnings(value.get("warnings"))
    elif imports and "warnings" in source:
        normalized["warnings"] = list(source.get("warnings") or [])
    if "source_block" in value:
        source_block = _optional_text(value.get("source_block"))
    elif imports:
        source_block = _optional_text(source.get("source_block"))
    else:
        source_block = None
    if source_block is not None:
        normalized["source_block"] = source_block
    if imports is not None:
        normalized["imports"] = imports
    return normalized


def normalize_meta(
    *,
    experiment: Any = None,
    kind: Any = None,
    date: Any = None,
    date_end: Any = None,
    operator: Any = None,
    purpose: Any = None,
    summary: Any = None,
    timepoint: Any = None,
    notes: Any = None,
    method: Any = None,
    instrument: Any = None,
    photos: Any = None,
    refs: Any = None,
    lc50: Any = None,
    antioxidant: Any = None,
    title: Any = None,
    objective_text: Any = None,
    materials_text: Any = None,
    results_text: Any = None,
    analysis_text: Any = None,
) -> dict[str, Any]:
    """把过程信息归一成固定字段的对象。

    b-1535 attempt-2：四部分自由文本是富文本正文，落盘前做白名单消毒防 XSS；
    ``purpose`` 仍是纯文本字段，旧记录 / 列表 / 搜索兼容——未显式给出时从
    实验目的正文的纯文本派生。
    """
    rich_objective = sanitize_rich_html(objective_text)
    rich_materials = sanitize_rich_html(materials_text)
    rich_results = sanitize_rich_html(results_text)
    rich_analysis = sanitize_rich_html(analysis_text)
    plain_purpose = _optional_text(purpose)
    if plain_purpose is None and rich_objective:
        derived = rich_text_plain(rich_objective)
        plain_purpose = derived or None
    date_value = normalize_date(date)
    date_end_value = normalize_date(date_end)
    if date_end_value is not None:
        if date_value is None:
            raise ValueError("date_end 需要同时给出 date 开始日")
        if date_end_value < date_value:
            raise ValueError(
                f"date_end 不能早于 date：{date_end_value} < {date_value}"
            )
    return {
        "experiment": normalize_experiment(experiment),
        "kind": normalize_kind(kind),
        "date": date_value,
        "date_end": date_end_value,
        "operator": _optional_text(operator),
        "purpose": plain_purpose,
        "summary": _optional_text(summary),
        "timepoint": normalize_timepoint(timepoint),
        "notes": _optional_text(notes),
        "method": _optional_text(method),
        "instrument": _optional_text(instrument),
        "photos": normalize_photos(photos),
        "refs": normalize_refs(refs),
        "lc50": normalize_lc50(lc50),
        "antioxidant": normalize_antioxidant(antioxidant),
        "title": _optional_text(title),
        "objective_text": rich_objective,
        "materials_text": rich_materials,
        "results_text": rich_results,
        "analysis_text": rich_analysis,
    }


def _parse_value(value: Any, line_no: int) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"第 {line_no} 行 value 不能是布尔值")
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text == "":
        return None
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"第 {line_no} 行 value 不是数字：{text!r}") from None


def normalize_row(row: Any, line_no: int) -> dict[str, Any]:
    """校验并归一一行长表数据。"""
    if not isinstance(row, dict):
        raise ValueError(f"第 {line_no} 行不是对象")
    unknown = sorted(set(row) - set(DATA_COLUMNS))
    if unknown:
        raise ValueError(
            f"第 {line_no} 行含未知列：{', '.join(unknown)}；可用：{', '.join(DATA_COLUMNS)}"
        )
    missing = [col for col in REQUIRED_DATA_COLUMNS if col not in row]
    if missing:
        raise ValueError(
            f"第 {line_no} 行缺必填列：{', '.join(missing)}；"
            f"必填：{', '.join(REQUIRED_DATA_COLUMNS)}"
        )
    group = _optional_text(row.get("group"))
    series = _optional_text(row.get("series"))
    if group is None:
        raise ValueError(f"第 {line_no} 行 group 不能为空")
    if series is None:
        raise ValueError(f"第 {line_no} 行 series 不能为空")
    normalized: dict[str, Any] = {
        "group": group,
        "series": series,
        "value": _parse_value(row.get("value"), line_no),
    }
    for column in ("unit", "replicate", "sample", "note"):
        normalized[column] = _optional_text(row.get(column))
    return {column: normalized[column] for column in DATA_COLUMNS}


def normalize_rows(rows: Optional[Iterable[Any]]) -> list[dict[str, Any]]:
    """校验整张长表，返回按写入顺序排列的行。"""
    if rows is None:
        return []
    if not isinstance(rows, (list, tuple)):
        raise ValueError("rows 必须是数组")
    return [normalize_row(row, index + 1) for index, row in enumerate(rows)]


def describe_rows(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """长表描述（只描述表本身，不含落盘文件名——文件名由 provider 组装）。"""
    series: list[str] = []
    seen: set[str] = set()
    row_count = 0
    for row in rows:
        row_count += 1
        name = row["series"]
        if name not in seen:
            seen.add(name)
            series.append(name)
    return {"columns": list(DATA_COLUMNS), "rows": row_count, "series": series}


__all__ = [
    "SCHEMA_VERSION",
    "RECORD_KINDS",
    "DEFAULT_KIND",
    "DATA_COLUMNS",
    "REQUIRED_DATA_COLUMNS",
    "REF_FIELDS",
    "RAW_REF_FIELD",
    "RECORD_REF_FIELD",
    "REF_FIELDS_KNOWN",
    "PHOTO_FIELDS",
    "LC50_FIELDS",
    "LC50_ENTRY_MODES",
    "LC50_CONTROL_FIELDS",
    "DEFAULT_LC50_LOG_BASE",
    "DEFAULT_LC50_LEVEL",
    "normalize_lc50",
    "ANTIOXIDANT_ASSAYS",
    "ANTIOXIDANT_FIELDS",
    "ANTIOXIDANT_STANDARD_FIELDS",
    "ANTIOXIDANT_IMPORT_FIELDS",
    "ANTIOXIDANT_WELL_STATUSES",
    "normalize_antioxidant",
    "normalize_antioxidant_import",
    "normalize_antioxidant_imports",
    "EXCLUSION_FIELDS",
    "META_FIELDS",
    "RECORD_TEXT_FIELDS",
    "normalize_date",
    "normalize_experiment",
    "normalize_kind",
    "normalize_timepoint",
    "normalize_photos",
    "normalize_exclusions",
    "normalize_refs",
    "normalize_raw_refs",
    "normalize_meta",
    "normalize_row",
    "normalize_rows",
    "describe_rows",
]
