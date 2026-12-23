"""会话附件存储与三协议 payload 构造（agent-panel，b-1379）。

- 上传校验：扩展名白名单（pdf/txt/md/csv/xlsx/png/jpg/jpeg）、MIME 基本匹配、
  单文件 ≤ 10MB、文件名消毒（拒绝路径分隔符与 ``..``、限长）、base64 严格解码；
- 落盘只在插件状态目录 ``plugin_state_dir('agent-panel')/attachments/<id>/``
  （``meta.json`` + ``data``），不写仓库 / 项目目录 / 数据根；
- 存盘只保留元数据 ``{id,name,size,mime,ext,kind}``，发送时再按 id 读取字节；
  ``read_attachment`` 供 ``GET session/attachment?id=`` 按 id 返回元数据 + base64 字节（b-1382）；
- 四客户端 payload 构造（纯函数，便于单测锁定形状）：
  - Claude：Anthropic Messages content blocks（text / image base64 / PDF document base64）；
  - Codex：app-server ``turn/start.input`` UserInput（text / image + data URL）；
  - dsh：``session/prompt.content`` PromptContentPart（text / image base64）；
  - Hermes：ACP ``session/prompt.prompt`` PromptBlock（text / image base64 → mimeType）。
  不支持的类型显式抛 ``ClientError E_ATTACHMENT_UNSUPPORTED``，绝不静默降级成纯文本。
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any, Optional

from adapters.ui import plugin_state
from client_base import ClientError

PLUGIN_ID = "agent-panel"
ATTACHMENTS_DIRNAME = "attachments"
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_ATTACHMENTS_PER_MESSAGE = 5
MAX_ATTACHMENT_NAME_LENGTH = 200
# 13,981,016：10MB 文件 base64 后的精确 utf-8 字符数（向上取 4 的倍数）
MAX_ATTACHMENT_BASE64_CHARS = ((MAX_ATTACHMENT_BYTES + 2) // 3) * 4
ATTACHMENT_ID_RE = re.compile(r"^att-[a-f0-9]{8,32}$")

#: 扩展名 → (kind, 规范 MIME, 允许的声明 MIME 集合)
EXTENSION_SPECS: dict[str, tuple[str, str, frozenset[str]]] = {
    ".pdf": ("pdf", "application/pdf", frozenset({"application/pdf"})),
    ".txt": ("text", "text/plain", frozenset({"text/plain"})),
    ".md": (
        "text",
        "text/markdown",
        frozenset({"text/markdown", "text/plain", "text/x-markdown"}),
    ),
    ".csv": (
        "text",
        "text/csv",
        frozenset({"text/csv", "text/plain", "application/csv", "application/vnd.ms-excel"}),
    ),
    ".xlsx": (
        "spreadsheet",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        frozenset({"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}),
    ),
    ".png": ("image", "image/png", frozenset({"image/png"})),
    ".jpg": ("image", "image/jpeg", frozenset({"image/jpeg", "image/jpg"})),
    ".jpeg": ("image", "image/jpeg", frozenset({"image/jpeg", "image/jpg"})),
}

ALLOWED_ORDER = "pdf / txt / md / csv / xlsx / png / jpg / jpeg"


class AttachmentError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.hint = str(hint)
        self.details = dict(details or {})


# --------------------------------------------------------------------------- #
# 校验 / 存储
# --------------------------------------------------------------------------- #
def attachments_root() -> Path:
    try:
        base = plugin_state.plugin_state_dir(PLUGIN_ID, create=True)
    except Exception as exc:  # noqa: BLE001
        raise AttachmentError("E_ATTACHMENT_STORE", f"附件状态目录不可用：{exc}") from None
    root = base / ATTACHMENTS_DIRNAME
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise AttachmentError("E_ATTACHMENT_STORE", f"附件状态目录不可写：{exc}") from None
    return root


def sanitize_name(name: Any) -> str:
    if not isinstance(name, str):
        raise AttachmentError("E_ATTACHMENT_NAME", "附件名必须是字符串")
    value = name.strip()
    if not value:
        raise AttachmentError("E_ATTACHMENT_NAME", "附件名不能为空")
    if len(value) > MAX_ATTACHMENT_NAME_LENGTH:
        raise AttachmentError(
            "E_ATTACHMENT_NAME",
            f"附件名过长（{len(value)} 字符 > 上限 {MAX_ATTACHMENT_NAME_LENGTH}）",
        )
    if "/" in value or "\\" in value or "\x00" in value:
        raise AttachmentError("E_ATTACHMENT_NAME", "附件名不得包含路径分隔符或空字符")
    if ".." in value or value in (".", "..") or value.startswith("."):
        raise AttachmentError("E_ATTACHMENT_NAME", "附件名不得包含 .. 或以点开头")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise AttachmentError("E_ATTACHMENT_NAME", "附件名不得包含控制字符")
    return value


def _split_ext(name: str) -> str:
    index = name.rfind(".")
    if index <= 0:
        raise AttachmentError(
            "E_ATTACHMENT_TYPE",
            f"不支持的附件类型：{name!r}（仅允许 {ALLOWED_ORDER}）",
        )
    return name[index:].lower()


def _normalize_mime(mime: Any, spec: tuple[str, str, frozenset[str]]) -> str:
    canonical = spec[1]
    if mime is None or (isinstance(mime, str) and not mime.strip()):
        return canonical
    if not isinstance(mime, str):
        raise AttachmentError("E_ATTACHMENT_TYPE", "mime 必须是字符串")
    lowered = mime.split(";", 1)[0].strip().lower()
    if not lowered:
        return canonical
    if lowered not in spec[2]:
        raise AttachmentError(
            "E_ATTACHMENT_TYPE",
            f"附件 MIME 与扩展名不匹配：{mime!r}（期望 {canonical}）",
        )
    return canonical


def _decode_base64(data_base64: Any) -> bytes:
    if not isinstance(data_base64, str):
        raise AttachmentError("E_ATTACHMENT_DATA", "dataBase64 必须是字符串")
    raw = data_base64.strip()
    if not raw:
        raise AttachmentError("E_ATTACHMENT_DATA", "附件内容不能为空")
    if len(raw) > MAX_ATTACHMENT_BASE64_CHARS + 4:
        raise AttachmentError(
            "E_ATTACHMENT_TOO_LARGE",
            f"附件过大（base64 {len(raw)} 字符 > 上限 {MAX_ATTACHMENT_BASE64_CHARS} 字符，单文件上限 {MAX_ATTACHMENT_BYTES} 字节）",
        )
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise AttachmentError("E_ATTACHMENT_DATA", "dataBase64 不是合法的 base64") from None
    if not data:
        raise AttachmentError("E_ATTACHMENT_DATA", "附件内容不能为空")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise AttachmentError(
            "E_ATTACHMENT_TOO_LARGE",
            f"附件过大（{len(data)} 字节 > 上限 {MAX_ATTACHMENT_BYTES} 字节）",
        )
    return data


def _write_bytes(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex[:8])
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise AttachmentError("E_ATTACHMENT_STORE", f"附件写入失败：{exc}") from None


def public_meta(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(meta.get("id") or ""),
        "name": str(meta.get("name") or ""),
        "size": int(meta.get("size") or 0),
        "mime": str(meta.get("mime") or ""),
        "ext": str(meta.get("ext") or ""),
        "kind": str(meta.get("kind") or ""),
    }


def upload_attachment(payload: Any) -> dict[str, Any]:
    """POST session/attachments：校验并落盘一个 base64 附件，返回 ``{"attachment": meta}``。"""
    if not isinstance(payload, dict):
        raise AttachmentError("E_USAGE", "请求体必须是 JSON 对象")
    allowed = {"name", "mime", "dataBase64"}
    unknown = sorted(key for key in payload if key not in allowed)
    if unknown:
        raise AttachmentError("E_USAGE", f"session/attachments 含未知字段：{', '.join(unknown)}")
    name = sanitize_name(payload.get("name"))
    ext = _split_ext(name)
    spec = EXTENSION_SPECS.get(ext)
    if spec is None:
        raise AttachmentError(
            "E_ATTACHMENT_TYPE",
            f"不支持的附件类型：{ext}（仅允许 {ALLOWED_ORDER}）",
        )
    kind = spec[0]
    mime = _normalize_mime(payload.get("mime"), spec)
    data = _decode_base64(payload.get("dataBase64"))
    attachment_id = "att-" + uuid.uuid4().hex[:16]
    meta: dict[str, Any] = {
        "id": attachment_id,
        "name": name,
        "size": len(data),
        "mime": mime,
        "ext": ext,
        "kind": kind,
    }
    directory = attachments_root() / attachment_id
    try:
        directory.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        raise AttachmentError("E_ATTACHMENT_STORE", f"附件目录创建失败：{exc}") from None
    _write_bytes(directory / "data", data)
    _write_bytes(
        directory / "meta.json",
        json.dumps(meta, ensure_ascii=False).encode("utf-8"),
    )
    return {"attachment": public_meta(meta)}


def _validate_ids(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise AttachmentError("E_USAGE", "attachments 必须是附件 id 数组")
    if len(raw) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise AttachmentError(
            "E_ATTACHMENT_LIMIT",
            f"单条消息最多 {MAX_ATTACHMENTS_PER_MESSAGE} 个附件（收到 {len(raw)} 个）",
        )
    ids: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or not ATTACHMENT_ID_RE.match(item.strip()):
            raise AttachmentError(
                "E_USAGE",
                "附件 id 非法（必须形如 att-<8..32 位小写 hex>）",
            )
        value = item.strip()
        if value in seen:
            raise AttachmentError("E_USAGE", f"attachments 含重复 id：{value}")
        seen.add(value)
        ids.append(value)
    return ids


def _read_meta(attachment_id: str) -> dict[str, Any]:
    path = attachments_root() / attachment_id / "meta.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise AttachmentError(
            "E_ATTACHMENT_NOT_FOUND", f"附件不存在：{attachment_id}"
        ) from None
    if not isinstance(raw, dict) or raw.get("id") != attachment_id:
        raise AttachmentError("E_ATTACHMENT_NOT_FOUND", f"附件不存在：{attachment_id}")
    try:
        return public_meta(raw)
    except (TypeError, ValueError):
        raise AttachmentError("E_ATTACHMENT_NOT_FOUND", f"附件不存在：{attachment_id}") from None


def read_attachment(attachment_id: Any) -> dict[str, Any]:
    """GET session/attachment：按 id 读取单个附件元数据与 base64 字节（b-1382）。

    只接受 ``att-<8..32 位小写 hex>``；只读 ``attachments/<id>/{meta.json,data}``，
    不暴露任何服务器路径。
    """
    if not isinstance(attachment_id, str) or not ATTACHMENT_ID_RE.match(attachment_id):
        raise AttachmentError(
            "E_USAGE",
            "附件 id 非法（必须形如 att-<8..32 位小写 hex>）",
        )
    value = attachment_id
    meta = _read_meta(value)
    path = attachments_root() / value / "data"
    try:
        data = path.read_bytes()
    except OSError:
        raise AttachmentError("E_ATTACHMENT_NOT_FOUND", f"附件不存在：{value}") from None
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise AttachmentError(
            "E_ATTACHMENT_TOO_LARGE",
            f"附件过大（{len(data)} 字节 > 上限 {MAX_ATTACHMENT_BYTES} 字节）",
        )
    return {
        "attachment": {
            "id": meta["id"],
            "name": meta["name"],
            "size": len(data),
            "mime": meta["mime"],
            "kind": meta["kind"],
            "dataBase64": _b64(data),
        }
    }


def resolve_metadata(raw: Any) -> list[dict[str, Any]]:
    """校验 id 列表并返回每个附件公开元数据（只读 meta，不读字节）。"""
    ids = _validate_ids(raw)
    return [_read_meta(item) for item in ids]


def load_attachments(raw: Any) -> list[dict[str, Any]]:
    """按 id 读取附件字节（供发送给客户端），返回元数据 + ``data`` + 文本附件 ``text``。"""
    records: list[dict[str, Any]] = []
    for attachment_id in _validate_ids(raw):
        meta = _read_meta(attachment_id)
        path = attachments_root() / attachment_id / "data"
        try:
            data = path.read_bytes()
        except OSError:
            raise AttachmentError(
                "E_ATTACHMENT_NOT_FOUND", f"附件不存在：{attachment_id}"
            ) from None
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise AttachmentError(
                "E_ATTACHMENT_TOO_LARGE",
                f"附件过大（{len(data)} 字节 > 上限 {MAX_ATTACHMENT_BYTES} 字节）",
            )
        record: dict[str, Any] = dict(meta)
        record["data"] = data
        if meta.get("kind") == "text":
            record["text"] = data.decode("utf-8", errors="replace")
        records.append(record)
    return records


# --------------------------------------------------------------------------- #
# 三客户端 payload 构造（纯函数；不支持的 kind 显式报错）
# --------------------------------------------------------------------------- #
def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _attachment_text_block(record: dict[str, Any]) -> str:
    return f"[附件：{record.get('name') or record.get('id')}]\n{record.get('text') or ''}"


def _unsupported(provider: str, record: dict[str, Any], supported: str) -> ClientError:
    labels = {"claude": "Claude", "codex": "Codex", "dsh": "dsh", "hermes": "Hermes"}
    label = labels.get(provider, provider)
    name = str(record.get("name") or record.get("id") or "")
    ext = str(record.get("ext") or "").lstrip(".") or "?"
    return ClientError(
        "E_ATTACHMENT_UNSUPPORTED",
        f"{label} 客户端不支持附件类型 {ext}（{name}）：仅支持 {supported}",
        details={"provider": provider, "attachmentId": record.get("id"), "ext": ext},
    )


def claude_user_content(text: str, attachments: Optional[list[dict[str, Any]]] = None) -> Any:
    """Claude stream-json ``message.content``：无附件保持字符串；有附件为 content blocks 列表。"""
    records = list(attachments or [])
    if not records:
        return text
    blocks: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for record in records:
        kind = str(record.get("kind") or "")
        if kind == "image":
            blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": record.get("mime"),
                        "data": _b64(record["data"]),
                    },
                }
            )
        elif kind == "pdf":
            blocks.append(
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": "application/pdf",
                        "data": _b64(record["data"]),
                    },
                }
            )
        elif kind == "text":
            blocks.append({"type": "text", "text": _attachment_text_block(record)})
        else:
            raise _unsupported("claude", record, "pdf / 图片 / 文本")
    return blocks


def codex_input_items(text: str, attachments: Optional[list[dict[str, Any]]] = None) -> list[dict[str, Any]]:
    """Codex app-server ``input`` UserInput 列表（image 用内联 data URL）。"""
    items: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for record in attachments or []:
        kind = str(record.get("kind") or "")
        if kind == "image":
            items.append(
                {
                    "type": "image",
                    "image_url": f"data:{record.get('mime')};base64,{_b64(record['data'])}",
                }
            )
        elif kind == "text":
            items.append({"type": "text", "text": _attachment_text_block(record)})
        else:
            raise _unsupported("codex", record, "图片 / 文本")
    return items


def dsh_prompt_content(text: str, attachments: Optional[list[dict[str, Any]]] = None) -> list[dict[str, Any]]:
    """dsh ``session/prompt.content`` PromptContentPart 列表（image 用内联 base64）。"""
    parts: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for record in attachments or []:
        kind = str(record.get("kind") or "")
        if kind == "image":
            parts.append(
                {
                    "type": "image",
                    "mediaType": record.get("mime"),
                    "data": _b64(record["data"]),
                    "name": record.get("name") or "",
                }
            )
        elif kind == "text":
            parts.append({"type": "text", "text": _attachment_text_block(record)})
        else:
            raise _unsupported("dsh", record, "图片 / 文本")
    return parts


def hermes_prompt_content(text: str, attachments: Optional[list[dict[str, Any]]] = None) -> list[dict[str, Any]]:
    """Hermes ACP ``session/prompt.prompt`` PromptBlock 列表。

    仅支持图片（png/jpg/jpeg）与文本（txt/md/csv）；pdf / xlsx 显式
    ``E_ATTACHMENT_UNSUPPORTED``。图片按 ACP ImageContentBlock（``type=image``，
    base64 ``data`` + ``mimeType``）构造，文本按 TextContentBlock 内联。
    """
    blocks: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for record in attachments or []:
        kind = str(record.get("kind") or "")
        if kind == "image":
            blocks.append(
                {
                    "type": "image",
                    "data": _b64(record["data"]),
                    "mimeType": str(record.get("mime") or "image/png"),
                }
            )
        elif kind == "text":
            blocks.append({"type": "text", "text": _attachment_text_block(record)})
        else:
            raise _unsupported("hermes", record, "图片（png / jpg / jpeg）/ 文本（txt / md / csv）")
    return blocks


__all__ = [
    "PLUGIN_ID",
    "ATTACHMENTS_DIRNAME",
    "MAX_ATTACHMENT_BYTES",
    "MAX_ATTACHMENTS_PER_MESSAGE",
    "MAX_ATTACHMENT_NAME_LENGTH",
    "MAX_ATTACHMENT_BASE64_CHARS",
    "EXTENSION_SPECS",
    "AttachmentError",
    "attachments_root",
    "sanitize_name",
    "public_meta",
    "upload_attachment",
    "read_attachment",
    "resolve_metadata",
    "load_attachments",
    "claude_user_content",
    "codex_input_items",
    "dsh_prompt_content",
    "hermes_prompt_content",
]
