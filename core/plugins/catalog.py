"""插件可声明的注册表分类表（b-532 / P6a，**单一数据源**）。

用户 2026-12-05 拍板：「先要区分开哪些是底层 UI 和基础部件；把内置做成插件只是
为了让接口统一，没有第二套实现，而内置不需要做进插件目录」。本表就是那条判据的
落地：插件 manifest 的 ``provides[].registry`` 只允许指向 ``extension_point``，
``base_component`` / ``host_ui`` 一律拒绝。

三类：

- ``extension_point``：插件可声明、可 ``replace`` 的扩展位。加一项 =
  写一个描述符 / 实现并调用对应 ``register_*(..., replace=True)``；
- ``base_component``：基础部件。替换它们等于换掉软件的落盘语义 / 启动语义，
  不是「加能力」，不给插件；
- ``host_ui``：底层 UI。DOM 骨架与挂载点属于宿主，插件只能往里画，不能替换宿主。

每行都带一句**代码事实**依据（谁在用、替换它会改变什么），不是按名字猜。
前端 4 套（view / command / slot / context_menu）在 P6b / P7b 改 ``adapters/ui/web/**``；
本表登记分类与契约，manifest 校验器据此放行插件声明。
"""

from __future__ import annotations

from dataclasses import dataclass

EXTENSION_POINT = "extension_point"
BASE_COMPONENT = "base_component"
HOST_UI = "host_ui"

KINDS = (EXTENSION_POINT, BASE_COMPONENT, HOST_UI)


@dataclass(frozen=True)
class RegistryInfo:
    """一条注册表条目。``surface``：``backend`` / ``frontend`` / ``host``。"""

    name: str
    kind: str
    surface: str
    evidence: str


