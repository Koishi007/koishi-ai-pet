"""WS 控制桥客户端：子进程拉起、握手、能力发现与事件分发。"""

import asyncio
import json
import logging
import os
import psutil
import queue
import re
import secrets
import subprocess
import threading
logger = logging.getLogger(__name__)

# 桥的 reply 超时；工具方法超时取下限 max(op.timeout, 10) + 5
REPLY_TIMEOUT_S = 10.0
TOOL_TIMEOUT_FLOOR_S = 15.0

READY_PREFIX = "KOISHI_BRIDGE_READY "
PROTOCOL_VERSION = 1

# 握手失败的稳定错误码
CODE_UNAUTHORIZED = "unauthorized"
CODE_VERSION_MISMATCH = "version_mismatch"
CODE_NOT_CONNECTED = "not_connected"

_READY_TIMEOUT_S = 30.0

# WS 握手要等游戏客户端登录并进入世界才收到 ready，远程正版验证常超过 reply 超时
CONNECT_TIMEOUT_S = 90.0

# 启动失败时并入原因的 stderr 尾部行数
_STDERR_TAIL_LINES = 5

# 单帧上限：体素快照 radius=48、height=64 时 base64 约 1.6 MB，默认 1 MiB 会以 1009 关掉连接
MAX_FRAME_BYTES = 4 * 1024 * 1024

# 桥的 stderr 里算真错误的关键字；其余按流水记 debug
_STDERR_ERROR = re.compile(r"\berror\b|\s失败\b|unhandled|rejection|TimeoutError", re.I)


def _looks_like_error(text: str) -> bool:
    """这一行 stderr 是否值得提到 warning。"""
    return bool(_STDERR_ERROR.search(text))


class BridgeError(Exception):
    """桥侧返回的错误；`code` 是稳定标识，`reason` 供日志与界面显示。"""

    def __init__(self, code: str, reason: str = ""):
        super().__init__(f"{code}: {reason}" if reason else code)
        self.code = code
        self.reason = reason


def tool_timeout_for(op_timeout) -> float:
    """工具方法超时：比通道更宽容，且有下限。"""
    try:
        baseline = float(op_timeout)
    except (TypeError, ValueError):
        baseline = REPLY_TIMEOUT_S
    return max(baseline, REPLY_TIMEOUT_S) + 5.0


def bridge_dir(explicit: str = "") -> str:
    """桥目录：显式配置优先，否则按包位置解析仓库内 `game-bridge/`。"""
    if explicit:
        return explicit
    package_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(package_root, "game-bridge")


def _is_bridge_process(proc, target: str) -> bool:
    """命令行带 index.js，且工作目录或命令行落在桥目录下。"""
    cmdline = " ".join(proc.info.get("cmdline") or [])
    if "index.js" not in cmdline:
        return False
    joined = os.path.normcase(cmdline).replace("\\", "/")
    if target in joined:
        return True
    try:
        cwd = os.path.normcase(proc.cwd()).replace("\\", "/")
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    return cwd == target


def reap_stale_bridges(directory: str) -> int:
    """回收遗留的桥进程，返回终止的个数。"""
    target = os.path.normcase(os.path.abspath(directory)).replace("\\", "/")
    killed = 0
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        if proc.info["pid"] == os.getpid():
            continue
        if "node" not in (proc.info.get("name") or "").lower():
            continue
        try:
            if not _is_bridge_process(proc, target):
                continue
            # 父进程还在跑的桥属于另一只桌宠，不能回收
            parent = proc.parent()
            if parent is not None and "python" in (parent.name() or "").lower():
                continue
            proc.terminate()
            proc.wait(timeout=5)
        except psutil.NoSuchProcess:
            continue
        except (psutil.AccessDenied, psutil.TimeoutExpired):
            try:
                proc.kill()
            except psutil.Error:
                continue
        killed += 1
    if killed:
        logger.info(f"[PlaytogetherBridge] 回收遗留桥进程 {killed} 个")
    return killed


def parse_ready_line(line: str) -> dict | None:
    """解析 stdout 的就绪行；不是就绪行返回 None。"""
    if not line.startswith(READY_PREFIX):
        return None
    try:
        payload = json.loads(line[len(READY_PREFIX):])
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or "port" not in payload:
        return None
    return payload


