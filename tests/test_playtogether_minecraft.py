"""Minecraft 适配器：观察字段、实时场面、节奏与收场判定。"""

from pet.playtogether.minecraft.core import (
    OBSERVE_FAIL_LIMIT, MinecraftAdapter,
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

SETTINGS = {
    "min_turn_gap_ms": 1500,
    "inbox_cap": 120,
    "context_entries": 150,
    "context_tokens": 16384,
    "context_groups": 30,
    "wake_s": 2.0,
    "task_poll_s": 8.0,
    "idle_s": 20.0,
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


def make_adapter(client=None, settings=None):
    adapter = MinecraftAdapter()
    adapter.connect(settings or dict(SETTINGS), client or FakeClient())
    return adapter


class TestObserve:
    def test_returns_three_fields(self):
        out = make_adapter().observe()
        assert set(out) == {"headline", "body", "data"}
        assert out["headline"] == STATE["headline"]

    def test_reads_state_op_not_game_network(self):
        client = FakeClient()
        make_adapter(client).observe()
        assert client.calls == ["state"]

    def test_body_carries_key_numbers(self):
        body = make_adapter().observe()["body"]
        assert "64" in body and "18" in body and "15" in body

    def test_failure_propagates_for_caller_to_count(self):
        import pytest

        adapter = make_adapter(FakeClient(raises=RuntimeError("bridge down")))
        with pytest.raises(RuntimeError):
            adapter.observe()


class TestSceneText:
    def test_includes_position_health_and_task(self):
        adapter = make_adapter()
        text = adapter.scene_text(adapter.observe())
        assert "[实时场面]" in text
        assert "64" in text
        assert "18" in text
        assert "没有进行中的动作" in text

    def test_running_task_reported(self):
        adapter = make_adapter(FakeClient(dict(STATE, task={"op": "goto", "state": "running"})))
        text = adapter.scene_text(adapter.observe())
        assert "goto" in text and "running" in text

    def test_entities_and_inventory_listed(self):
        adapter = make_adapter()
        text = adapter.scene_text(adapter.observe())
        assert "zombie" in text
        assert "oak_log" in text


class TestRhythm:
    def test_event_pending_uses_wake(self):
        adapter = make_adapter()
        assert adapter.next_delay({"event_pending": True}) == SETTINGS["wake_s"]

    def test_running_task_uses_poll(self):
        adapter = make_adapter()
        assert adapter.next_delay({"task": {"state": "running"}}) == SETTINGS["task_poll_s"]

    def test_idle_uses_base_interval(self):
        adapter = make_adapter()
        assert adapter.next_delay({}) == SETTINGS["idle_s"]

    def test_event_pending_wins_over_running_task(self):
        adapter = make_adapter()
        delay = adapter.next_delay({"event_pending": True,
                                    "task": {"state": "running"}})
        assert delay == SETTINGS["wake_s"]

    def test_quota_comes_from_game_settings(self):
        adapter = make_adapter()
        assert adapter.min_turn_gap_ms() == SETTINGS["min_turn_gap_ms"]
        assert adapter.inbox_cap() == SETTINGS["inbox_cap"]
        assert adapter.context_quota()["groups"] == SETTINGS["context_groups"]

    def test_urgent_window_only_covers_high_frequency_events(self):
        adapter = make_adapter()
        assert adapter.urgent_gap_ms("hurt") > 0
        assert adapter.urgent_gap_ms("targeted") > 0
        assert adapter.urgent_gap_ms("death") == 0
        assert adapter.urgent_gap_ms("chat") == 0
        assert adapter.urgent_gap_ms("task_done") == 0

    def test_rhythm_reads_bridge_cache(self):
        client = FakeClient()
        adapter = make_adapter(client)
        adapter.rhythm()
        assert client.calls == ["state"]


class TestTerminal:
    def test_bridge_gone_ends_session(self):
        assert make_adapter().terminal({"bridge_gone": True}) == "控制面消失"

    def test_reconnect_exhausted_ends_session(self):
        assert make_adapter().terminal({"reconnect_exhausted": True}) == "与游戏断开"

    def test_consecutive_observe_failures_end_session(self):
        rhythm = {"observe_failures": OBSERVE_FAIL_LIMIT}
        assert make_adapter().terminal(rhythm) == "状态不可读"

    def test_below_threshold_keeps_running(self):
        rhythm = {"observe_failures": OBSERVE_FAIL_LIMIT - 1}
        assert make_adapter().terminal(rhythm) is None

    def test_healthy_session_does_not_end(self):
        assert make_adapter().terminal({}) is None
