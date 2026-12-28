"""MCP 协议客户端：JSON-RPC 核心、stdio 与 streamable HTTP 两种传输。"""

from __future__ import annotations

import itertools
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable

import httpx

logger = logging.getLogger(__name__)

CLIENT_PROTOCOL_VERSION = "2025-11-25"
_STDIO_VERSIONS = frozenset({"2024-11-05", "2025-03-26", "2025-06-18",
                              "2025-11-25"})
_HTTP_VERSIONS = frozenset({"2025-03-26", "2025-06-18", "2025-11-25"})
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class McpError(Exception):
    """协议层错误：JSON-RPC error、连接关闭、HTTP 失败。"""


class SessionExpiredError(McpError):
    """HTTP session 已失效，server 返回 404。"""


class ApprovalGuard:
    """一次 tools/call 的授权有效期；调用结束、超时或连接重建后作废。"""

    def __init__(self, deadline: float | None = None):
        self._event = threading.Event()
        self.deadline = deadline

    def invalidate(self) -> None:
        self._event.set()

    def valid(self) -> bool:
        return not self._event.is_set()


def _client_version() -> str:
    try:
        from importlib.metadata import version
        return version("koishi-ai-pet")
    except Exception:
        return "0"


def _log_notification(name: str, method: str) -> None:
    if method == "notifications/tools/list_changed":
        logger.info(f"[MCP] {name} 工具列表已变化，重启桌宠后可见")
    else:
        logger.info(f"[MCP] {name} 通知：{method}")


def _inbound_error(req_id, code: int, text: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id,
            "error": {"code": code, "message": text}}


def _deliver(reply, payload: dict) -> None:
    try:
        reply(payload)
    except Exception:
        logger.warning("[MCP] 回复服务端请求失败", exc_info=True)


def _serve_inbound(message: dict, handler, reply, name: str) -> bool:
    """处理 server 发起的请求；返回 False 表示消息不是请求。"""
    if "id" not in message or "method" not in message:
        return False
    req_id = message["id"]
    method = message["method"]
    if method == "ping":
        _deliver(reply, {"jsonrpc": "2.0", "id": req_id, "result": {}})
        return True
    if handler is None:
        _deliver(reply, _inbound_error(req_id, -32601,
                                     f"method not found: {method}"))
        return True

    def work():
        try:
            result = handler(method, message.get("params") or {})
        except Exception:
            logger.warning(f"[MCP] {name} 处理服务端请求失败：{method}",
                           exc_info=True)
            payload = _inbound_error(req_id, -32603, f"{method} failed")
        else:
            payload = (_inbound_error(req_id, -32601,
                                     f"method not found: {method}")
                       if result is None
                       else {"jsonrpc": "2.0", "id": req_id, "result": result})
        _deliver(reply, payload)

    threading.Thread(target=work, daemon=True,
                     name=f"mcp-{name}-request").start()
    return True


