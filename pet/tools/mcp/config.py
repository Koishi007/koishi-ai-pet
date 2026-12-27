"""MCP server 配置读取与校验：非法条目跳过并保留失败原因。"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_CONFIRM_MODES = ("annotations", "always", "never")
RESERVED_NAME = "mcp"


@dataclass
class ServerConfig:
    """一个 MCP server 的配置；error 非空表示校验未通过，不参与连接。"""

    name: str
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    timeout_s: float = 30.0
    connect_timeout_s: float = 30.0
    confirm: str = "annotations"
    confirm_required: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    guide: str = ""
    error: str = ""

    @property
    def transport(self) -> str:
        return "http" if self.url else "stdio"


def _expand(value: str, server: str) -> str:
    """展开 ${VAR}，未定义的变量按空串处理。"""
    def replace(match: re.Match) -> str:
        var = match.group(1)
        if var not in os.environ:
            logger.warning(f"[MCP] {server} 引用的环境变量 {var} 未定义")
        return os.environ.get(var, "")
    return _VAR_RE.sub(replace, value)


def _str_map(raw, server: str) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): _expand(str(v), server) for k, v in raw.items()}


def _positive_float(raw, default: float) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def parse_servers(raw: dict, taken_names: set[str]) -> list[ServerConfig]:
    """把配置 dict 解析为 ServerConfig 列表，顺序与配置一致。"""
    servers = raw.get("servers") if isinstance(raw, dict) else None
    if not isinstance(servers, dict):
        return []
    result = []
    for name, entry in servers.items():
        result.append(_parse_one(str(name), entry, taken_names))
    return result


def _parse_one(name: str, entry, taken_names: set[str]) -> ServerConfig:
    cfg = ServerConfig(name=name)
    if not isinstance(entry, dict):
        cfg.error = "配置条目不是对象"
        return cfg
    cfg.command = str(entry.get("command") or "")
    cfg.url = str(entry.get("url") or "")
    raw_args = entry.get("args") or []
    cfg.args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
    cfg.env = _str_map(entry.get("env"), name)
    cfg.headers = _str_map(entry.get("headers"), name)
    enabled = entry.get("enabled", True)
    cfg.enabled = enabled if isinstance(enabled, bool) else True
    cfg.timeout_s = _positive_float(entry.get("timeout_s"), 30.0)
    cfg.connect_timeout_s = _positive_float(entry.get("connect_timeout_s"), 30.0)
    confirm = str(entry.get("confirm") or "annotations")
    cfg.confirm = confirm if confirm in _CONFIRM_MODES else "annotations"
    raw_required = entry.get("confirm_required") or []
    cfg.confirm_required = ([str(m) for m in raw_required]
                            if isinstance(raw_required, list) else [])
    raw_keywords = entry.get("keywords") or []
    if isinstance(raw_keywords, list):
        cfg.keywords = [text for text in (str(k).strip() for k in raw_keywords)
                        if text]
    raw_guide = entry.get("guide")
    if isinstance(raw_guide, str):
        cfg.guide = raw_guide.strip()

    if not _NAME_RE.match(name) or "__" in name or len(name) > 32:
        cfg.error = "server 名不合规"
    elif name == RESERVED_NAME or name in taken_names:
        cfg.error = "server 名与既有工具重名"
    elif bool(cfg.command) == bool(cfg.url):
        cfg.error = "command 与 url 必须恰好出现一个"
    if cfg.error:
        logger.warning(f"[MCP] 跳过 server {name}：{cfg.error}")
    return cfg


def static_tool_names(tools_dir: Path) -> set[str]:
    """pet/tools 下全部子目录名，覆盖排在 mcp 之后注册的插件。"""
    try:
        return {p.name for p in tools_dir.iterdir() if p.is_dir()}
    except OSError:
        return set()


def load_config(path: Path, taken_names: set[str]) -> list[ServerConfig]:
    """读配置文件；不存在或解析失败按无 server 处理。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning(f"[MCP] 配置读取失败：{exc}")
        return []
    return parse_servers(raw, taken_names)
