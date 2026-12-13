"""参考文档：``core/rules/*.yaml`` → 人读版汇总（D-36 / b-380）。

规则 YAML 是唯一数据源；本模块只做**读取与派生展示**，不做校验、不执行规则
（D-36：规则集只参照、不校验）。GUI 的「参考文档」视图与生成命令共用同一份
``build_reference``，避免界面与导出两份口径。

支持的 YAML 形状（宽松读取；作者按 ``01`` §4.2 的一条规则一文件组织）::

    id: arrive
    title: ARRIVE 2.0
    source: {doc: "ARRIVE 2.0", ref: "10.1371/journal.pbio.3000410"}
    description: 报告与设计质量
    sections:
      - title: 报告条目
        anchor: items
        items:
          - id: arrive_1
            message: 每组动物数 {n} 低于要求
            severity: blocker
            kind: judgement
            fix_hint: 补足或说明偏离理由
            source: {doc: "ARRIVE 2.0", item: 1}

YAML 解析走标准库子集解析器 ``adapters.miniyaml``（b-381）：不声明 PyYAML 依赖，
只支持 ``core/rules/README.md`` 列出的块映射 / 块序列 / 行内 ``{...}`` / 标量。

也接受顶层就是规则列表，或 ``rules: [...]`` 一个平铺列表的写法；缺 ``sections``
时整份文件成为一节。缺 ``id`` 时用文件名 stem。

生成命令（不传 ``--out`` 时只打印检查结果）::

    python -m adapters.reference --out <目录>
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from adapters import miniyaml
from adapters.json_safe import json_safe
from adapters.resource_paths import bundle_root

REPO_ROOT = bundle_root()
RULES_DIR = REPO_ROOT / "core" / "rules"
GENERATE_COMMAND = "python -m adapters.reference --out <目录>"

_SEVERITIES = ("blocker", "warning", "advice")
_KINDS = ("assertion", "judgement")
#: 规则适用范围枚举（b-400）；读侧不强制，CLI / 测试按此校验。
APPLICABILITIES = (
    "all",
    "animal_study",
    "aquatic_ecotox",
    "in_vitro",
    "in_vivo",
    "data_integrity",
    "method_validation",
)


def _slug(value: Any, fallback: str) -> str:
    raw = str(value or "").strip().lower()
    slug = re.sub(r"[^a-z0-9一-鿿]+", "-", raw).strip("-")
    return slug or fallback


def _unique(base: str, used: set[str]) -> str:
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{base}-{index}"
        index += 1
    used.add(candidate)
    return candidate


def _normalize_item(item: Any, index: int, anchor_prefix: str) -> dict[str, Any]:
    if isinstance(item, str):
        item = {"message": item}
    if not isinstance(item, dict):
        item = {"message": str(item)}
    severity = item.get("severity")
    if severity not in _SEVERITIES:
        severity = "advice"
    kind = item.get("kind")
    if kind not in _KINDS:
        kind = "judgement"
    message = str(item.get("message") or item.get("description") or item.get("text") or "").strip()
    verbatim_safe = item.get("verbatim_safe")
    if not isinstance(verbatim_safe, bool):
        verbatim_safe = None
    return {
        "id": str(item.get("id") or f"{anchor_prefix}-{index}"),
        "message": message,
        "description": str(item.get("description") or message).strip(),
        "spec": str(item.get("spec") or "").strip(),
        "applicability": str(item.get("applicability") or "").strip(),
        "rationale": str(item.get("rationale") or "").strip(),
        "check": str(item.get("check") or "").strip(),
        "clause_text": str(item.get("clause_text") or "").strip(),
        "verbatim_safe": verbatim_safe,
        "severity": severity,
        "kind": kind,
        "fix_hint": str(item.get("fix_hint") or "").strip(),
        "note": str(item.get("note") or "").strip(),
        "source": item.get("source"),
    }


def _normalize_sections(data: Any, stem: str) -> list[dict[str, Any]]:
    raw_sections: Any
    if isinstance(data, list):
        raw_sections = [{"title": "条目", "items": data}]
    elif isinstance(data, dict):
        raw_sections = data.get("sections")
        if not raw_sections and isinstance(data.get("rules"), list):
            raw_sections = [{"title": "条目", "items": data["rules"]}]
        if not raw_sections:
            items = data.get("items")
            if isinstance(items, list):
                raw_sections = [{"title": data.get("title") or "条目", "items": items}]
            elif data.get("message"):
                raw_sections = [{"title": data.get("title") or "条目", "items": [data]}]
    else:
        raw_sections = []
    used: set[str] = set()
    sections: list[dict[str, Any]] = []
    for section_index, section in enumerate(raw_sections or [], start=1):
        if isinstance(section, list):
            section = {"title": f"第 {section_index} 节", "items": section}
        if not isinstance(section, dict):
            continue
        title = str(section.get("title") or f"第 {section_index} 节")
        anchor = _unique(_slug(section.get("anchor") or title, f"{stem}-{section_index}"), used)
        items = section.get("items") or section.get("rules") or []
        sections.append(
            {
                "title": title,
                "anchor": anchor,
                "items": [
                    _normalize_item(item, index, anchor)
                    for index, item in enumerate(items, start=1)
                ],
            }
        )
    return sections


def _normalize_document(path: Path, data: Any) -> dict[str, Any]:
    stem = path.stem
    if isinstance(data, dict):
        doc_id = str(data.get("id") or stem)
        title = str(data.get("title") or doc_id)
        source = data.get("source")
        description = str(data.get("description") or "").strip()
    else:
        doc_id, title, source, description = stem, stem, None, ""
    return {
        "id": doc_id,
        "title": title,
        "file": path.name,
        "spec": str(data.get("spec") or "") if isinstance(data, dict) else "",
        "source": source,
        "description": description,
        "sections": _normalize_sections(data, doc_id),
    }


def load_documents(rules_dir: Path | str = RULES_DIR) -> list[dict[str, Any]]:
    """读取目录下全部 ``*.yaml`` / ``*.yml``；按文件名序，坏文件跳过并记 warning。"""
    directory = Path(rules_dir)
    if not directory.is_dir():
        return []
    documents: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.yaml")) + sorted(directory.glob("*.yml")):
        try:
            data = miniyaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data is None:
            continue
        documents.append(_normalize_document(path, data))
    return documents


def build_reference(rules_dir: Path | str = RULES_DIR) -> dict[str, Any]:
    """GUI 接口与生成命令共用的读侧结果。"""
    directory = Path(rules_dir)
    documents = load_documents(directory)
    missing_dir = not directory.is_dir()
    available = bool(documents)
    message = ""
    if missing_dir:
        message = "规则目录不存在；先建立 core/rules 并放入规则 YAML"
    elif not available:
        message = "core/rules 下没有可读的 .yaml 规则文件"
    return {
        "available": available,
        "rules_dir": str(directory),
        "documents": documents,
        "message": message,
        "command": GENERATE_COMMAND,
    }


def _source_text(source: Any) -> str:
    if not source:
        return ""
    if isinstance(source, str):
        return source
    if isinstance(source, dict):
        parts = [str(source.get("doc") or "")]
        for key in (
            "ref",
            "version",
            "status",
            "table",
            "section",
            "chapter",
            "criterion",
            "principle",
            "module",
            "score",
            "stage",
            "item",
        ):
            if source.get(key) is not None:
                parts.append(f"{key}={source[key]}")
        if source.get("synthesis"):
            parts.append("综合")
        return " · ".join(part for part in parts if part)
    return str(source)


def render_markdown(document: dict[str, Any]) -> str:
    """单份文档 → 人读版 Markdown（生成命令落盘用）。"""
    lines = [f"# {document.get('title') or document.get('id')}", ""]
    if document.get("description"):
        lines.extend([str(document["description"]), ""])
    if document.get("source"):
        lines.extend([f"- 来源：{_source_text(document['source'])}", ""])
    if document.get("spec"):
        lines.extend([f"- 规范：{document['spec']}", ""])
    for section in document.get("sections") or []:
        lines.extend([f"## {section['title']}", ""])
        for item in section.get("items") or []:
            lines.append(f"- **{item['id']}**（{item['severity']} / {item['kind']}）：{item['message']}")
            if item.get("applicability"):
                lines.append(f"  - 适用：{item['applicability']}")
            if item.get("rationale"):
                lines.append(f"  - 理由：{item['rationale']}")
            if item.get("check"):
                lines.append(f"  - 检查：{item['check']}")
            if item.get("clause_text"):
                lines.append(f"  - 原文：{item['clause_text']}")
            if item.get("fix_hint"):
                lines.append(f"  - 修复：{item['fix_hint']}")
            if item.get("note"):
                lines.append(f"  - 备注：{item['note']}")
            source = _source_text(item.get("source"))
            if source:
                lines.append(f"  - 出处：{source}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_documents(rules_dir: Path | str, out_dir: Path | str) -> dict[str, Any]:
    """把每份 YAML 派生成 ``<id>.md`` 并写一份 ``index.md``；返回写入清单。"""
    reference = build_reference(rules_dir)
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    index_lines = ["# 参考文档索引", ""]
    for document in reference["documents"]:
        filename = f"{_slug(document['id'], 'doc')}.md"
        (target / filename).write_text(render_markdown(document), encoding="utf-8")
        written.append(filename)
        index_lines.append(f"- [{document['title']}]({filename}) — {document.get('description') or ''}")
    (target / "index.md").write_text("\n".join(index_lines).rstrip() + "\n", encoding="utf-8")
    written.append("index.md")
    return {"written": written, "out": str(target), "available": reference["available"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 core/rules/*.yaml 生成为人读版汇总文档")
    parser.add_argument("--rules", default=str(RULES_DIR), help="规则 YAML 目录")
    parser.add_argument("--out", help="输出目录；不传则只检查并打印 JSON")
    args = parser.parse_args(argv)
    reference = build_reference(args.rules)
    if not args.out:
        printable = {
            "available": reference["available"],
            "message": reference["message"],
            "command": reference["command"],
            "documents": [
                {"id": doc["id"], "title": doc["title"], "file": doc["file"]}
                for doc in reference["documents"]
            ],
        }
        print(json.dumps(json_safe(printable), ensure_ascii=False, indent=2))
        return 0 if reference["available"] else 3
    result = write_documents(args.rules, args.out)
    print(json.dumps(json_safe(result), ensure_ascii=False, indent=2))
    return 0 if result["available"] else 3


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "RULES_DIR",
    "GENERATE_COMMAND",
    "load_documents",
    "build_reference",
    "render_markdown",
    "write_documents",
    "main",
]
