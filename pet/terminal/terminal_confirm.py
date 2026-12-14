"""命令确认请求：命令字段与展示字段推导，展示契约见 pet.confirm。"""

from dataclasses import dataclass, field
from html import escape

from pet import theme
from pet.confirm import ConfirmRequest as _BaseRequest
from pet.terminal import core

ALLOW_DANGER_TEXT = "仍要执行"


@dataclass
class ConfirmRequest(_BaseRequest):
    """一条待确认命令：Runner 填充命令字段，展示字段在构造时推导。"""

    command: str = ""
    argv: list[str] = field(default_factory=list)
    builtin: str = ""
    routed: list[str] = field(default_factory=list)
    cwd: str = ""
    shell_mode: str = ""
    source: str = "model"
    matched_patterns: list[str] = field(default_factory=list)
    reason: str = ""
    untrusted: bool = False

    def __post_init__(self):
        self.title = "恋恋想执行一条命令"
        command = core.display_argv(self.routed or self.argv)
        self.body = "$ " + command
        self.body_html = (
            f'<span style="color:{theme.PRIMARY_DEEP};font-weight:700">$</span> '
            + escape(command).replace("\n", "<br/>"))
        self.body_mono = True
        self.meta = self._meta_text()
        self.hint, self.hint_level = self._hint()
        danger = bool(self.matched_patterns)
        warn = self.untrusted or bool(self.shell_mode) \
            or self.reason == "cmd_meta"
        self.level = "danger" if danger else "warn" if warn else ""
        self.allow_text = ALLOW_DANGER_TEXT if danger else ""
        self.enter_allow = not (
            danger or self.untrusted or self.shell_mode
            or self.reason == "cmd_meta")

    def _meta_text(self) -> str:
        parts = ["恋恋" if self.source == "model" else "用户"]
        if self.cwd:
            parts.append(self.cwd)
        parts.append(f"超时 {int(self.timeout_s)}s")
        if self.builtin:
            parts.append(f"内建 {self.builtin}")
        if self.shell_mode:
            parts.append(f"整条交给 shell（{self.shell_mode}）")
        return " · ".join(parts)

    def _hint(self) -> tuple[str, str]:
        if self.matched_patterns:
            return "命中危险规则：" + "、".join(self.matched_patterns), "danger"
        if self.untrusted:
            return "程序来自可写目录", "warn"
        if self.shell_mode:
            return "整条命令交给 shell，不做程序解析", "warn"
        if self.reason == "cmd_meta":
            return "参数含 shell 元字符，可能执行第二条命令", "warn"
        return "", ""
