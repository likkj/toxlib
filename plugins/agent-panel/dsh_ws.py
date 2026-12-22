"""最小 RFC6455 WebSocket 客户端（agent-panel，1.6.0）。

只用于 dsh 的 ``/api/remote.mux``（带 ``Cookie`` 的文本帧流）：

- 握手：``GET <path> HTTP/1.1`` + ``Upgrade: websocket`` + ``Sec-WebSocket-Key``，
  校验 ``101`` 与 ``Sec-WebSocket-Accept = base64(sha1(key + GUID))``；
- 文本帧（opcode 1/0 续帧）、ping→pong、pong 忽略、close 结束；
- 客户端帧必须 masked；服务端 masked/unmasked 均可；
- 单帧/总消息大小上限 32MB；超时 / 断开抛稳定异常。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import threading
import time
from typing import Any, Optional

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME_BYTES = 32 * 1024 * 1024
MAX_HANDSHAKE_BYTES = 32768


class WSError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)


class WSClosedError(WSError):
    def __init__(self, message: str = "WebSocket 已关闭") -> None:
        super().__init__("E_WS_CLOSED", message)


class WSTimeoutError(WSError):
    def __init__(self, message: str = "WebSocket 读取超时") -> None:
        super().__init__("E_WS_TIMEOUT", message)


def _mask_bytes(data: bytes, key: bytes) -> bytes:
    if not data:
        return b""
    output = bytearray(len(data))
    key_len = len(key)
    for index, byte in enumerate(data):
        output[index] = byte ^ key[index % key_len]
    return bytes(output)


class WSClient:
    """阻塞式最小 WebSocket 客户端；线程安全 send，单线程 recv。"""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._buffer = bytearray()
        self._send_lock = threading.Lock()
        self._closed = False

    # ------------------------------------------------------------------ #
    # 连接
    # ------------------------------------------------------------------ #
    @classmethod
    def connect(
        cls,
        host: str,
        port: int,
        path: str = "/api/remote.mux",
        *,
        cookie: str = "",
        timeout: float = 10.0,
    ) -> "WSClient":
        if not path.startswith("/"):
            path = "/" + path
        try:
            sock = socket.create_connection((host, int(port)), timeout=max(0.1, float(timeout)))
        except OSError as exc:
            raise WSError("E_WS_CONNECT", f"无法连接 WebSocket：{exc}") from None
        try:
            sock.settimeout(max(0.1, float(timeout)))
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            host_header = f"[{host}]:{port}" if ":" in host and not host.startswith("[") else f"{host}:{port}"
            headers = [
                f"GET {path} HTTP/1.1",
                f"Host: {host_header}",
                "Upgrade: websocket",
                "Connection: Upgrade",
                f"Sec-WebSocket-Key: {key}",
                "Sec-WebSocket-Version: 13",
            ]
            if cookie:
                headers.append(f"Cookie: {cookie}")
            request = ("\r\n".join(headers) + "\r\n\r\n").encode("utf-8")
            sock.sendall(request)
            response = b""
            while b"\r\n\r\n" not in response:
                chunk = sock.recv(4096)
                if not chunk:
                    raise WSError("E_WS_HANDSHAKE", "WebSocket 握手连接被关闭")
                response += chunk
                if len(response) > MAX_HANDSHAKE_BYTES:
                    raise WSError("E_WS_HANDSHAKE", "WebSocket 握手响应过大")
            header_bytes, _, leftover = response.partition(b"\r\n\r\n")
            lines = header_bytes.decode("iso-8859-1", "replace").split("\r\n")
            status_line = lines[0] if lines else ""
            if " 101 " not in status_line:
                raise WSError("E_WS_HANDSHAKE", f"WebSocket 握手失败：{status_line[:80]}")
            header_map: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    name, _, value = line.partition(":")
                    header_map[name.strip().lower()] = value.strip()
            expected_accept = base64.b64encode(
                hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
            ).decode("ascii")
            if header_map.get("sec-websocket-accept") != expected_accept:
                raise WSError("E_WS_HANDSHAKE", "WebSocket Sec-WebSocket-Accept 校验失败")
            if header_map.get("upgrade", "").lower() != "websocket":
                raise WSError("E_WS_HANDSHAKE", "WebSocket Upgrade 响应头非法")
            client = cls(sock)
            if leftover:
                client._buffer.extend(leftover)
            return client
        except Exception:
            try:
                sock.close()
            except OSError:
                pass
            raise

    @property
    def closed(self) -> bool:
        return self._closed

    # ------------------------------------------------------------------ #
    # 发送
    # ------------------------------------------------------------------ #
    def _send_frame(self, opcode: int, payload: bytes = b"") -> None:
        if self._closed:
            raise WSClosedError()
        length = len(payload)
        header = bytearray()
        header.append(0x80 | (opcode & 0x0F))
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        key = os.urandom(4)
        header.extend(key)
        masked = _mask_bytes(payload, key)
        try:
            with self._send_lock:
                self._sock.sendall(bytes(header) + masked)
        except OSError as exc:
            self._closed = True
            raise WSClosedError(f"发送 WebSocket 帧失败：{exc}") from None

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, str(text).encode("utf-8"))

    def send_json(self, obj: Any) -> None:
        self.send_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            key = os.urandom(4)
            payload = b""
            frame = bytes([0x88, 0x80 | len(payload)]) + key
            self._sock.sendall(frame)
        except OSError:
            pass
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass

    def terminate(self) -> None:
        self._closed = True
        try:
            self._sock.close()
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    # 接收
    # ------------------------------------------------------------------ #
    def _recv_exact(self, count: int, deadline: float) -> bytes:
        while len(self._buffer) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WSTimeoutError()
            self._sock.settimeout(max(0.01, remaining))
            try:
                chunk = self._sock.recv(max(4096, count - len(self._buffer)))
            except socket.timeout:
                raise WSTimeoutError() from None
            except OSError as exc:
                raise WSClosedError(f"WebSocket 读取失败：{exc}") from None
            if not chunk:
                raise WSClosedError()
            self._buffer.extend(chunk)
        data = bytes(self._buffer[:count])
        del self._buffer[:count]
        return data

    def _read_frame(self, deadline: float) -> tuple[bool, int, bytes]:
        first = self._recv_exact(2, deadline)
        fin = bool(first[0] & 0x80)
        opcode = first[0] & 0x0F
        masked = bool(first[1] & 0x80)
        length = first[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2, deadline))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8, deadline))[0]
        if length > MAX_FRAME_BYTES:
            raise WSError("E_WS_PROTOCOL", "WebSocket 帧超过大小上限")
        if opcode >= 0x8 and (length > 125 or not fin):
            raise WSError("E_WS_PROTOCOL", "WebSocket 控制帧非法")
        mask_key = self._recv_exact(4, deadline) if masked else b""
        payload = self._recv_exact(length, deadline) if length else b""
        if masked:
            payload = _mask_bytes(payload, mask_key)
        return fin, opcode, payload

    def recv_text(self, timeout: float = 30.0) -> str:
        """读一条完整文本消息；超时抛 WSTimeoutError，关闭抛 WSClosedError。"""
        deadline = time.monotonic() + max(0.01, float(timeout))
        fragments: list[bytes] = []
        total = 0
        started = False
        while True:
            fin, opcode, payload = self._read_frame(deadline)
            if opcode == 0x8:  # close
                self._closed = True
                try:
                    self._sock.close()
                except OSError:
                    pass
                raise WSClosedError("WebSocket 已由对端关闭")
            if opcode == 0x9:  # ping -> pong
                try:
                    self._send_frame(0xA, payload)
                except WSError:
                    pass
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x1:
                if started:
                    raise WSError("E_WS_PROTOCOL", "收到未完成的续帧文本帧")
                fragments = [payload]
                total = len(payload)
                started = True
            elif opcode == 0x0:
                if not started:
                    raise WSError("E_WS_PROTOCOL", "孤立续帧")
                fragments.append(payload)
                total += len(payload)
            else:
                raise WSError("E_WS_PROTOCOL", f"不支持的 WebSocket opcode：{opcode}")
            if total > MAX_FRAME_BYTES:
                raise WSError("E_WS_PROTOCOL", "WebSocket 消息超过大小上限")
            if fin:
                if not started:
                    raise WSError("E_WS_PROTOCOL", "空帧")
                data = b"".join(fragments)
                try:
                    return data.decode("utf-8")
                except UnicodeDecodeError:
                    raise WSError("E_WS_PROTOCOL", "WebSocket 文本帧不是合法 UTF-8") from None

    def recv_json(self, timeout: float = 30.0) -> Any:
        text = self.recv_text(timeout=timeout)
        try:
            return json.loads(text)
        except ValueError:
            raise WSError("E_WS_PROTOCOL", "WebSocket 帧不是合法 JSON") from None


__all__ = ["WSClient", "WSError", "WSClosedError", "WSTimeoutError", "WS_GUID"]