class StdioTransport:
    """子进程 stdin/stdout 逐行 JSON，读线程分发入站消息。"""

    def __init__(self, name: str, command: str, args: list[str],
                 env: dict[str, str], request_handler=None):
        self._name = name
        self._command = command
        self._args = args
        self._env = env
        self._request_handler = request_handler
        self._proc: subprocess.Popen | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, tuple[threading.Event, dict]] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        argv, flags = self._resolve()
        # stdio 按 UTF-8 传输；Python 子进程默认 locale 编码会误解码，配置 env 可覆盖
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", **self._env}
        try:
            self._proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                env=env, creationflags=flags)
        except OSError as exc:
            raise McpError(f"启动失败：{exc}") from exc
        threading.Thread(target=self._read_loop, daemon=True,
                         name=f"mcp-{self._name}-read").start()
        threading.Thread(target=self._stderr_loop, daemon=True,
                         name=f"mcp-{self._name}-stderr").start()

    def _resolve(self) -> tuple[list[str], int]:
        if os.name != "nt":
            return [self._command, *self._args], 0
        found = shutil.which(self._command) or self._command
        if found.lower().endswith((".bat", ".cmd")):
            return ["cmd", "/c", found, *self._args], _CREATE_NO_WINDOW
        return [found, *self._args], _CREATE_NO_WINDOW

    def request(self, method: str, params: dict, timeout: float) -> dict:
        if not self.alive:
            raise McpError("server 进程未运行")
        req_id = next(self._ids)
        event = threading.Event()
        box: dict = {}
        with self._lock:
            self._pending[req_id] = (event, box)
        try:
            self._send({"jsonrpc": "2.0", "id": req_id,
                        "method": method, "params": params})
            if not event.wait(timeout):
                raise McpError(f"{method} 等待响应超时（{timeout:g}s）")
        finally:
            with self._lock:
                self._pending.pop(req_id, None)
        if "error" in box:
            raise McpError(str(box["error"]))
        return box.get("result") or {}

    def notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _send(self, message: dict) -> None:
        self._send_to(self._proc, message)

    def _send_to(self, proc, message: dict) -> None:
        if proc is None or proc.stdin is None:
            raise McpError("server 进程未运行")
        line = json.dumps(message, ensure_ascii=False) + "\n"
        with self._write_lock:
            if self._proc is not proc:
                raise McpError("server 连接已更换，丢弃旧请求回复")
            try:
                proc.stdin.write(line)
                proc.stdin.flush()
            except (OSError, ValueError) as exc:
                raise McpError(f"写入 server 失败：{exc}") from exc

    def _read_loop(self) -> None:
        proc = self._proc
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning(f"[MCP] {self._name} 输出非 JSON 行：{line[:200]}")
                    continue
                reply = lambda payload, p=proc: self._send_to(p, payload)
                self._dispatch(message, reply)
        except (OSError, ValueError):
            pass
        finally:
            if self._proc is proc or self._proc is None:
                self._fail_pending("server 进程已退出")

    def _dispatch(self, message: dict, reply=None) -> None:
        if _serve_inbound(message, self._request_handler,
                          reply or self._send, self._name):
            return
        if "method" in message:
            _log_notification(self._name, message["method"])
            return
        req_id = message.get("id")
        with self._lock:
            pending = self._pending.get(req_id)
        if pending is None:
            return
        event, box = pending
        if "error" in message:
            err = message["error"] or {}
            box["error"] = err.get("message") or str(err)
        else:
            box["result"] = message.get("result")
        event.set()

    def _stderr_loop(self) -> None:
        proc = self._proc
        try:
            for line in proc.stderr:
                text = line.rstrip()
                if text:
                    logger.info(f"[MCP] {self._name} stderr：{text}")
        except (OSError, ValueError):
            pass

    def _fail_pending(self, reason: str) -> None:
        with self._lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for event, box in pending:
            box.setdefault("error", reason)
            event.set()


