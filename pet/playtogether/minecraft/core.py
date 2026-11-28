"""Minecraft 适配器：观察字段、节奏与收场判定。

只回答游戏语义，不描述界面：面板读写哪些配置由 `panel.py` 自己决定。
本模块零 Qt。
"""

import logging

from pet.config import config

logger = logging.getLogger(__name__)

GAME_ID = "minecraft"
GAME_NAME = "Minecraft"

# 连续观察失败多少次算状态不可读
OBSERVE_FAIL_LIMIT = 3


def observe(client) -> dict:
    """读桥的状态缓存，返回 {headline, body, data}。

    不阻塞：桥的 `state` op 读的是它自己维护的缓存，不产生游戏网络往返。
    """
    try:
        data = client.call("state", {})
    except Exception as e:
        logger.warning(f"[minecraft] observe failed: {e}")
        raise
    position = data.get("position") or {}
    health = data.get("health")
    food = data.get("food")
    headline = data.get("headline") or "状态已读取"
    body_parts = []
    if position:
        body_parts.append(
            f"坐标 {position.get('x')}, {position.get('y')}, {position.get('z')}")
    if health is not None:
        body_parts.append(f"血量 {round(health)}/20")
    if food is not None:
        body_parts.append(f"饥饿 {round(food)}/20")
    task = data.get("task")
    if task:
        body_parts.append(f"正在 {task.get('op')}（{task.get('state')}）")
    return {
        "headline": headline,
        "body": "，".join(body_parts),
        "data": data,
    }


def scene_text(observation: dict) -> str:
    """实时场面注入：关键数值拼成一段文本，供 user 段使用。

    位置与血量的当前值比历史值重要，因此走注入而不是历史。
    """
    data = observation.get("data") or {}
    lines = [f"[实时场面] {GAME_NAME}"]
    position = data.get("position") or {}
    if position:
        lines.append(
            f"坐标 ({position.get('x')}, {position.get('y')}, {position.get('z')})")
    if data.get("health") is not None:
        lines.append(f"血量 {round(data['health'])}/20")
    if data.get("food") is not None:
        lines.append(f"饥饿 {round(data['food'])}/20")
    task = data.get("task")
    if task:
        lines.append(f"正在 {task.get('op')}（{task.get('state')}）")
    else:
        lines.append("当前没有进行中的动作")
    entities = data.get("entities") or []
    if entities:
        names = "、".join(f"{e.get('name')}({e.get('distance')}格)" for e in entities[:5])
        lines.append(f"附近：{names}")
    inventory = data.get("inventory") or []
    if inventory:
        items = "、".join(f"{i.get('name')}×{i.get('count')}" for i in inventory[:8])
        lines.append(f"背包：{items}")
    return "\n".join(lines)


def next_delay(last: dict) -> float:
    """距下次唤醒秒数。桥事件到达会把它压到最短档。

    动作在跑时不抢决策：等 `task_done` 事件唤醒即可。
    """
    if last.get("event_pending"):
        return config.PLAY_WAKE_S
    task = last.get("task") or {}
    if task.get("state") == "running":
        return config.PLAY_TASK_POLL_S
    return config.PLAY_IDLE_S


def terminal(last: dict) -> str | None:
    """返回非空即收场，字符串是原因。"""
    if last.get("bridge_gone"):
        return "控制面消失"
    if last.get("reconnect_exhausted"):
        return "与游戏断开"
    if int(last.get("observe_failures") or 0) >= OBSERVE_FAIL_LIMIT:
        return "状态不可读"
    return None