#: 20 套注册表 + 1 个挂载点声明（``declareSlotHost``；它本身不是注册表，
#: 但插件若要「造新宿主」必须经过它，所以同表管理）。
REGISTRIES: dict[str, RegistryInfo] = {
    # ---- 扩展点：后端（11 套） --------------------------------------------
    "assay": RegistryInfo(
        "assay", EXTENSION_POINT, "backend",
        "core/design/assay_registry.py:register_assay；compute_count 每次 get_assay() 读它，"
        "加/换一项即改计数、试剂计划与 toxlib assay list。",
    ),
    "experiment_type": RegistryInfo(
        "experiment_type", EXTENSION_POINT, "backend",
        "core/design/experiment_types/__init__.py:register；purposes() / get_type() / "
        "/api/experiment-types 都读 REGISTRY，加目的即多一条实验路由。",
    ),
    "calculator": RegistryInfo(
        "calculator", EXTENSION_POINT, "backend",
        "core/calculators/registry.py:register_calculator；experiment_types.resolve_calculator "
        "是 calculator_ref 的唯一解析入口，换实现即换计算口径。",
    ),
    "exporter": RegistryInfo(
        "exporter", EXTENSION_POINT, "backend",
        "core/calculators/plate/adapters/registry.py:register_exporter；"
        "server._handle_export 按格式名查表出字节，加一种导出格式不需要改分发。",
    ),
    "koc_method": RegistryInfo(
        "koc_method", EXTENSION_POINT, "backend",
        "core/calculators/exposure.py:register_koc_method；estimate_koc 按 formula_id 取"
        "经验式，加一条 logKoc 公式即多一个可选方法。",
    ),
    "run_artifact": RegistryInfo(
        "run_artifact", EXTENSION_POINT, "backend",
        "core/design/run_outputs.py:register_run_artifact；发布 run 时按 kind 取文件名 / "
        "MIME / 编码，加一种产物不需要改 run_record 分支。",
    ),
    "record_channel": RegistryInfo(
        "record_channel", EXTENSION_POINT, "backend",
        "core/design/record_channels.py:register_record_channel；P2d 明确是为后续实验记录 / "
        "RNA 提取记录留的形状，写/读/列三件事由通道自己实现。",
    ),
    "doi_checker": RegistryInfo(
        "doi_checker", EXTENSION_POINT, "backend",
        "core/design/environment.py:register_doi_checker；get_doi_checker 是 DOI 存在性"
        "校验的唯一取用入口，可换成离线缓存源。",
    ),
    "external_tool": RegistryInfo(
        "external_tool", EXTENSION_POINT, "backend",
        "core/design/external_call.py:register_external_tool；宿主按 key 取插件的 "
        "build_request(subject, workdir) → ExternalCallRequest，再交给 "
        "adapters/external/runner.py 起进程；加一个外部工具不改分发。"
        "插件声明它 = 提供「外部脚本执行能力」，阶段 2c 的冲突检测据此。",
    ),
    "analysis": RegistryInfo(
        "analysis", EXTENSION_POINT, "backend",
        "core/design/analysis.py:register_analysis；宿主按 key 取分析后端的 "
        "analyze(request) → AnalysisResult。与 calculator 不同：同一份 rows 可选多种分析，"
        "/api/analysis/run、GET /api/analysis/methods 与 toxlib analysis run 都读它；"
        "加一种检验 / 模型不改分发。",
    ),
    "figure_renderer": RegistryInfo(
        "figure_renderer", EXTENSION_POINT, "backend",
        "core/design/figure_renderer.py:register_figure_renderer；默认渲染器（key=default）"
        "包装 adapters/analysis/figure.py 的 5 个 render_*，分析后端经 "
        "get_figure_renderer() 取当前生效实现；插件用同 key + replace 声明顶替（如 toxfig），"
        "不改调用方即可换绘图后端。",
    ),
    # ---- 扩展点：前端（3 套） --------------------------------------------
    "command": RegistryInfo(
        "command", EXTENSION_POINT, "frontend",
        "adapters/ui/web/command_registry.mjs:registerCommand；元数据来自 commands.json，"
        "dispatchKey 按 action 找 handler，插件可加新命令。",
    ),
    "slot": RegistryInfo(
        "slot", EXTENSION_POINT, "frontend",
        "adapters/ui/web/slot_registry.mjs:registerSlot / registerRightPanelTab；"
        "宿主声明挂载点、插件往挂载点里画，加一个面板页签是扩展不是换宿主。",
    ),
    "context_menu": RegistryInfo(
        "context_menu", EXTENSION_POINT, "frontend",
        "adapters/ui/web/context_menu_registry.mjs:registerContextMenuItem；"
        "shell.showContextMenu 按节点 kind 取注册项，插件可加右键菜单项。",
    ),
    # ---- 基础部件（5 套） ------------------------------------------------
    "project_store": RegistryInfo(
        "project_store", BASE_COMPONENT, "backend",
        "core/design/ports.py:register_project_store；get_project_store 决定项目读写与锁，"
        "替换它等于换掉 dir_manifest 的落盘语义。",
    ),
    "project_initializer": RegistryInfo(
        "project_initializer", BASE_COMPONENT, "backend",
        "core/design/ports.py:register_project_initializer；init_project 建目录树并写 "
        "study.toxproj，替换它等于换掉新建项目的目录布局。",
    ),
    "compound_repository": RegistryInfo(
        "compound_repository", BASE_COMPONENT, "backend",
        "core/design/entity.py:register_compound_repository；实体库的分层查找 / 合并 / "
        "归档都走它，替换它等于换掉实体存储。",
    ),
    "reagent_repository": RegistryInfo(
        "reagent_repository", BASE_COMPONENT, "backend",
        "core/design/entity.py:register_reagent_repository；试剂库的分层查找与只写项目层"
        "都走它，替换它等于换掉试剂存储。",
    ),
    "baseline_repository": RegistryInfo(
        "baseline_repository", BASE_COMPONENT, "backend",
        "core/design/environment.py:register_baseline_repository；环境基准 append-only "
        "存储走它，替换它等于换掉基准落盘。",
    ),
    # ---- 底层 UI（2 条） -------------------------------------------------
    "view": RegistryInfo(
        "view", HOST_UI, "frontend",
        "adapters/ui/web/view_registry.mjs:registerView；内置 17 个视图的 DOM section 写在 "
        "index.html，视图模块搬走后 showView 只会 toggle 一个不存在的节点。",
    ),
    "declareSlotHost": RegistryInfo(
        "declareSlotHost", HOST_UI, "host",
        "adapters/ui/web/slot_registry.mjs:declareSlotHost；挂载点的位置与 static/refill "
        "类别是宿主事实，插件不该造新宿主，越权声明直接抛 UnknownSlotHost。",
    ),
}


def registry_kind(name: str) -> str | None:
    """``name`` 的分类；不在表里返回 ``None``。"""
    info = REGISTRIES.get(str(name))
    return info.kind if info else None


def is_extension_point(name: str) -> bool:
    return registry_kind(name) == EXTENSION_POINT


def registries_of_kind(kind: str) -> list[RegistryInfo]:
    if kind not in KINDS:
        raise ValueError(f"未知分类 {kind!r}；可选：{', '.join(KINDS)}")
    return [info for info in REGISTRIES.values() if info.kind == kind]


def describe_catalog() -> str:
    """人读的分类表（测试与排障用；每条一行 kind + 依据）。"""
    lines = ["| registry | kind | surface | 依据 |", "|---|---|---|---|"]
    for info in REGISTRIES.values():
        lines.append(f"| {info.name} | {info.kind} | {info.surface} | {info.evidence} |")
    return "\n".join(lines)


__all__ = [
    "EXTENSION_POINT",
    "BASE_COMPONENT",
    "HOST_UI",
    "KINDS",
    "RegistryInfo",
    "REGISTRIES",
    "registry_kind",
    "is_extension_point",
    "registries_of_kind",
    "describe_catalog",
]
