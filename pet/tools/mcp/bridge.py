"""注册桥接：连接 server、注册工具方法、确认判定与异步回执。"""

from __future__ import annotations

import atexit
import concurrent.futures
import json
import logging
import threading
import time
from dataclasses import dataclass, field

from pet.config import config
from pet.confirm import ConfirmRequest
from pet.tools.context import TOOL_CTX
from pet.tools.mcp.client import McpClient, McpError
from pet.tools.mcp.config import ServerConfig
from pet.tools.mcp.schema import MCP_OUTPUT, args_spec, normalize_method_name, result_output
from pet.tools.output import ToolOutputDefinition

logger = logging.getLogger(__name__)

_INLINE_MAX_S = 20.0
_CONNECT_WORKERS = 4
_BRIEF_LIMIT = 500

_LIST_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": {"type": "string", "x-role": "headline"},
        "body": {"type": "string", "x-role": "body"},
        "data": {"type": "object", "x-role": "data"},
    },
}


@dataclass
class ServerRuntime:
    """一个 server 的运行状态；锁覆盖调用全程与进程重启。"""

    cfg: ServerConfig
    client: McpClient | None = None
    tools: list[dict] = field(default_factory=list)
    status: str = "未连接"
    error: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def connected(self) -> bool:
        return self.client is not None and self.status == "已连接"


def method_timeout(cfg: ServerConfig) -> float:
    """方法超时预算：确认最坏等待加内联窗口加余量。"""
    confirm_budget = (2 * float(config.TERMINAL_CONFIRM_TIMEOUT_S)
                      + float(config.TERMINAL_QUEUE_WAIT_S))
    return confirm_budget + min(_INLINE_MAX_S, cfg.timeout_s) + 5.0


def decide_confirm(cfg: ServerConfig, annotations,
                   method_name: str = "") -> tuple[bool, str, str]:
    """确认判定，返回 (是否确认, level, hint)。confirm_required 优先于 confirm 模式。"""
    ann = annotations if isinstance(annotations, dict) else {}
    destructive = bool(ann.get("destructiveHint"))
    if method_name and method_name in cfg.confirm_required:
        return True, "danger" if destructive else "warn", "配置要求该操作确认"
    if cfg.confirm == "never":
        return False, "", ""
    if cfg.confirm == "always":
        return True, "danger" if destructive else "warn", "配置要求每次确认"
    if destructive:
        return True, "danger", "该工具标记为破坏性操作"
    if ann.get("readOnlyHint"):
        return False, "", ""
    return True, "warn", "该工具未标记为只读"


def register_servers(registry, configs: list[ServerConfig]) -> list[ServerRuntime]:
    """并行连接启用的 server 并注册锚点与各 server 工具。"""
    runtimes = [ServerRuntime(cfg=cfg) for cfg in configs]
    for runtime in runtimes:
        if runtime.cfg.error:
            runtime.status = "配置错误"
            runtime.error = runtime.cfg.error
        elif not runtime.cfg.enabled:
            runtime.status = "已禁用"
    pending = [r for r in runtimes if r.status == "未连接"]
    if pending:
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=_CONNECT_WORKERS) as pool:
            list(pool.map(_connect, pending))

    registry.register("mcp", "外部 MCP server 工具的接入状态",
                      group="mcp", meta=True)
    registry.add_method(
        "mcp", "list_servers", "列出已配置的 MCP server 与连接状态。MCP 工具调用失败、或想确认某个 server 是否可用时先调用此方法看状态与失败原因。",
        handler=lambda: _list_servers(runtimes), args={}, timeout=10.0,
        output=ToolOutputDefinition(schema=_LIST_OUTPUT))
    for runtime in runtimes:
        if runtime.connected:
            _register_server(registry, runtime)
    atexit.register(_close_all, runtimes)
    return runtimes


def _connect(runtime: ServerRuntime) -> None:
    client = None
    try:
        client = McpClient(runtime.cfg)
        client.connect()
        runtime.tools = client.list_tools()
    except Exception as exc:
        runtime.status = "连接失败"
        runtime.error = str(exc)
        logger.warning(f"[MCP] {runtime.cfg.name} 连接失败：{exc}")
        if client is not None:
            client.close()
        return
    runtime.client = client
    runtime.status = "已连接"
    logger.info(f"[MCP] {runtime.cfg.name} 已连接，{len(runtime.tools)} 个工具")


def _register_server(registry, runtime: ServerRuntime) -> None:
    cfg = runtime.cfg
    info = runtime.client.server_info if runtime.client else {}
    description = f"MCP server {info.get('name') or cfg.name}"
    if info.get("version"):
        description += f" {info['version']}"
    registry.register(cfg.name, description, group="mcp", side_effect=True)
    seen: set[str] = set()
    for tool in runtime.tools:
        raw_name = str(tool.get("name") or "")
        method_name = normalize_method_name(cfg.name, raw_name)
        if not method_name or method_name in seen:
            logger.warning(
                f"[MCP] {cfg.name} 跳过工具 {raw_name!r}：名字不合规或重名")
            continue
        seen.add(method_name)
        registry.add_method(
            cfg.name, method_name,
            str(tool.get("description") or raw_name),
            handler=_make_handler(runtime, tool),
            args=args_spec(tool.get("inputSchema")),
            timeout=method_timeout(cfg),
            output=ToolOutputDefinition(schema=MCP_OUTPUT))


