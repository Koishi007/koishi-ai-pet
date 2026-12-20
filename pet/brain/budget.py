"""单次请求的输出预算：固定上限。"""

from pet.config import config

# 单次请求统一使用的输出上限
_BUDGET = 16384


def thinking_active(thinking: bool | None = None) -> bool:
    """本次请求是否带思考：None 跟随全局开关，与请求参数的注入规则同源。"""
    if thinking is None:
        return not config.LLM_THINKING_DISABLED
    return bool(thinking)


def output_budget() -> int:
    """返回单次请求的输出上限。"""
    return _BUDGET
