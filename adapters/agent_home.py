"""安装根 Agent 主目录 ensure（b-1310）。

在默认 cwd = 软件安装根（b-1309 ``resolve_agent_cwd``）下幂等维护面向三 provider 的
Agent 主目录：``CLAUDE.md`` / ``AGENTS.md``、``.claude/settings.json``（全放开权限 +
toxlib 环境变量）与 toxlib CLI skill 挂载（``.claude/skills/toxlib`` 给 Claude、
``.agents/skills/toxlib`` 给 Codex 与 dsh）。

本模块**纯标准库**：Windows 安装器（从安装根动态加载）、Mac 安装器（Swift 镜像同一
模板/契约）与插件 ensure 共用这一份逻辑与模板源。

保护规则（用户手改不覆盖）：
- 哈希清单 ``.claude/toxlib-agent-home.manifest.json`` 记录 toxlib 上次自动生成的
  文件 sha256 与链接目标；
- 文件：缺失 → 创建；存在且内容等于清单记录的自动生成哈希 → 可刷新；其它（哈希
  不符 / 无清单记录 / 不是普通文件）→ 冲突，绝不覆盖；
- 链接：缺失 → 建 junction/软链到共享源；已指向同一目标 → 就绪；指向别处或普通
  目录/文件 → 冲突，绝不覆盖；指向清单记录过的旧共享源 → 视为 toxlib 自有链接重指。

Skill 源本体仍由现有共享源 / ``skill-manifest.json`` 机制维护，本模块只负责安装根
挂载。不设置 ``TOXLIB_PROJECT``，不预设任何默认项目；不新建项目进度/记忆文件。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

MANIFEST_SCHEMA = "toxlib.agent-home/1"
MANIFEST_OWNER = "toxlib"
MANIFEST_REL = ".claude/toxlib-agent-home.manifest.json"

CLAUDE_MD_NAME = "CLAUDE.md"
AGENTS_MD_NAME = "AGENTS.md"
SETTINGS_REL = ".claude/settings.json"

#: 三 provider 的 skill 挂载路径（实测：Claude Code 2.1.354 读 .claude/skills；
#: Codex 0.179.0 与 dsh 0.3.0-rc.4 都读 .agents/skills）。
CLAUDE_SKILL_REL = ".claude/skills/toxlib"
CODEX_SKILL_REL = ".agents/skills/toxlib"
DSH_SKILL_REL = ".agents/skills/toxlib"
PROVIDER_SKILL_MOUNTS: dict[str, tuple[str, ...]] = {
    "claude": (CLAUDE_SKILL_REL,),
    "codex": (CODEX_SKILL_REL,),
    "dsh": (DSH_SKILL_REL,),
}
SKILL_MOUNT_RELS: tuple[str, ...] = (CLAUDE_SKILL_REL, CODEX_SKILL_REL)

#: 写入 .claude/settings.json 的真实受支持环境变量（不写 TOXLIB_PROJECT）。
AGENT_HOME_ENV_KEYS: tuple[str, ...] = ("TOXLIB_HOME", "TOXLIB_INSTALL_DIR")

#: Claude Code 2.1.354 项目 settings 的权限全放开：allow 规则用裸工具名（实测有效）；
#: 项目级 defaultMode=bypassPermissions 会被 2.1.354 忽略（仅 policy/user/flag 可授予），
#: 保留该键以与 b-1309 的 yolo→bypassPermissions 一致（插件实际也传 CLI flag）。
CLAUDE_PERMISSION_MODE = "bypassPermissions"
CLAUDE_ALLOWED_TOOLS: tuple[str, ...] = (
    "Task",
    "Bash",
    "CronCreate",
    "CronDelete",
    "CronList",
    "Edit",
    "EnterWorktree",
    "ExitWorktree",
    "Glob",
    "Grep",
    "ListAgents",
    "Monitor",
    "NotebookEdit",
    "Read",
    "ReportFindings",
    "ScheduleWakeup",
    "SendMessage",
    "Skill",
    "TaskStop",
    "ToolSearch",
    "WebFetch",
    "WebSearch",
    "Workflow",
    "Write",
)

CLAUDE_MD_TEMPLATE = """# toxlib Agent 主目录（软件安装根）

