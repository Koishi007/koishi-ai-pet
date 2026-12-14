"""terminal 元工具：系统命令执行。"""

import os

from pet.config import config
from pet.terminal.runner import get_runner
from pet.tools.context import TOOL_CTX
from pet.tools.output import HEADLINE_SCHEMA, ToolOutputDefinition


TERMINAL_OUTPUT = {
"type": "object",
"required": ["headline"],
"properties": {
    "headline": HEADLINE_SCHEMA,
    "body": {"type": "string", "x-role": "body",
             "description": "标准输出与标准错误，已截断"},
    "exit_code": {"type": "integer", "x-role": "data",
                  "description": "退出码，非零表示命令自己报错"},
    "hint": {"type": "string", "x-role": "hint",
             "description": "下一步该传什么参数"},
},
}


TERMINAL_LIST_OUTPUT = {
"type": "object",
"required": ["headline", "body"],
"properties": {
    "headline": HEADLINE_SCHEMA,
    "body": {"type": "string", "x-role": "body",
             "description": "允许命令、解释器与工作目录根，每行一项"},
    "platform": {"type": "string", "x-role": "data",
                 "description": "Windows / Linux / macOS"},
    "sandbox_root": {"type": "string", "x-role": "data",
                     "description": "模型命令的工作目录根，cwd 只能落在它及其子目录"},
    "allowed": {"type": "array", "x-role": "data",
                "description": "默认命令与额外命令的「程序 + 参数」，附 installed 标记"},
    "interpreters": {"type": "array", "x-role": "data",
                     "description": "一律转询问的解释器名单"},
    "deny_categories": {"type": "array", "x-role": "data",
                        "description": "危险模式覆盖的类别名"},
    "shell_mode": {"type": "boolean", "x-role": "data",
                   "description": "TERMINAL_ALLOW_SHELL 是否开启"},
    "mode": {"type": "string", "x-role": "data",
             "description": "当前档位"},
},
}


SHELL_ARG_VALUES = ["", "pwsh", "cmd"] if os.name == "nt" else ["", "sh", "bash"]


def register(registry):
    """注册终端元工具（TERMINAL_ENABLED=True 时调用）。"""
    runner = get_runner()
    runner.set_confirm(TOOL_CTX.confirm)

    def _run_with_frame(**kw):
        TOOL_CTX.play_action_frame("operate", 0)
        return runner.run(**kw)

    def _list_with_frame(**kw):
        TOOL_CTX.play_action_frame("read", 0)
        return runner.list(**kw)

    registry.register("terminal", "终端命令执行：运行系统命令并返回退出码与输出",
                  group="default", meta=True, side_effect=True)
    registry.add_method(
        tool_name="terminal",
        method_name="run",
        description=(
            "执行一条系统命令并返回退出码与输出。"
            "每条命令都是独立进程，没有 cd，换目录用 cwd 参数。"
            "一次只发一条命令，拿到结果后再决定下一条；按当前档位决定是否需要用户确认"
            "（ask 档逐条询问，auto 档命中免确认清单可直接执行），"
            "被拒绝或返回 busy 时不要重试。"
            "有专用工具可做同一件事时优先用专用工具。"
            "不确定本机允许哪些命令时先调用 terminal__list。"
        ),
        handler=_run_with_frame,
        args={
            "command": {
                "type": "str",
                "required": True,
                "description": "要执行的命令；shell 为空时按参数列表拆分",
            },
            "cwd": {
                "type": "str",
                "required": False,
                "default": "",
                "description": ("工作目录；留空用默认工作目录根，换目录就传它，不要执行 cd。"
                                "可传绝对路径或相对默认根的路径，超出根范围返回 cwd_denied"),
            },
            "timeout": {
                "type": "int",
                "required": False,
                "default": 30,
                "description": "命令超时秒数，0 表示取默认值",
            },
            "shell": {
                "type": "str",
                "required": False,
                "default": "",
                "description": "交给系统 shell 执行，留空表示按参数列表拆分",
                "enum": SHELL_ARG_VALUES,
                "available": lambda: bool(config.TERMINAL_ALLOW_SHELL),
            },
        },
        timeout=runner.method_timeout,
        output=ToolOutputDefinition(schema=TERMINAL_OUTPUT),
    )
    registry.add_method(
        tool_name="terminal",
        method_name="list",
        description=(
            "查询本机终端命令策略：平台、工作目录根、允许命令与安装情况、"
            "一律转询问的解释器、危险模式覆盖的类别。"
            "不确定某条命令是否允许时先调用它。"
        ),
        handler=_list_with_frame,
        args={},
        output=ToolOutputDefinition(schema=TERMINAL_LIST_OUTPUT),
    )

