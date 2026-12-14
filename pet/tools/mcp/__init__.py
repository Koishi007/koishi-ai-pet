"""MCP 客户端工具：把外部 MCP server 的工具注册进工具系统。"""

from pathlib import Path

from pet.tools.mcp.bridge import register_servers
from pet.tools.mcp.config import load_config, static_tool_names

TOOL_NAME = "mcp"
TOOL_DESCRIPTION = "外部 MCP server 工具的接入状态"
TOOL_GROUP = "mcp"


def register(registry):
    here = Path(__file__).parent
    taken = static_tool_names(here.parent) | set(registry.tool_names)
    configs = load_config(here / "config.json", taken)
    register_servers(registry, configs)
