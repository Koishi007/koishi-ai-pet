"""工具批：全名拆出 serial、同批串行退化、记账不漏。"""

from pet.brain.tool_batch import execute_tool_batch, is_serial, tool_brief
from pet.tools.executor import ToolExecutor
from pet.tools.output import ToolOutputDefinition
from pet.tools.registry import TOOL_REGISTRY

SCHEMA = {"type": "object", "required": ["headline"],
          "properties": {"headline": {"type": "string"}}}


class Recorder:
    def __init__(self):
        self.groups: list = []

    def speak_aside(self, text):
        pass

    def end_aside(self):
        pass

    def record_tool_events(self, group_id, calls, results):
        self.groups.append((group_id, calls, results))


def register(name, handler, serial=False):
    TOOL_REGISTRY.register(name, "probe", serial=serial)
    TOOL_REGISTRY.add_method(name, "value", "value", handler=handler,
                             output=ToolOutputDefinition(schema=SCHEMA))


def cleanup(*names):
    for name in names:
        TOOL_REGISTRY._tools.pop(name, None)


class TestSerialLookup:
    def test_full_name_split_resolves_tool(self):
        register("probe_serial", lambda: {"headline": "ok"}, serial=True)
        try:
            assert is_serial("probe_serial__value") is True
        finally:
            cleanup("probe_serial")

    def test_plain_tool_is_not_serial(self):
        register("probe_plain", lambda: {"headline": "ok"})
        try:
            assert is_serial("probe_plain__value") is False
        finally:
            cleanup("probe_plain")

    def test_unknown_tool_is_not_serial(self):
        assert is_serial("ghost__value") is False

    def test_builtin_game_declares_serial(self):
        assert TOOL_REGISTRY.get_tool("game").serial is True

    def test_pixel_art_register_declares_serial(self):
        """pixel_art 是插件工具，加载后才进注册表；这里断言它的登记声明。"""
        import inspect

        from pet.tools import pixel_art

        source = inspect.getsource(pixel_art.register)
        assert "serial=True" in source


class TestBatchExecution:
    def test_records_one_group_for_whole_batch(self):
        register("probe_a", lambda: {"headline": "a"})
        register("probe_b", lambda: {"headline": "b"})
        recorder = Recorder()
        try:
            calls = [
                {"id": "c1", "name": "probe_a__value", "arguments": "{}"},
                {"id": "c2", "name": "probe_b__value", "arguments": "{}"},
            ]
            results = execute_tool_batch(calls, ToolExecutor(), recorder)
            assert len(results) == 2
            assert len(recorder.groups) == 1
            group_id, call_rows, result_rows = recorder.groups[0]
            assert group_id
            assert [row["id"] for row in call_rows] == ["c1", "c2"]
            assert len(result_rows) == 2
        finally:
            cleanup("probe_a", "probe_b")

    def test_results_keep_model_order(self):
        register("probe_ord", lambda: {"headline": "ok"})
        try:
            calls = [{"id": f"c{i}", "name": "probe_ord__value", "arguments": "{}"}
                     for i in range(3)]
            results = execute_tool_batch(calls, ToolExecutor(), Recorder())
            assert [item.index for item in results] == [0, 1, 2]
            assert [item.call["id"] for item in results] == ["c0", "c1", "c2"]
        finally:
            cleanup("probe_ord")

    def test_serial_tool_runs_sequentially(self):
        """串行工具不得并发：记录同时处于执行中的峰值。"""
        import threading
        import time

        state = {"now": 0, "peak": 0}
        lock = threading.Lock()

        def handler():
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            time.sleep(0.02)
            with lock:
                state["now"] -= 1
            return {"headline": "ok"}

        register("probe_seq", handler, serial=True)
        try:
            calls = [{"id": f"c{i}", "name": "probe_seq__value", "arguments": "{}"}
                     for i in range(3)]
            execute_tool_batch(calls, ToolExecutor(), Recorder())
            assert state["peak"] == 1
        finally:
            cleanup("probe_seq")

    def test_parallel_tool_runs_concurrently(self):
        """对照组：同一批非串行工具会并发，证明上面的峰值判据有效。"""
        import threading
        import time

        state = {"now": 0, "peak": 0}
        lock = threading.Lock()

        def handler():
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            time.sleep(0.02)
            with lock:
                state["now"] -= 1
            return {"headline": "ok"}

        register("probe_par", handler, serial=False)
        try:
            calls = [{"id": f"c{i}", "name": "probe_par__value", "arguments": "{}"}
                     for i in range(3)]
            execute_tool_batch(calls, ToolExecutor(), Recorder())
            assert state["peak"] > 1
        finally:
            cleanup("probe_par")

    def test_unknown_tool_reports_failure_without_raising(self):
        results = execute_tool_batch(
            [{"id": "c1", "name": "ghost__value", "arguments": "{}"}],
            ToolExecutor(), Recorder())
        assert results[0].ok is False
        assert results[0].result.error_code == "unknown_tool"

    def test_aside_spoken_but_not_passed_to_handler(self):
        seen: list = []
        register("probe_aside", lambda **kwargs: (seen.append(kwargs), {"headline": "ok"})[1])
        spoken: list = []
        try:
            calls = [{"id": "c1", "name": "probe_aside__value",
                      "arguments": '{"aside": "我出石头"}'}]
            execute_tool_batch(calls, ToolExecutor(), Recorder(),
                               speak_aside=spoken.append)
            assert spoken == ["我出石头"]
            assert "aside" not in seen[0]
        finally:
            cleanup("probe_aside")


class TestToolBrief:
    def test_failure_uses_error_message(self):
        class _Result:
            ok = False
            error_message = "网络超时"

        assert tool_brief(_Result()) == "网络超时"

    def test_success_prefers_first_line(self):
        class _Result:
            ok = True
            error_message = ""

        assert tool_brief(_Result(), "深圳 晴 29 度\n详情") == "深圳 晴 29 度"

    def test_json_body_degrades_to_generic(self):
        class _Result:
            ok = True
            error_message = ""

        brief = tool_brief(_Result(), '{"temp": 29}')
        assert brief and not brief.startswith("{")
