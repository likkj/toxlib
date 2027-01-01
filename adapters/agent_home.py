"""安装根 Agent 主目录 ensure（b-1310）。

在默认 cwd = 软件安装根（b-1309 ``resolve_agent_cwd``）下幂等维护面向四 provider 的
Agent 主目录：``CLAUDE.md`` / ``AGENTS.md``、``.claude/settings.json``（全放开权限 +
toxlib 环境变量）与 toxlib CLI skill 挂载（``.claude/skills/toxlib`` 给 Claude、
``.agents/skills/toxlib`` 给 Codex 与 dsh；b-1390 起 Hermes 0.21.5 项目级也读
``.agents/skills``（仅限 git 根且已信任），并在用户级 ``HERMES_HOME/skills/toxlib``
幂等挂一份）。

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

#: provider 的 skill 挂载路径（实测：Claude Code 2.1.354 读 .claude/skills；
#: Codex 0.179.0 与 dsh 0.3.0-rc.4 都读 .agents/skills；b-1390 核实 Hermes 0.21.5
#: 项目级读 <git 根>/.hermes/skills 与 <git 根>/.agents/skills，但仅当根在
#: skills.trusted_project_dirs 白名单内（hermes skills trust）；用户级
#: HERMES_HOME/skills 始终加载，见 hermes_skills_dir）。
CLAUDE_SKILL_REL = ".claude/skills/toxlib"
CODEX_SKILL_REL = ".agents/skills/toxlib"
DSH_SKILL_REL = ".agents/skills/toxlib"
HERMES_SKILL_REL = ".agents/skills/toxlib"
PROVIDER_SKILL_MOUNTS: dict[str, tuple[str, ...]] = {
    "claude": (CLAUDE_SKILL_REL,),
    "codex": (CODEX_SKILL_REL,),
    "dsh": (DSH_SKILL_REL,),
    "hermes": (HERMES_SKILL_REL,),
}
SKILL_MOUNT_RELS: tuple[str, ...] = (CLAUDE_SKILL_REL, CODEX_SKILL_REL)
#: 安装根 manifest.links 里 Hermes 用户级链接的键（链接位于 HERMES_HOME/skills/toxlib，
#: 不在安装根内，故用命名空间键；Swift 安装器同字面）。
HERMES_USER_LINK_KEY = "hermes-user:skills/toxlib"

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
你手动改过后 toxlib 不会覆盖，只报冲突。

## 能用什么

- 唯一入口是 **toxlib CLI**。项目数据只经 CLI 读写；不要手改项目里的 `study.toxproj`、
  实验 / 板 / 记录 JSON，也不要调 GUI 的 `/api/...` 端点。
- toxlib skill：先读 `SKILL.md` 与其中的 `references/`。挂载指向共享源
  `~/.toxlib/skill-source/toxlib`（数据根 `skill-source/toxlib`）：
  Claude 读 `.claude/skills/toxlib`；Codex 与 dsh 读 `.agents/skills/toxlib`；
  Hermes 读项目级 `.agents/skills/toxlib`（仅当安装根在 git 仓库内且已
  `hermes skills trust`），或用户级 `HERMES_HOME/skills/toxlib`（默认
  `~/.hermes/skills/toxlib`，Windows `%LOCALAPPDATA%\\hermes\\skills\\toxlib`）；
  用户级挂载由 toxlib 幂等维护。
- 环境变量 `TOXLIB_HOME` / `TOXLIB_INSTALL_DIR` 已指向本安装根。CLI 定位：
  - Windows：`"%TOXLIB_HOME%\\.venv\\Scripts\\toxlib.exe"`（或 PATH 里的 `toxlib.cmd`）；
  - Mac：`"$TOXLIB_HOME/.venv/bin/toxlib"` 或 `~/.local/bin/toxlib`。
  也可读 `~/.toxlib/installer.json` 的 `install_dir` 再拼 `.venv` 下的入口。
- **没有默认项目**：`TOXLIB_PROJECT` 未设置。项目命令一律显式 `--project <项目根>`；
  不要从本目录或 cwd 猜项目。不知道项目在哪就 `toxlib project list --json` 或问用户。
- 机器读一律加 `--json`；写命令默认直接执行（正式命令自身会在写入前校验，失败零落盘；详见 skill 的硬规则 #4）。

## toxlib agent（安装与依赖）

- `toxlib agent` 管 Agent 面板的安装与依赖，provider 有 `claude` / `codex` / `dsh` /
  `hermes` 四个。动词：`probe`、`updates`、`plan`、`start`、`cancel`、`job`、
  `upgrade-all`、`enable`、`disable`。
- **版本守卫**：先跑 `toxlib --version` 和 `toxlib --help`，确认命令树里有 `agent` 组
  （1.6.2 发布版没有，1.7.0 起才有）。没有这个组就别用这些命令，改按 skill 或问用户。

## 需人明确确认后才能做

- 会安装 / 升级 / 改配置的动作，执行前先向用户说明并拿到明确同意：
  `toxlib agent start`、`toxlib agent upgrade-all --execute`、`toxlib agent enable|disable`、
  `toxlib update`、带 `--force` 的命令、`toxlib plugin install` 等。
- `toxlib agent plan` 只生成计划，不执行；但计划会落盘到数据根
  `plugin-state/agent-panel/plans/<planId>.json`，含**明文 `confirmToken`**（TTL 900 秒）。
  别泄露 token，别跨人复用计划，过期就重新 `plan`。
- `toxlib settings set` 改不了 Agent 面板配置：其白名单只有 general / paths / server /
  acute / update / network / dependencies，写 `providers` / `ui` / `install` /
  `systemPrompt` 会被静默忽略（仍返回 ok）。模型、权限、env 等只能走 GUI 设置页或请用户操作。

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


def hermes_home_dir(env: Any = None) -> Path:
    """Hermes 0.21.5 的 HERMES_HOME（与 ``hermes_constants.get_hermes_home`` 同口径）：
    ``HERMES_HOME`` 环境变量 → Windows ``%LOCALAPPDATA%\\hermes`` / 其它 ``~/.hermes``。"""
    source = os.environ if env is None else env
    raw = str(source.get("HERMES_HOME") or "").strip()
    if raw:
        return Path(raw).expanduser()
    if sys.platform == "win32":
        local = str(source.get("LOCALAPPDATA") or "").strip()
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return base / "hermes"
    return Path.home() / ".hermes"


def hermes_skills_dir(env: Any = None) -> Path:
    """Hermes 用户级 skill 目录（始终被加载，无需信任）：``<HERMES_HOME>/skills``。"""
    return hermes_home_dir(env) / "skills"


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


def _ensure_link_at(
    link: Path,
    key: str,
    target: Path,
    links_rec: dict[str, Any],
    result: dict[str, Any],
) -> None:
    desired = Path(target).expanduser()
    try:
        desired_text = str(desired.resolve())
    except OSError:
        desired_text = str(desired)
    record = links_rec.get(key)
    recorded_target = ""
    if isinstance(record, dict):
        recorded_target = str(record.get("target") or "")

    if not link.exists() and not _is_link_like(link):
        try:
            _create_dir_link(link, desired)
        except OSError as exc:
            result["errors"].append({"path": key, "reason": str(exc)})
            return
        links_rec[key] = {"target": desired_text}
        result["created"].append(key)
        return

    if _same_realpath(link, desired):
        links_rec[key] = {"target": desired_text}
        result["unchanged"].append(key)
        return

    # 链接存在但指向别处：仅当它是清单记录过的 toxlib 自有链接（共享源搬迁）才重指。
    if recorded_target and _same_realpath(link, Path(recorded_target)):
        try:
            _remove_link(link)
            _create_dir_link(link, desired)
        except OSError as exc:
            result["errors"].append({"path": key, "reason": str(exc)})
            return
        links_rec[key] = {"target": desired_text}
        result["updated"].append(key)
        return

    result["conflicts"].append({"path": key, "reason": "link-points-elsewhere"})


def _ensure_link(
    root: Path,
    rel: str,
    target: Path,
    links_rec: dict[str, Any],
    result: dict[str, Any],
) -> None:
    _ensure_link_at(root / rel, rel, target, links_rec, result)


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
        # b-1390：Hermes 用户级 skills 始终加载（项目级 .agents/skills 需 git 根 + 信任）；
        # 只在 Hermes home 目录已存在（已安装）时幂等挂一份，不新建 Hermes home。
        hermes_skills = hermes_skills_dir()
        if hermes_skills.parent.is_dir():
            _ensure_link_at(
                hermes_skills / "toxlib",
                HERMES_USER_LINK_KEY,
                source,
                links_rec,
                result,
            )
        else:
            result["skipped"].append("hermes-home-missing")
    else:
        for rel in SKILL_MOUNT_RELS:
            result["skipped"].append(f"link:{rel}")
        result["skipped"].append(f"link:{HERMES_USER_LINK_KEY}")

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
    "HERMES_SKILL_REL",
    "HERMES_USER_LINK_KEY",
    "MANIFEST_OWNER",
    "MANIFEST_REL",
    "MANIFEST_SCHEMA",
    "PROVIDER_SKILL_MOUNTS",
    "SETTINGS_REL",
    "SKILL_MOUNT_RELS",
    "ensure_agent_home",
    "expected_files",
    "hermes_home_dir",
    "hermes_skills_dir",
    "manifest_path_for",
    "render_claude_md",
    "render_settings_json",
]