本目录是 toxlib 的安装根，也是右侧栏 Agent 的默认工作目录。本文件（同目录 `AGENTS.md`
内容相同）与 `.claude/settings.json`、`.claude/skills/toxlib`、`.agents/skills/toxlib`
由 toxlib 安装器/插件自动维护（哈希清单 `.claude/toxlib-agent-home.manifest.json`）；
你手动改过后 toxlib 不会覆盖。

## 能用什么

- 唯一入口是 **toxlib CLI**。项目数据只经 CLI 读写；不要手改项目里的 `study.toxproj`、
  实验 / 板 / 记录 JSON，也不要调 GUI 的 `/api/...` 端点。
- toxlib skill：Claude 从 `.claude/skills/toxlib` 加载；Codex 与 dsh 从
  `.agents/skills/toxlib` 加载。按需读其中的 `SKILL.md` 与 `references/`。
- 环境变量 `TOXLIB_HOME` / `TOXLIB_INSTALL_DIR` 已指向本安装根。CLI 定位：
  - Windows：`"%TOXLIB_HOME%\\.venv\\Scripts\\toxlib.exe"`（或 PATH 里的 `toxlib.cmd`）；
  - Mac：`"$TOXLIB_HOME/.venv/bin/toxlib"` 或 `~/.local/bin/toxlib`。
  也可读 `~/.toxlib/installer.json` 的 `install_dir` 再拼 `.venv` 下的入口。
- **没有默认项目**：`TOXLIB_PROJECT` 未设置。项目命令一律显式 `--project <项目根>`；
  不要从本目录或 cwd 猜项目。不知道项目在哪就 `toxlib project list --json` 或问用户。
- 机器读一律加 `--json`；写命令先 `--dry-run`（详见 skill 的硬规则）。

## 项目进度与记忆

- 不要在本安装根或项目里新建固定的进度 / 记忆文件（例如 `.toxlocal/agent-memory.md`、
  `PROGRESS.md` 等）。
- 项目进度、决策与记忆写进项目**现有**数据或文件，通过 toxlib CLI 读写（实验 / 记录 /
  试剂 / 分析等）；不属于任何项目的会话记忆不要落盘成新文件。
