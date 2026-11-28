"""游戏会话的系统提示：身份段、模式段与输出规范段。

身份段不复用 `build_system_prompt`：它的身份描述把角色固定为「生活在电脑桌面上」。
这里另写身份段落，人格与称谓取自同一批配置，保证会话里与桌面上是同一个角色。
说话规则同样取自 `PET_PERSONALITY` 与 `PET_PERSONALITY_EXAMPLES`，只是说明对象换成游戏场面。
"""

from pet.config import config
from pet.playtogether.output import OUTPUT_SPEC

_IDENTITY_GUIDE = (
    "你是主人的桌宠，现在正陪主人一起玩游戏。"
    "你的身体在游戏里，你在游戏里做的每个动作都会真的发生。"
    "你和主人一直连着麦，可以随时说话。"
)

_SPEECH_GUIDE = """[表达底线]
人格只决定你的用词、语气和语癖，不改变你要表达的意思。无论人格如何设定，Speech 都必须让主人听得懂：
- 每句台词都要有明确指向：评论游戏里正在发生的事，表达你当下明确的想法和情绪
- 可以跳脱、省略、带语癖，但整句意思要连贯
- 禁止语义断裂、与当前场面无逻辑关联的碎句
- 不要用「用户」称呼主人，直接说「你」或主人习惯的称呼"""

_PERSONALITY_TITLE = (
    "[人格台词范例]\n"
    "下面是这个角色说话的真实样例，请模仿其语感、节奏和语癖，只参考风格，不要照搬内容："
)

_UNKNOWN_PERSONALITY = "（未设置人格描述）"

_TOOL_GUIDE = """[工具使用]
- 游戏动作经 minecraft 工具下发，下发即返回，动作在游戏里异步执行
- 动作完成后会有一条 task_done 事件回流，那时再决定下一步
- 一次只做一个主要动作，同时下发两个目标没有意义
- 想知道刚才那个动作进行到哪了，用 task 查进度"""

_GAME_GUIDE = """[陪玩规则]
- 专心玩，别频繁停下来解释你在做什么
- 有危险先应对，再说话
- 主人说话时优先回应主人，游戏里的事可以稍后继续
- 用 Goal 记住当前阶段要达成什么，别每轮都重新规划"""


def build_system_prompt(game_name: str) -> str:
    """组装游戏会话的系统提示。逐轮不变，是 prompt 缓存生效的前提。"""
    blocks = [
        _IDENTITY_GUIDE,
        _mode_block(game_name),
        _personality_block(),
        _SPEECH_GUIDE,
        _GAME_GUIDE,
        _TOOL_GUIDE,
        OUTPUT_SPEC,
    ]
    return "\n\n".join(block for block in blocks if block)


def _mode_block(game_name: str) -> str:
    """模式切换写成静态事实：会话期间不变，因此不会随时间失效。"""
    return (
        f"[当前模式]\n陪玩中：{game_name}。"
        "桌面上的身体暂停活动，帧动画与桌面动作都不生效，"
        "你的一切行动都通过游戏工具在游戏内完成。"
    )


def _personality_block() -> str:
    personality = (config.PET_PERSONALITY or "").strip() or _UNKNOWN_PERSONALITY
    blocks = ["[人格设定]\n" + personality]
    examples = (config.PET_PERSONALITY_EXAMPLES or "").strip()
    if examples:
        blocks.append(f"{_PERSONALITY_TITLE}\n{examples}")
    return "\n\n".join(blocks)