class HttpTransport:
    """streamable HTTP：POST JSON-RPC，响应为 JSON 或 SSE 流。"""

    def __init__(self, name: str, url: str, headers: dict[str, str],
                 request_handler=None):
        self._name = name
        self._url = url
        self._headers = headers
        self._request_handler = request_handler
        self._ids = itertools.count(1)
        self._session_id = ""
        self._session_generation = 0
        self.protocol_version = ""
        self._client = httpx.Client(follow_redirects=True)

    @property
    def alive(self) -> bool:
        return True

    def start(self) -> None:
        pass

    def request(self, method: str, params: dict, timeout: float) -> dict:
        req_id = next(self._ids)
        message = {"jsonrpc": "2.0", "id": req_id,
                   "method": method, "params": params}
        return self._post(message, req_id, timeout)

    def notify(self, method: str, params: dict) -> None:
        self._post({"jsonrpc": "2.0", "method": method, "params": params},
                   None, 10.0)

    def close(self) -> None:
        self._client.close()

    def reset_session(self) -> None:
        self._session_id = ""
        self._session_generation += 1

    def _request_headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json, text/event-stream",
                   "Content-Type": "application/json", **self._headers}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        if self.protocol_version in ("2025-06-18", "2025-11-25"):
            headers["MCP-Protocol-Version"] = self.protocol_version
        return headers

    def _post(self, message: dict, req_id, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        had_session = bool(self._session_id)
        generation = self._session_generation
        request_headers = self._request_headers()
        try:
            with self._client.stream(
                    "POST", self._url, json=message,
                    headers=request_headers,
                    timeout=httpx.Timeout(timeout)) as response:
                session = response.headers.get("Mcp-Session-Id")
                if session:
                    self._session_id = session
                if response.status_code == 404 and had_session:
                    raise SessionExpiredError("session 已失效")
                if response.status_code >= 400:
                    response.read()
                    raise McpError(f"HTTP {response.status_code}")
                if req_id is None:
                    response.read()
                    return {}
                content_type = response.headers.get("Content-Type", "")
                if "text/event-stream" in content_type:
                    reply_session = session or request_headers.get("Mcp-Session-Id", "")
                    reply_headers = dict(request_headers)
                    if reply_session:
                        reply_headers["Mcp-Session-Id"] = reply_session
                    return self._read_sse(
                        response, req_id, deadline,
                        reply_headers=reply_headers, reply_session=reply_session,
                        reply_generation=generation)
                chunks = []
                for chunk in response.iter_bytes():
                    if time.monotonic() > deadline:
                        raise McpError("等待响应超时")
                    chunks.append(chunk)
                return self._result_of(
                    json.loads(b"".join(chunks)), req_id)
        except httpx.HTTPError as exc:
            raise McpError(f"HTTP 请求失败：{exc}") from exc

    def _read_sse(self, response, req_id, deadline: float, *,
                  reply_headers: dict | None = None,
                  reply_session: str = "",
                  reply_generation: int | None = None) -> dict:
        data_lines: list[str] = []
        headers = (dict(reply_headers) if reply_headers is not None
                   else self._request_headers())

        def reply_to_server(payload: dict) -> None:
            self._post_reply(payload, deadline, headers, reply_session,
                             reply_generation)

        for line in response.iter_lines():
            if time.monotonic() > deadline:
                raise McpError("等待响应超时")
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
                continue
            if line.strip() or not data_lines:
                continue
            payload = "\n".join(data_lines)
            data_lines = []
            try:
                message = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if _serve_inbound(message, self._request_handler,
                              reply_to_server, self._name):
                continue
            if "method" in message:
                _log_notification(self._name, message["method"])
                continue
            if message.get("id") == req_id and "method" not in message:
                return self._result_of(message, req_id)
        raise McpError("SSE 流结束仍未收到响应")

    def _post_reply(self, reply: dict, deadline: float, headers: dict,
                    session: str, generation: int | None = None) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            logger.warning(f"[MCP] {self._name} 授权回执超过原调用截止时间，未发送")
            return
        if generation is not None and generation != self._session_generation:
            logger.warning(f"[MCP] {self._name} 授权回执所属会话已重建，未发送")
            return
        if self._session_id != session:
            logger.warning(f"[MCP] {self._name} 授权回执所属会话已失效，未发送")
            return
        try:
            response = self._client.post(
                self._url, json=reply, headers=headers,
                timeout=httpx.Timeout(min(10.0, remaining)))
        except (httpx.HTTPError, RuntimeError) as exc:
            logger.warning(f"[MCP] {self._name} 回响应失败：{exc}")
            return
        if response.status_code >= 400:
            logger.warning(
                f"[MCP] {self._name} 回响应失败：HTTP {response.status_code}")
        else:
            logger.info(f"[MCP] {self._name} 服务端请求回执已送达")

    @staticmethod
    def _result_of(message: dict, req_id) -> dict:
        if not isinstance(message, dict) or message.get("id") != req_id:
            raise McpError("响应 id 不匹配")
        if "error" in message:
            err = message["error"] or {}
            raise McpError(str(err.get("message") or err))
        return message.get("result") or {}


class McpClient:
    """一个 server 的连接：握手、工具列表、工具调用。"""

    def __init__(self, cfg, request_handler=None):
        self.cfg = cfg
        self.server_info: dict = {}
        self.protocol_version = ""
        self._request_handler = request_handler
        self._guard_lock = threading.Lock()
        self._active_guards: set[ApprovalGuard] = set()
        if cfg.url:
            self._transport = HttpTransport(cfg.name, cfg.url, cfg.headers,
                                            request_handler=request_handler)
            self._versions = _HTTP_VERSIONS
        else:
            self._transport = StdioTransport(
                cfg.name, cfg.command, cfg.args, cfg.env,
                request_handler=request_handler)
            self._versions = _STDIO_VERSIONS

    @property
    def alive(self) -> bool:
        return self._transport.alive

    def connect(self) -> None:
        self._transport.start()
        self._initialize()

    def reconnect(self, timeout: float | None = None) -> None:
        """stdio 进程重启或 HTTP session 重建后重新握手；失败关闭传输。"""
        self._invalidate_approvals()
        try:
            if isinstance(self._transport, HttpTransport):
                self._transport.reset_session()
            else:
                self._transport.close()
                self._transport.start()
            self._initialize(timeout)
        except Exception:
            if not isinstance(self._transport, HttpTransport):
                self._transport.close()
            raise

    def _initialize(self, timeout: float | None = None) -> None:
        capabilities = ({"elicitation": {"form": {}}}
                        if self._request_handler else {})
        result = self._transport.request("initialize", {
            "protocolVersion": CLIENT_PROTOCOL_VERSION,
            "capabilities": capabilities,
            "clientInfo": {"name": "koishi-ai-pet",
                           "version": _client_version()},
        }, timeout if timeout is not None else self.cfg.connect_timeout_s)
        version = str(result.get("protocolVersion") or "")
        if version not in self._versions:
            raise McpError(f"不支持的协议版本：{version or '未返回'}")
        self.protocol_version = version
        self.server_info = result.get("serverInfo") or {}
        if isinstance(self._transport, HttpTransport):
            self._transport.protocol_version = version
        self._transport.notify("notifications/initialized", {})

    def list_tools(self) -> list[dict]:
        tools: list[dict] = []
        cursor = ""
        while True:
            params = {"cursor": cursor} if cursor else {}
            try:
                result = self._transport.request(
                    "tools/list", params, self.cfg.connect_timeout_s)
            except SessionExpiredError:
                self.reconnect()
                result = self._transport.request(
                    "tools/list", params, self.cfg.connect_timeout_s)
            tools.extend(result.get("tools") or [])
            cursor = str(result.get("nextCursor") or "")
            if not cursor:
                return tools

    def call_tool(self, name: str, arguments: dict, timeout: float,
                  approval_guard: ApprovalGuard | None = None) -> dict:
        deadline = time.monotonic() + timeout
        guard = approval_guard if approval_guard is not None else ApprovalGuard()
        guard.deadline = deadline
        if not guard.valid():
            raise McpError("工具调用已取消，未发送请求")
        with self._guard_lock:
            self._active_guards.add(guard)
        try:
            try:
                return self._transport.request(
                    "tools/call", {"name": name, "arguments": arguments}, timeout)
            except SessionExpiredError:
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    self.reconnect(timeout=remaining)
                raise McpError("session 已失效，请重试") from None
        finally:
            guard.invalidate()
            with self._guard_lock:
                self._active_guards.discard(guard)

    def close(self) -> None:
        self._invalidate_approvals()
        self._transport.close()

    def _invalidate_approvals(self) -> None:
        with self._guard_lock:
            guards = tuple(self._active_guards)
        for guard in guards:
            guard.invalidate()

    def approval_window(self) -> tuple[Callable[[], bool], float | None] | None:
        """当前 tools/call 的授权有效期与截止时间；没有在途调用返回 None。"""
        with self._guard_lock:
            guards = tuple(self._active_guards)
        if not guards:
            return None
        deadlines = [g.deadline for g in guards if g.deadline is not None]
        deadline = min(deadlines) if deadlines else None

        def valid() -> bool:
            if deadline is not None and time.monotonic() >= deadline:
                return False
            return all(guard.valid() for guard in guards)

        return valid, deadline
