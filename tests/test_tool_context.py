"""ToolContext 异步完成回执的落库契约。"""

from pet.tools.context import ToolContext

BRIEF = "任务完成"


class _Store:
    available = True

    def __init__(self):
        self.rows = []

    def append(self, type, payload=None, *, group_id=None, refs=None, **kwargs):
        self.rows.append((type, payload, refs))


class _Behavior:
    def __init__(self):
        self.events = _Store()


class _Agent:
    def __init__(self):
        self.behavior = _Behavior()


def _bound():
    agent = _Agent()
    ctx = ToolContext()
    ctx.bind(agent)
    return ctx, agent


class TestCompleteAsync:
    def test_lands_as_tool_result_paired_by_call_id(self):
        ctx, agent = _bound()
        ctx.complete_async("c1", BRIEF)
        assert agent.behavior.events.rows == [
            ("tool_result", {"ok": True, "brief": BRIEF, "final": True},
             {"tool_call_id": "c1"})]

    def test_failure_flag_kept(self):
        ctx, agent = _bound()
        ctx.complete_async("c1", BRIEF, ok=False)
        assert agent.behavior.events.rows[0][1]["ok"] is False

    def test_missing_call_id_writes_nothing(self):
        ctx, agent = _bound()
        assert ctx.complete_async("", BRIEF) is None
        assert agent.behavior.events.rows == []

    def test_unbound_agent_writes_nothing(self):
        ctx = ToolContext()
        assert ctx.complete_async("c1", BRIEF) is None

    def test_store_unavailable_writes_nothing(self):
        ctx, agent = _bound()
        agent.behavior.events.available = False
        assert ctx.complete_async("c1", BRIEF) is None
        assert agent.behavior.events.rows == []