def _list_servers(runtimes: list[ServerRuntime]) -> dict:
    rows = [{
        "name": r.cfg.name,
        "transport": r.cfg.transport,
        "status": r.status,
        "error": r.error,
        "tools": len(r.tools) if r.connected else 0,
    } for r in runtimes]
    connected = sum(1 for r in runtimes if r.connected)
    body = "\n".join(
        f"{row['name']}（{row['transport']}）：{row['status']}"
        + (f"，{row['tools']} 个工具" if row["status"] == "已连接" else "")
        + (f"，{row['error']}" if row["error"] else "")
        for row in rows)
    return {"headline": f"{connected}/{len(rows)} 个 MCP server 已连接",
            "body": body, "data": {"servers": rows}}


def _make_handler(runtime: ServerRuntime, tool: dict):
    raw_name = str(tool.get("name") or "")

    def handler(**kwargs):
        need, level, hint = decide_confirm(
            runtime.cfg, tool.get("annotations"), raw_name)
        if need and not _ask_confirm(runtime, raw_name, kwargs, level, hint):
            return {"error": "用户拒绝了这次调用"}
        call_id = TOOL_CTX.current_call_id
        box: dict = {}
        done = threading.Event()
        threading.Thread(
            target=_run_call, args=(runtime, raw_name, kwargs, box, done),
            daemon=True, name=f"mcp-{runtime.cfg.name}-call").start()
        if done.wait(min(_INLINE_MAX_S, runtime.cfg.timeout_s)):
            if "error" in box:
                raise box["error"]
            return box["output"]
        threading.Thread(
            target=_receipt, args=(runtime, raw_name, box, done, call_id),
            daemon=True, name=f"mcp-{runtime.cfg.name}-receipt").start()
        return {"headline": f"{runtime.cfg.name}__{raw_name} 已开始执行",
                "body": "执行完成后汇报结果。"}

    return handler


def _ask_confirm(runtime: ServerRuntime, raw_name: str, kwargs: dict,
                 level: str, hint: str) -> bool:
    body = json.dumps(kwargs, ensure_ascii=False, indent=2)
    if len(body) > _BRIEF_LIMIT:
        body = body[:_BRIEF_LIMIT] + "\n…"
    request = ConfirmRequest(
        title=f"恋恋想调用 {runtime.cfg.name} 的 {raw_name}",
        body=body,
        body_mono=True,
        meta=f"{runtime.cfg.name} · {runtime.cfg.transport}",
        hint=hint,
        hint_level=level,
        level=level,
        allow_text="仍要执行" if level == "danger" else "",
        enter_allow=False,
        timeout_s=float(config.TERMINAL_CONFIRM_TIMEOUT_S),
        queue_grace_s=float(config.TERMINAL_QUEUE_WAIT_S),
    )
    return TOOL_CTX.confirm(request)


def _run_call(runtime: ServerRuntime, raw_name: str, kwargs: dict,
              box: dict, done: threading.Event) -> None:
    cfg = runtime.cfg
    deadline = time.monotonic() + cfg.timeout_s
    acquired = runtime.lock.acquire(
        timeout=max(0.0, deadline - time.monotonic()))
    try:
        if not acquired:
            raise McpError(f"{cfg.name} 排队超时，未能开始执行")
        client = runtime.client
        if client is None:
            raise McpError(f"{cfg.name} 未连接")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise McpError(f"{cfg.name} 排队超时，未能开始执行")
        if not client.alive:
            try:
                client.reconnect(timeout=remaining)
            except Exception as exc:
                runtime.status = "连接失败"
                runtime.error = str(exc)
                raise
            runtime.status = "已连接"
            runtime.error = ""
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise McpError(f"{cfg.name} 重启后已无执行预算")
        result = client.call_tool(raw_name, kwargs, remaining)
        box["output"] = result_output(cfg.name, raw_name, result)
    except Exception as exc:
        box["error"] = exc if isinstance(exc, McpError) else McpError(str(exc))
        if not cfg.url and runtime.client is not None \
                and not runtime.client.alive:
            runtime.status = "连接失败"
            runtime.error = str(exc)
    finally:
        if acquired:
            runtime.lock.release()
        done.set()


def _receipt(runtime: ServerRuntime, raw_name: str, box: dict,
             done: threading.Event, call_id: str) -> None:
    done.wait()
    if "error" in box:
        brief = f"{runtime.cfg.name}__{raw_name} 执行失败：{box['error']}"
        TOOL_CTX.complete_async(call_id, brief[:_BRIEF_LIMIT], ok=False)
        return
    output = box.get("output") or {}
    if output.get("error"):
        TOOL_CTX.complete_async(
            call_id, str(output["error"])[:_BRIEF_LIMIT], ok=False)
        return
    brief = output.get("headline", "")
    if output.get("body"):
        brief = f"{brief}\n{output['body']}"
    TOOL_CTX.complete_async(call_id, brief[:_BRIEF_LIMIT], ok=True)


def _close_all(runtimes: list[ServerRuntime]) -> None:
    for runtime in runtimes:
        if runtime.client is not None:
            runtime.client.close()
