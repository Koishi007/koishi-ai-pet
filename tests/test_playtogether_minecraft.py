"""Minecraft 适配器：观察字段、实时场面、节奏与收场判定。"""

from pet.config import config
from pet.playtogether.minecraft.core import (
    OBSERVE_FAIL_LIMIT, next_delay, observe, scene_text, terminal,
)

STATE = {
    "headline": "在 (10.5, 64, -3)，血量 18/20",
    "position": {"x": 10.5, "y": 64, "z": -3},
    "health": 18.4,
    "food": 15,
    "task": None,
    "entities": [{"name": "zombie", "kind": "mob", "distance": 4.2}],
    "inventory": [{"name": "oak_log", "count": 12}],
    "chat": [],
}


class FakeClient:
    def __init__(self, data=None, raises=None):
        self.data = data or STATE
        self.raises = raises
        self.calls: list = []

    def call(self, op, args=None, timeout_s=None):
        self.calls.append(op)
        if self.raises:
            raise self.raises
        return self.data


class TestObserve:
    def test_returns_three_fields(self):
        out = observe(FakeClient())
        assert set(out) == {"headline", "body", "data"}
        assert out["headline"] == STATE["headline"]

    def test_reads_state_op_not_game_network(self):
        client = FakeClient()
        observe(client)
        assert client.calls == ["state"]

    def test_body_carries_key_numbers(self):
        body = observe(FakeClient())["body"]
        assert "64" in body and "18" in body and "15" in body

    def test_failure_propagates_for_caller_to_count(self):
        import pytest

        with pytest.raises(RuntimeError):
            observe(FakeClient(raises=RuntimeError("bridge down")))


class TestSceneText:
    def test_includes_position_health_and_task(self):
        text = scene_text(observe(FakeClient()))
        assert "[实时场面]" in text
        assert "64" in text
        assert "18" in text
        assert "没有进行中的动作" in text

    def test_running_task_reported(self):
        state = dict(STATE, task={"op": "goto", "state": "running"})
        text = scene_text(observe(FakeClient(state)))
        assert "goto" in text and "running" in text

    def test_entities_and_inventory_listed(self):
        text = scene_text(observe(FakeClient()))
        assert "zombie" in text
        assert "oak_log" in text


class TestNextDelay:
    def test_event_pending_uses_wake(self):
        assert next_delay({"event_pending": True}) == config.PLAY_WAKE_S

    def test_running_task_uses_poll(self):
        delay = next_delay({"task": {"state": "running"}})
        assert delay == config.PLAY_TASK_POLL_S

    def test_idle_uses_base_interval(self):
        assert next_delay({}) == config.PLAY_IDLE_S

    def test_event_pending_wins_over_running_task(self):
        delay = next_delay({"event_pending": True, "task": {"state": "running"}})
        assert delay == config.PLAY_WAKE_S


class TestTerminal:
    def test_bridge_gone_ends_session(self):
        assert terminal({"bridge_gone": True}) == "控制面消失"

    def test_reconnect_exhausted_ends_session(self):
        assert terminal({"reconnect_exhausted": True}) == "与游戏断开"

    def test_consecutive_observe_failures_end_session(self):
        assert terminal({"observe_failures": OBSERVE_FAIL_LIMIT}) == "状态不可读"

    def test_below_threshold_keeps_running(self):
        assert terminal({"observe_failures": OBSERVE_FAIL_LIMIT - 1}) is None

    def test_healthy_session_does_not_end(self):
        assert terminal({}) is None
