"""可被 LLM 调用的动作定义。"""

import math
from dataclasses import dataclass, field
from typing import List

from pet.config import config

__all__ = [
    "ActionDef", "REGISTRY", "ACTION_NAMES",  # noqa: F822  惰性导出，由 __getattr__ 提供
    "EDGE_ACTION_NAMES", "edge_asset",
    "target_sequence_duration", "min_action_count", "default_duration",
    "has_duration", "duration_range", "generate_action_section",
]


# 贴边可用动作：素材 <name>_edge，左右两侧共用同一套帧；动作表由 generate_action_section(exclude=...) 过滤得到
EDGE_ACTION_NAMES = frozenset({
    "sleep", "thinking", "shy", "confuse",
    "embarrassed", "dejected", "finger_heart", "shake_arms",
})


def edge_asset(name: str) -> str:
    """动作对应的贴边素材名。"""
    return f"{name}_edge"


# 动作时长参数定义：(名称, 最小秒数, 占 target_sequence_duration 的比例)
_DURATION_ACTION_DEFS = {
    "sit":          (10, 0.4),
    "daze":         (10, 0.4),
    "thinking":     ( 5, 0.2),
    "sleep":        (10, 0.4),
    "calling":      ( 5, 0.2),
    "finger_heart": ( 1, 0.01),
    "bathing":      ( 20, 0.5),
    "waiting":      ( 5, 0.2),
    "sway_up":      ( 6, 0.02),
}

# 动作序列总时长占调度间隔的比例
_SEQUENCE_RATIO = 0.9


def target_sequence_duration() -> int:
    """动作序列的目标总时长（秒），基于调度间隔动态计算。"""
    mid_s = config.SCHEDULER_MID_MS / 1000
    return int(mid_s * _SEQUENCE_RATIO)


def min_action_count() -> int:
    """动作序列的最少动作数，基于目标总时长动态计算。"""
    return max(4, math.ceil(target_sequence_duration() / config.LLM_ACTION_MIN_DIVISOR))


def default_duration(action: str) -> int:
    """返回某个动作的兜底时长（秒），根据调度间隔动态计算。"""
    if action not in _DURATION_ACTION_DEFS:
        raise KeyError(f"Unknown duration action: {action}")
    floor, ratio = _DURATION_ACTION_DEFS[action]
    return max(floor, int(target_sequence_duration() * ratio))


def has_duration(action: str) -> bool:
    """动作是否带时长参数（需要指定秒数）。"""
    return action in _DURATION_ACTION_DEFS


def duration_range(action: str) -> tuple[int, int]:
    """返回某个动作的时长范围（最小秒, 最大秒），基于调度间隔动态计算。"""
    if action not in _DURATION_ACTION_DEFS:
        raise KeyError(f"Unknown duration action: {action}")
    floor, _ = _DURATION_ACTION_DEFS[action]
    lo = floor
    hi = max(floor + 5, default_duration(action) * 2)
    return lo, hi


@dataclass
class ActionDef:
    name: str
    category: str
    description: str
    params: List[str] = field(default_factory=list)
    usage_example: str = ""