"""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def render_claude_md() -> str:
    """CLAUDE.md / AGENTS.md 的统一模板（与 Mac Swift 镜像逐字一致）。"""
    return CLAUDE_MD_TEMPLATE


def render_settings_json(install_root: Path | str) -> str:
    """``.claude/settings.json``：最小结构（permissions + env），canonical JSON 字节格式。

    b-1322：与 Mac Swift ``agentHomeCanonicalJSON`` 逐字节一致——UTF-8、2 空格缩进、
    字典键按 Unicode 码点升序（sort_keys=True）、``"key": value``、非 ASCII 原样、
    不转义 ``/``、末尾一个换行；manifest 同用此格式。
    """
    root = str(Path(install_root).expanduser().resolve())
    payload = {
        "permissions": {
            "defaultMode": CLAUDE_PERMISSION_MODE,
            "allow": list(CLAUDE_ALLOWED_TOOLS),
        },
        "env": {key: root for key in AGENT_HOME_ENV_KEYS},
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def expected_files(install_root: Path | str) -> dict[str, str]:
    """安装根下由 toxlib 自动生成的文件（相对 POSIX 路径 → 文本内容）。"""
    claude_md = render_claude_md()
    return {
        CLAUDE_MD_NAME: claude_md,
        AGENTS_MD_NAME: claude_md,
        SETTINGS_REL: render_settings_json(install_root),
    }


def manifest_path_for(install_root: Path | str) -> Path:
    return Path(install_root).expanduser() / MANIFEST_REL


def _empty_manifest() -> dict[str, Any]:
    return {"schema": MANIFEST_SCHEMA, "owner": MANIFEST_OWNER, "files": {}, "links": {}}


def _load_manifest(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_manifest()
    if not isinstance(raw, dict) or raw.get("schema") != MANIFEST_SCHEMA:
        return _empty_manifest()
    files = raw.get("files")
    links = raw.get("links")
    return {
        "schema": MANIFEST_SCHEMA,
        "owner": MANIFEST_OWNER,
        "files": files if isinstance(files, dict) else {},
        "links": links if isinstance(links, dict) else {},
    }


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".tmp-{os.getpid()}")
    try:
        with temp.open("wb") as handle:
            handle.write(data)
        os.replace(temp, path)
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass


def _dump_manifest(manifest: dict[str, Any]) -> str:
    return json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _is_link_like(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction):
        try:
            return bool(is_junction())
        except OSError:
            return False
    return False


def _remove_link(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
        return
    if _is_link_like(path):
        try:
            path.rmdir()
            return
        except OSError:
            pass
    raise OSError(f"不是可移除的链接：{path}")


def _create_dir_link(link: Path, target: Path) -> None:
    """建目录链接：Windows 优先 junction（免提权），Mac/POSIX 用软链。"""
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            completed = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            completed = None
        if completed is not None and completed.returncode == 0 and link.exists():
            return
        # junction 失败再试符号链接（可能需要开发者模式/提权）。
        os.symlink(str(target), str(link), target_is_directory=True)
        return
    os.symlink(str(target), str(link), target_is_directory=True)


def _same_realpath(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(
            os.path.realpath(b)
        )
    except OSError:
        return False


def _ensure_file(
    root: Path,
    rel: str,
    content: str,
    files_rec: dict[str, Any],
    result: dict[str, Any],
) -> None:
    path = root / rel
    new_data = content.encode("utf-8")
    new_sha = _sha256_bytes(new_data)
    record = files_rec.get(rel)
    recorded_sha = ""
    if isinstance(record, dict):
        recorded_sha = str(record.get("sha256") or "")

    if path.is_symlink() or (path.exists() and not path.is_file()):
        result["conflicts"].append({"path": rel, "reason": "not-regular-file"})
        return
    if not path.exists():
        try:
            _write_bytes_atomic(path, new_data)
        except OSError as exc:
            result["errors"].append({"path": rel, "reason": str(exc)})
            return
        files_rec[rel] = {"sha256": new_sha}
        result["created"].append(rel)
        return

    try:
        current_sha = _sha256_file(path)
    except OSError as exc:
        result["errors"].append({"path": rel, "reason": str(exc)})
        return
    if recorded_sha and current_sha == recorded_sha:
        if current_sha == new_sha:
            result["unchanged"].append(rel)
            return
        try:
            _write_bytes_atomic(path, new_data)
        except OSError as exc:
            result["errors"].append({"path": rel, "reason": str(exc)})
            return
        files_rec[rel] = {"sha256": new_sha}
        result["updated"].append(rel)
        return
    # 无清单记录或哈希不符：用户自有/手改，绝不覆盖（不写入清单）。
    if current_sha == new_sha and not recorded_sha:
        # 内容碰巧等于自动生成，但无归属记录：不覆盖也不认领。
        result["unchanged"].append(rel)
        return
    reason = "user-modified" if recorded_sha else "no-manifest-record"
    result["conflicts"].append({"path": rel, "reason": reason})


def _ensure_link(
    root: Path,
    rel: str,
    target: Path,
    links_rec: dict[str, Any],
    result: dict[str, Any],
) -> None:
    link = root / rel
    desired = Path(target).expanduser()
    try:
        desired_text = str(desired.resolve())
    except OSError:
        desired_text = str(desired)
    record = links_rec.get(rel)
    recorded_target = ""
    if isinstance(record, dict):
        recorded_target = str(record.get("target") or "")

    if not link.exists() and not _is_link_like(link):
        try:
            _create_dir_link(link, desired)
        except OSError as exc:
            result["errors"].append({"path": rel, "reason": str(exc)})
            return
        links_rec[rel] = {"target": desired_text}
        result["created"].append(rel)
        return

    if _same_realpath(link, desired):
        links_rec[rel] = {"target": desired_text}
        result["unchanged"].append(rel)
        return

    # 链接存在但指向别处：仅当它是清单记录过的 toxlib 自有链接（共享源搬迁）才重指。
    if recorded_target and _same_realpath(link, Path(recorded_target)):
        try:
            _remove_link(link)
            _create_dir_link(link, desired)
        except OSError as exc:
            result["errors"].append({"path": rel, "reason": str(exc)})
            return
        links_rec[rel] = {"target": desired_text}
        result["updated"].append(rel)
        return

    result["conflicts"].append({"path": rel, "reason": "link-points-elsewhere"})


def ensure_agent_home(
    install_root: Path | str,
    *,
    skill_source_dir: Path | str | None = None,
    manifest_path: Path | str | None = None,
) -> dict[str, Any]:
    """确保安装根的 Agent 主目录（幂等；只更新缺失或未被手改的文件）。"""
    root = Path(install_root).expanduser()
    result: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "installRoot": str(root),
        "skillSource": "",
        "manifestPath": "",
        "created": [],
        "updated": [],
        "unchanged": [],
        "conflicts": [],
        "errors": [],
        "skipped": [],
        "providerSkillMounts": {
            provider: list(mounts) for provider, mounts in PROVIDER_SKILL_MOUNTS.items()
        },
    }
    try:
        root = root.resolve()
        result["installRoot"] = str(root)
    except OSError as exc:
        result["errors"].append({"path": str(install_root), "reason": str(exc)})
        result["ok"] = False
        return result
    if not root.is_dir():
        result["errors"].append({"path": str(root), "reason": "install-root-missing"})
        result["ok"] = False
        return result

    mpath = Path(manifest_path) if manifest_path else manifest_path_for(root)
    result["manifestPath"] = str(mpath)
    manifest = _load_manifest(mpath)
    files_rec: dict[str, Any] = manifest["files"]
    links_rec: dict[str, Any] = manifest["links"]
    before_manifest = _dump_manifest(manifest) if mpath.is_file() else ""

    for rel, content in expected_files(root).items():
        _ensure_file(root, rel, content, files_rec, result)

    source: Path | None = None
    if skill_source_dir:
        candidate = Path(skill_source_dir).expanduser()
        try:
            candidate = candidate.resolve()
        except OSError:
            pass
        if candidate.is_dir() and (candidate / "SKILL.md").is_file():
            source = candidate
            result["skillSource"] = str(candidate)
        else:
            result["skipped"].append("skill-source-missing")
    else:
        result["skipped"].append("skill-source-not-provided")

    if source is not None:
        for rel in SKILL_MOUNT_RELS:
            _ensure_link(root, rel, source, links_rec, result)
    else:
        for rel in SKILL_MOUNT_RELS:
            result["skipped"].append(f"link:{rel}")

    manifest["files"] = files_rec
    manifest["links"] = links_rec
    after_manifest = _dump_manifest(manifest)
    if not mpath.is_file() or after_manifest != before_manifest:
        try:
            _write_bytes_atomic(mpath, after_manifest.encode("utf-8"))
        except OSError as exc:
            result["errors"].append({"path": str(mpath), "reason": str(exc)})

    result["ok"] = not result["conflicts"] and not result["errors"]
    return result


__all__ = [
    "AGENTS_MD_NAME",
    "AGENT_HOME_ENV_KEYS",
    "CLAUDE_ALLOWED_TOOLS",
    "CLAUDE_MD_NAME",
    "CLAUDE_PERMISSION_MODE",
    "CLAUDE_SKILL_REL",
    "CODEX_SKILL_REL",
    "DSH_SKILL_REL",
    "MANIFEST_OWNER",
    "MANIFEST_REL",
    "MANIFEST_SCHEMA",
    "PROVIDER_SKILL_MOUNTS",
    "SETTINGS_REL",
    "SKILL_MOUNT_RELS",
    "ensure_agent_home",
    "expected_files",
    "manifest_path_for",
    "render_claude_md",
    "render_settings_json",
]