class PlaytogetherBridgeProcess:
    """拉起桥子进程并读出就绪行。"""

    def __init__(self, node: str, directory: str, playtogether: str, settings: dict,
                 token: str | None = None):
        self._node = node
        self._dir = directory
        self._playtogether = playtogether
        self._settings = dict(settings)
        self._token = token or secrets.token_hex(16)
        self._proc: subprocess.Popen | None = None
        self._ready: dict | None = None
        self._stderr_tail: list[str] = []
        self._stderr_thread: threading.Thread | None = None

    @property
    def token(self) -> str:
        return self._token

    @property
    def ready(self) -> dict | None:
        return self._ready

    def start(self, timeout_s: float = _READY_TIMEOUT_S) -> dict:
        """启动子进程并等就绪行；超时或退出即为启动失败。"""
        # token 走环境变量不走命令行：命令行会出现在进程列表里
        env = {**os.environ,
               "KOISHI_BRIDGE_TOKEN": self._token,
               "KOISHI_BRIDGE_GAME": self._playtogether,
               "KOISHI_BRIDGE_SETTINGS": json.dumps(self._settings, ensure_ascii=False)}
        entry = os.path.join(self._dir, "src", "index.js")
        self._proc = subprocess.Popen(
            [self._node, entry, "--port", "0", "--game", self._playtogether],
            cwd=self._dir, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._start_stderr_drain()
        ready = self._read_ready_line(timeout_s)
        if ready is None:
            reason = "桥未在超时内报告就绪行"
            tail = self._stderr_tail_text()
            self.stop()
            raise BridgeError("bridge_start_failed",
                              f"{reason}：{tail}" if tail else reason)
        self._ready = ready
        return ready

    def _start_stderr_drain(self) -> None:
        """常驻排空 stderr；缓冲填满会让子进程阻塞在写，桥假死。"""
        proc = self._proc
        if proc is None or proc.stderr is None:
            return

        def _drain():
            for line in proc.stderr:
                text = line.strip()
                if not text:
                    continue
                # 桥的 stderr 是第三方库的流水，逐行进 debug；异常行才升到 warning
                if _looks_like_error(text):
                    logger.warning(f"[PlaytogetherBridge] {text}")
                else:
                    logger.debug(f"[PlaytogetherBridge] {text}")
                self._stderr_tail.append(text)
                if len(self._stderr_tail) > _STDERR_TAIL_LINES:
                    del self._stderr_tail[0]

        self._stderr_thread = threading.Thread(target=_drain, daemon=True)
        self._stderr_thread.start()

    def _stderr_tail_text(self) -> str:
        return " | ".join(self._stderr_tail[-_STDERR_TAIL_LINES:])

    def _read_ready_line(self, timeout_s: float) -> dict | None:
        """阻塞读 stdout 直到就绪行或进程退出。"""
        holder: queue.Queue = queue.Queue(maxsize=1)

        def _pump():
            proc = self._proc
            if proc is None or proc.stdout is None:
                holder.put(None)
                return
            for line in proc.stdout:
                parsed = parse_ready_line(line.strip())
                if parsed is not None:
                    holder.put(parsed)
                    return
            holder.put(None)

        threading.Thread(target=_pump, daemon=True).start()
        try:
            return holder.get(timeout=timeout_s)
        except queue.Empty:
            return None

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if self._stderr_thread is not None:
            self._stderr_thread.join(timeout=2)
            self._stderr_thread = None
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass


class PlaytogetherBridgeClient:
    """WS 客户端：请求 id 配对、事件分发与重连。"""

    def __init__(self, port: int, token: str):
        self._port = port
        self._token = token
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ws = None
        self._ready_event: threading.Event = threading.Event()
        self._pending: dict[str, dict] = {}
        self._names: dict[int, str] = {}
        self._next_id = 1
        self._lock = threading.Lock()
        self.catalog: list[dict] | None = None
        self.playtogether = ""
        self.closed = False
        self.on_event = None
        # 回执唤醒的执行者：收到 reply 后把唤醒交给它，未设置时直接唤醒
        self.reply_waker = None
        self._handshake_error: BridgeError | None = None
        self._failure: BridgeError | None = None

    def start(self, timeout_s: float = REPLY_TIMEOUT_S) -> list[dict]:
        """连上桥并完成握手，返回游戏 op 全量清单；失败抛出 `BridgeError`。"""
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        if not self._ready_event.wait(timeout_s):
            self.stop()
            raise BridgeError("bridge_start_failed", "握手超时")
        if self._handshake_error is not None:
            error = self._handshake_error
            self.stop()
            raise error
        if self.catalog is None:
            error = self._failure or BridgeError("bridge_start_failed", "握手未完成")
            self.stop()
            raise error
        return self.catalog

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        finally:
            self._loop.close()

    async def _main(self) -> None:
        import websockets

        try:
            async with websockets.connect(f"ws://127.0.0.1:{self._port}",
                                          max_size=MAX_FRAME_BYTES) as ws:
                self._ws = ws
                try:
                    await self._handshake(ws)
                except BridgeError as e:
                    self._handshake_error = e
                    self._ready_event.set()
                    return
                async for raw in ws:
                    self._on_message(raw)
        except Exception as e:
            logger.warning(f"[PlaytogetherBridge] connection ended: {e}")
            self._failure = BridgeError("connection_failed", str(e))
        finally:
            # 只有在握手完成之后断开才算「连接结束」；握手前的失败由 start 报出具体原因
            if self.catalog is None and self._handshake_error is None:
                if self._failure is None:
                    self._failure = BridgeError("bridge_start_failed", "连接在握手前结束")
            self.closed = True
            self._fail_pending(self._failure or BridgeError("disconnected", "桥连接已断开"))
            self._ready_event.set()
            self._ws = None

    async def _handshake(self, ws) -> None:
        request_id = "hello-1"
        await ws.send(json.dumps({
            "type": "hello", "id": request_id,
            "token": self._token, "version": PROTOCOL_VERSION,
        }))
        raw = await asyncio.wait_for(ws.recv(), timeout=REPLY_TIMEOUT_S)
        message = json.loads(raw)
        if not message.get("ok"):
            code = message.get("code") or "handshake_failed"
            raise BridgeError(code, message.get("reason", "") or code)

    def _on_message(self, raw: str) -> None:
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            return
        kind = message.get("type")
        if kind == "event":
            self._on_event(message)
            return
        if kind != "reply":
            return
        request_id = message.get("id", "")
        with self._lock:
            slot = self._pending.pop(request_id, None)
        if slot is None:
            return
        slot["result"] = message
        # 主线程在 wait 上阻塞时排空不会发生，唤醒必须就地完成，否则等满超时
        waker = self.reply_waker
        if waker is None or slot.get("inline"):
            slot["event"].set()
        else:
            waker(slot["event"].set)

    def _on_event(self, message: dict) -> None:
        name = message.get("event", "")
        if name == "ready":
            self.catalog = message.get("catalog") or []
            self.playtogether = message.get("game", "")
            self._ready_event.set()
            return
        if name == "ready_failed":
            self._handshake_error = BridgeError(
                "connect_failed", message.get("headline") or "连接失败")
            self._ready_event.set()
            return
        callback = self.on_event
        if callback is not None:
            try:
                callback(name, message)
            except Exception as e:
                logger.warning(f"[PlaytogetherBridge] event handler failed: {e}")

    def call(self, op: str, args: dict | None = None, timeout_s: float = REPLY_TIMEOUT_S,
             tool_call_id: str = "") -> dict:
        """同步调用一个 op；超时按 `timeout` 错误码抛出。"""
        loop = self._loop
        ws = self._ws
        if loop is None or ws is None or self.closed:
            raise BridgeError("disconnected", "桥连接不可用")
        with self._lock:
            request_id = f"call-{self._next_id}"
            self._next_id += 1
            slot = {"event": threading.Event(), "result": None,
                    "inline": threading.current_thread() is threading.main_thread()}
            self._pending[request_id] = slot

        async def _send():
            await ws.send(json.dumps({
                "type": "call", "id": request_id, "op": op, "args": args or {},
                "tool_call_id": tool_call_id,
            }))

        try:
            asyncio.run_coroutine_threadsafe(_send(), loop).result(timeout=timeout_s)
        except Exception as e:
            with self._lock:
                self._pending.pop(request_id, None)
            raise BridgeError("disconnected", str(e)) from None

        if not slot["event"].wait(timeout_s):
            with self._lock:
                self._pending.pop(request_id, None)
            raise BridgeError("timeout", op)
        message = slot["result"] or {}
        if not message.get("ok"):
            raise BridgeError(message.get("code", "op_failed"), message.get("reason", ""))
        return message.get("data") or {}

    def _fail_pending(self, error: BridgeError) -> None:
        with self._lock:
            slots = list(self._pending.values())
            self._pending.clear()
        waker = self.reply_waker
        for slot in slots:
            slot["result"] = {"ok": False, "code": error.code, "reason": error.reason}
            if waker is None or slot.get("inline"):
                slot["event"].set()
            else:
                waker(slot["event"].set)

    def stop(self) -> None:
        """关闭连接；WS 那条循环随上下文管理器退出。"""
        loop = self._loop
        ws = self._ws
        self.closed = True
        if loop is not None and ws is not None:
            try:
                asyncio.run_coroutine_threadsafe(ws.close(), loop).result(timeout=5)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