def _build_duration_registry() -> dict[str, ActionDef]:
    """动态构建 REGISTRY，duration 范围与示例按当前调度间隔生成。"""
    result = {
        "drive": ActionDef(
            name="drive",
            category="移动",
            description="骑小电驴",
            params=["direction=left/right", "distance>=0"],
            usage_example="Action: drive right 800",
        ),
        "walk": ActionDef(
            name="walk",
            category="移动",
            description="行走",
            params=["direction=left/right", "distance>=0（按 50px 步进）"],
            usage_example="Action: walk right 800",
        ),
        "bounce": ActionDef(
            name="bounce",
            category="移动",
            description="跳跃",
            params=["direction=left/right", "distance=0-800", "height>0"],
            usage_example="Action: bounce right 400 200",
        ),
        "shake_arms": ActionDef(
            name="shake_arms",
            category="驻留",
            description="开心摇晃手臂",
            params=[],
            usage_example="Action: shake_arms",
        ),
        "look_around": ActionDef(
            name="look_around",
            category="驻留",
            description="张望环顾四周",
            params=[],
            usage_example="Action: look_around",
        ),
        "stretch": ActionDef(
            name="stretch",
            category="驻留",
            description="睡醒起身后伸懒腰",
            params=[],
            usage_example="Action: stretch",
        ),
        "fishing": ActionDef(
            name="fishing",
            category="驻留",
            description="钓鱼，说不定能钓到鱼",
            params=[],
            usage_example="Action: fishing",
        ),
        "rotate": ActionDef(
            name="rotate",
            category="驻留",
            description="开心地原地转圈",
            params=[],
            usage_example="Action: rotate",
        ),
        "confuse": ActionDef(
            name="confuse",
            category="驻留",
            description="看到或听到奇怪事情的疑惑",
            params=[],
            usage_example="Action: confuse",
        ),
        "embarrassed": ActionDef(
            name="embarrassed",
            category="驻留",
            description="做错事后的尴尬",
            params=[],
            usage_example="Action: embarrassed",
        ),
        "shy": ActionDef(
            name="shy",
            category="驻留",
            description="双手捧脸表达害羞",
            params=[],
            usage_example="Action: shy",
        ),
        "dejected": ActionDef(
            name="dejected",
            category="驻留",
            description="失落，情绪低落地蹲着",
            params=[],
            usage_example="Action: dejected",
        ),
        "hug": ActionDef(
            name="hug",
            category="驻留",
            description="张开双手求抱抱",
            params=[],
            usage_example="Action: hug",
        ),
        "stare": ActionDef(
            name="stare",
            category="驻留",
            description="盯着看，专注地注视某处",
            params=[],
            usage_example="Action: stare",
        ),
        "cheer": ActionDef(
            name="cheer",
            category="驻留",
            description="给用户加油打气",
            params=[],
            usage_example="Action: cheer",
        ),
        "hum": ActionDef(
            name="hum",
            category="驻留",
            description="哼着歌左右摇晃",
            params=[],
            usage_example="Action: hum",
        ),
        "sneeze": ActionDef(
            name="sneeze",
            category="驻留",
            description="不经意地打个喷嚏",
            params=[],
            usage_example="Action: sneeze",
        ),
    }

    # 动态生成带 duration 参数的动作
    for name in _DURATION_ACTION_DEFS:
        lo, hi = duration_range(name)
        dur = default_duration(name)
        desc_map = {
            "sit": "坐下",
            "daze": "神游发呆，什么都不想地放空",
            "sleep": "睡觉",
            "thinking": "沉思",
            "calling": "给用户打电话，也许能让用户注意你关心你陪你玩",
            "finger_heart": "表达喜欢的比心",
            "bathing": "放松地泡澡",
            "waiting": "举着沙漏等待，等人回复或等一段时间过去",
            "sway_up": "开心地高举双手左右摇摆",
        }
        result[name] = ActionDef(
            name=name,
            category="驻留",
            description=desc_map[name],
            params=[f"{lo}-{hi}秒"],
            usage_example=f"Action: {name} {dur}",
        )

    # 显隐动作放最后，保持 移动→驻留→显隐 的展示顺序
    result["fade_in"] = ActionDef(
        name="fade_in",
        category="显隐",
        description="显示自己的身形",
        params=[],
        usage_example="Action: fade_in",
    )
    result["fade_out"] = ActionDef(
        name="fade_out",
        category="显隐",
        description="突然消失不见",
        params=[],
        usage_example="Action: fade_out",
    )

    return result


def __getattr__(name: str):
    """REGISTRY / ACTION_NAMES 首次访问时构建并缓存，导入期只留定义。"""
    if name == "REGISTRY":
        registry = _build_duration_registry()
        globals()["REGISTRY"] = registry
        return registry
    if name == "ACTION_NAMES":
        names = list(__getattr__("REGISTRY").keys())
        globals()["ACTION_NAMES"] = names
        return names
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """把惰性名字并入 dir()，供 IDE 补全与自省使用。"""
    return sorted(set(globals()) | {"REGISTRY", "ACTION_NAMES"})


def generate_action_section(exclude: list[str] | None = None) -> str:
    """动态生成动作表描述，每次调用时根据当前 config 计算时长范围"""
    # 重新构建 REGISTRY 以反映最新的 config
    registry = _build_duration_registry()
    _exclude = set(exclude or [])
    included = len(registry) - len(_exclude)
    lines = [f"[可用动作] 共 {included} 个"]
    for name, a in registry.items():
        if name in _exclude:
            continue
        if a.params:
            entry = f"- {a.name} [{a.category}] [{' '.join(a.params)}] {a.description}"
        else:
            entry = f"- {a.name} [{a.category}] 无参数 {a.description}"
        # 示例去掉 "Action: " 前缀；无参数动作示例与动作名相同，省略
        ex = a.usage_example
        if ex.startswith("Action: "):
            ex = ex[len("Action: "):]
        if ex and ex != a.name:
            entry += f" | 示例: {ex}"
        lines.append(entry)
    return "\n".join(lines)
