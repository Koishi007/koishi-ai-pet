"""工具框架契约测试：注册表检索、schema 生成、执行器容错。"""

import threading
from types import SimpleNamespace

import pytest

from pet.tools import executor as executor_mod
from pet.tools.meta import terminal as terminal_meta
from pet.tools.context import TOOL_CTX, ToolContext
from pet.tools.executor import ToolCall, ToolExecutor
from pet.tools.output import ToolOutputDefinition
from pet.tools.registry import ToolRegistry

_OUTPUT = ToolOutputDefinition(schema={"type": "object"})


def _echo(text: str = "") -> dict:
    return {"summary": f"echo:{text}", "text": text}


def _boom() -> dict:
    raise RuntimeError("工具炸了")


def _bad_signature(unknown_arg: str = "") -> dict:
    return {"summary": unknown_arg}


# 阻塞在可控事件上：超时判定后由测试主动释放，避免真实 sleep 拖慢套件与线程残留
_slow_gate = threading.Event()


def _slow() -> dict:
    _slow_gate.wait(timeout=5)
    return {"summary": "太慢了"}


def _with_image() -> dict:
    return {"summary": "截图完成", "__image__": "QUJD",
            "__image_mime__": "image/jpeg", "__context__": "已截图"}


def _business_fail() -> dict:
    return {"error": "没做成", "code": "denied"}


def _business_fail_plain() -> dict:
    return {"error": "失败了"}


def _business_fail_with_hint() -> dict:
    return {"error": "关着", "code": "disabled", "hint": "这一轮不要再调用"}


@pytest.fixture
def registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register("demo", "演示工具", group="test")
    reg.add_method("demo", "echo", "回显文本", handler=_echo,
                   args={"text": {"type": "str", "desc": "要回显的文本"}},
                   output=_OUTPUT)
    reg.add_method("demo", "count", "计数",
                   handler=lambda n=1, mode="fast": {"summary": f"n={n}"},
                   args={"n": {"type": "int", "desc": "次数"},
                         "mode": {"type": "str", "desc": "模式",
                                  "enum": ["fast", "slow"], "default": "fast"}},
                   output=_OUTPUT)
    reg.add_method("demo", "boom", "抛异常", handler=_boom, output=_OUTPUT)
    reg.add_method("demo", "bad", "签名不匹配", handler=_bad_signature,
                   args={"other": {"type": "str", "required": True}},
                   output=_OUTPUT)
    reg.add_method("demo", "slow", "慢方法", handler=_slow, timeout=0.05,
                   output=_OUTPUT)
    reg.add_method("demo", "shot", "带图", handler=_with_image, output=_OUTPUT)
    reg.add_method("demo", "fail", "业务失败", handler=_business_fail, output=_OUTPUT)
    reg.add_method("demo", "fail_plain", "业务失败无码", handler=_business_fail_plain,
                   output=_OUTPUT)
    reg.add_method("demo", "fail_hint", "业务失败带提示", handler=_business_fail_with_hint,
                   output=_OUTPUT)
    return reg


@pytest.fixture
def executor(registry, monkeypatch) -> ToolExecutor:
    monkeypatch.setattr(executor_mod, "TOOL_REGISTRY", registry)
    return ToolExecutor()


class TestRegistryLookup:
    def test_get_method_by_double_underscore(self, registry):
        method = registry.get_method("demo__echo")
        assert method is not None
        assert method.handler is _echo

    def test_add_method_requires_output(self, registry):
        with pytest.raises(TypeError):
            registry.add_method("demo", "no_output", "缺少契约", handler=_echo)
        with pytest.raises(ValueError):
            registry.add_method("demo", "no_output", "缺少契约", handler=_echo,
                                output=None)

    def test_missing_separator_returns_none(self, registry):
        assert registry.get_method("demo.echo") is None
        assert registry.get_method("demo") is None

    def test_unknown_tool_returns_none(self, registry):
        assert registry.get_method("nope__echo") is None

    def test_disabled_tool_not_resolvable(self, registry):
        registry.set_enabled("demo", False)
        assert registry.get_method("demo__echo") is None
        assert "demo" in registry.disabled_set
        registry.set_enabled("demo", True)
        assert registry.get_method("demo__echo") is not None

    def test_group_helpers(self, registry):
        assert "test" in registry.get_groups()
        assert [t.name for t in registry.get_tools_by_group("test")] == ["demo"]
        assert registry.get_tool_group("demo") == "test"
        assert registry.get_tool_group("missing") == "default"


class TestToolSearch:
    @staticmethod
    def _body_lines(result) -> list[str]:
        return [line for line in result["body"].splitlines() if line.strip()]

    def test_single_keyword_matches_description(self, registry):
        result = registry.get_method("tool_search__search").handler("演示")
        assert "demo__echo" in result["body"]
        assert result["groups"] == ["test"]
        assert result["hint"]

    def test_full_method_name_is_searchable(self, registry):
        # 模型常直接拿 demo__echo 去搜，整串必须命中
        result = registry.get_method("tool_search__search").handler("demo__echo")
        assert "demo__echo" in result["body"]

    def test_all_terms_must_hit(self, registry):
        registry.register("bili", "B 站：点赞、投币、评论", group="info")
        result = registry.get_method("tool_search__search").handler("点赞 评论")
        assert "bili" in result["body"]
        assert result["groups"] == ["info"]

    def test_partial_terms_fall_back_to_any_term(self, registry):
        registry.register("bili", "B 站：点赞、投币、评论", group="info")
        result = registry.get_method("tool_search__search").handler("点赞 天气")
        assert "bili" in result["body"]
        assert result["groups"] == ["info"]

    def test_separators_split_keywords(self, registry):
        registry.register("bili", "B 站：点赞、投币、评论", group="info")
        result = registry.get_method("tool_search__search").handler("点赞、评论")
        assert "bili" in result["body"]

    def test_whitespace_difference_ignored(self, registry):
        registry.register("bili", "B 站：点赞", group="info")
        result = registry.get_method("tool_search__search").handler("B站")
        assert "bili" in result["body"]

    def test_method_description_is_searchable(self, registry):
        result = registry.get_method("tool_search__search").handler("回显")
        assert "demo__echo" in result["body"]

    def test_no_match_returns_group_catalog(self, registry):
        registry.register("bili", "B 站：点赞、投币、评论", group="info")
        result = registry.get_method("tool_search__search").handler("查无此工具")
        assert result["groups"] == []
        assert "[test]" in result["body"] and "[info]" in result["body"]

    def test_results_capped_per_search(self, registry):
        for i in range(8):
            registry.register(f"t{i}", "天气 查询", group="info")
        result = registry.get_method("tool_search__search").handler("天气")
        assert len(self._body_lines(result)) == 5
        assert result["hint"]

    def test_default_group_never_returned(self, registry):
        assert "tool_search" not in registry.get_method("tool_search__search").handler("工具")["body"]

    def test_disabled_tool_reported_as_closed(self, registry):
        registry.set_enabled("demo", False)
        result = registry.get_method("tool_search__search").handler("演示")
        assert result["groups"] == []
        assert "demo" in result["body"]
        assert "demo" in result["hint"]

    def test_closed_tools_body_matches_headline_count(self, registry):
        for name in ("alpha", "beta", "gamma", "delta"):
            registry.register(name, f"{name} 冷门功能", group="info")
            registry.set_enabled(name, False)
        result = registry.get_method("tool_search__search").handler("冷门")
        lines = [line for line in result["body"].splitlines() if line.strip()]
        assert len(lines) == 3
        assert len(result["headline"].split("：")[-1].split("、")) == 3


class TestRecallOutput:
    @staticmethod
    def _store(rows):
        class Store:
            def search_memories(self, query, limit=5):
                return rows

            def list_memories(self, search="", start_date="", end_date="",
                              page=0, page_size=10):
                return rows, len(rows)

            def format_memory_time(self, value):
                return value

        return Store()

    @staticmethod
    def _patch(monkeypatch, rows):
        monkeypatch.setattr("pet.brain.memory.get_memory_store",
                            lambda: TestRecallOutput._store(rows))
        monkeypatch.setattr(TOOL_CTX, "speech_random",
                            lambda *args, **kwargs: None)

    def test_search_returns_body_lines(self, registry, monkeypatch):
        rows = [{"content": "喜欢猫", "level": "L2", "created_at": "2026-10-01"}]
        self._patch(monkeypatch, rows)
        result = registry.get_method("recall__search").handler("猫")
        assert result["body"] == "[2026-10-01]（L2）喜欢猫"

    def test_browse_returns_body_and_pagination(self, registry, monkeypatch):
        rows = [{"content": "喜欢猫", "level": "L2", "created_at": "2026-10-01"}]
        self._patch(monkeypatch, rows)
        result = registry.get_method("recall__browse").handler(page=1)
        assert result["body"] == "[2026-10-01]（L2）喜欢猫"
        assert result["pagination"]["total_items"] == 1
        assert result["pagination"]["has_next"] is False


class TestToolSpecs:
    """工具声明是与协议无关的结构，外层包装由各 provider 负责。"""

    def test_schema_types_and_required(self, registry):
        tools = registry.to_tool_specs(groups={"test"})
        by_name = {t["name"]: t for t in tools}
        count_schema = by_name["demo__count"]["parameters"]
        assert count_schema["properties"]["n"]["type"] == "integer"
        assert count_schema["properties"]["mode"]["type"] == "string"

    def test_specs_carry_no_protocol_wrapper(self, registry):
        tools = registry.to_tool_specs(groups={"test"})
        assert all("type" not in t or t["type"] == "object" for t in tools)
        assert all("function" not in t for t in tools)

    def test_game_dynamic_args_in_specs(self, registry, monkeypatch):
        game = SimpleNamespace(
            names=lambda: ["猜数字"],
            play_args_schema=lambda: {
                "game_name": {"type": "str", "required": True,
                              "enum": ["猜数字"]},
                "guess": {"type": "int", "required": True},
            })
        monkeypatch.setitem(TOOL_CTX._providers, "game", lambda: game)
        by_name = {t["name"]: t
                   for t in registry.to_tool_specs(groups={"default"})}
        play = by_name["game__play"]["parameters"]["properties"]
        assert play["guess"]["type"] == "integer"
        init = by_name["game__init"]["parameters"]["properties"]
        assert init["game_name"]["enum"] == ["猜数字"]

    def test_default_and_enum_preserved(self, registry):
        tools = registry.to_tool_specs(groups={"test"})
        by_name = {t["name"]: t for t in tools}
        mode = by_name["demo__count"]["parameters"]["properties"]["mode"]
        assert mode["enum"] == ["fast", "slow"]
        assert mode["default"] == "fast"

    def test_items_passthrough_for_array_args(self, registry):
        registry.add_method(
            "demo", "batch", "批量", handler=lambda ops=None: {"summary": "ok"},
            args={"ops": {"type": "list", "required": True,
                          "items": {"type": "object", "required": ["op"],
                                    "properties": {"op": {"type": "string"}}}}},
            output=_OUTPUT)
        tools = registry.to_tool_specs(groups={"test"})
        by_name = {t["name"]: t for t in tools}
        ops = by_name["demo__batch"]["parameters"]["properties"]["ops"]
        assert ops["items"]["required"] == ["op"]
        assert ops["items"]["properties"]["op"]["type"] == "string"

    def test_groups_filter_excludes_other_groups(self, registry):
        registry.register("other", "其他工具", group="other")
        registry.add_method("other", "ping", "ping", handler=lambda: {"summary": "pong"},
                                output=_OUTPUT)
        names = {t["name"] for t in registry.to_tool_specs(groups={"test"})}
        assert "other__ping" not in names
        assert "demo__echo" in names


class TestExecutorRouting:
    def test_unknown_tool(self, executor):
        result = executor.execute([ToolCall("nope__go", {})])[0]
        assert result.ok is False
        assert result.error_code == "unknown_tool"
        assert "nope__go" in result.error_message

    def test_successful_call(self, executor):
        result = executor.execute([ToolCall("demo__echo", {"text": "hi"})])[0]
        assert result.ok is True
        assert result.output_schema is _OUTPUT
        assert result.output["text"] == "hi"

    def test_argument_validation_failure(self, executor):
        result = executor.execute([ToolCall("demo__count", {"n": "不是数字"})])[0]
        assert result.ok is False
        assert result.error_code == "bad_arguments"
        assert "'n'" in result.error_message
        assert "int" in result.error_message and "str" in result.error_message

    def test_type_error_reported_as_signature_mismatch(self, executor):
        # 参数名与 handler 签名不匹配 → handler 抛 TypeError
        result = executor.execute([ToolCall("demo__bad", {"other": "x"})])[0]
        assert result.ok is False
        assert result.error_code == "handler_error"
        assert "other" in result.error_message

    def test_runtime_error_propagated_as_message(self, executor):
        result = executor.execute([ToolCall("demo__boom", {})])[0]
        assert result.ok is False
        assert "工具炸了" in result.error_message

    def test_business_error_maps_code(self, executor):
        result = executor.execute([ToolCall("demo__fail", {})])[0]
        assert result.ok is False
        assert result.error_code == "denied"
        assert result.error_message == "没做成"

    def test_business_error_without_code_falls_back(self, executor):
        result = executor.execute([ToolCall("demo__fail_plain", {})])[0]
        assert result.ok is False
        assert result.error_code == "tool_error"

    def test_business_error_carries_tool_hint(self, executor):
        result = executor.execute([ToolCall("demo__fail_hint", {})])[0]
        assert result.error_code == "disabled"
        assert result.hint == "这一轮不要再调用"

    def test_timeout_reported(self, executor):
        try:
            result = executor.execute([ToolCall("demo__slow", {})])[0]
            assert result.ok is False
            assert result.error_code == "timeout"
            assert "0.05" in result.error_message
        finally:
            _slow_gate.set()  # 释放仍在阻塞的 handler 线程
            _slow_gate.clear()

    def test_output_passed_through_untouched(self, executor):
        """执行器不认识任何魔法键：返回值原样进 output，投影由 output.schema 负责。"""
        result = executor.execute([ToolCall("demo__shot", {})])[0]
        assert result.ok is True
        assert result.meta == {}
        assert "__image__" in result.output

    def test_numeric_string_coerced_to_int(self, executor):
        result = executor.execute([ToolCall("demo__count", {"n": "5", "mode": "fast"})])[0]
        assert result.ok is True
        assert result.output["summary"] == "n=5"

    def test_bool_coerced_to_int(self, executor):
        result = executor.execute([ToolCall("demo__count", {"n": True, "mode": "fast"})])[0]
        assert result.ok is True
        assert result.output["summary"] == "n=1"

    def test_multiple_calls_all_reported(self, executor):
        results = executor.execute([
            ToolCall("demo__echo", {"text": "a"}),
            ToolCall("demo__boom", {}),
        ])
        assert [r.ok for r in results] == [True, False]


class TestArgCoercion:
    """模型常见错型参数：能无损转换就转换，转不动仍报类型错误。"""

    @pytest.mark.parametrize("raw, expected", [
        ("10", 10), (" 7 ", 7), ("3.0", 3), (5.0, 5), (True, 1),
    ])
    def test_int(self, raw, expected):
        assert executor_mod._coerce_arg(raw, "int") == (expected, True)

    @pytest.mark.parametrize("raw", ["3.9", 5.7, "nan", "inf"])
    def test_int_rejects_fraction_and_non_finite(self, raw):
        assert executor_mod._coerce_arg(raw, "int")[1] is False

    def test_float(self):
        assert executor_mod._coerce_arg("3.5", "float") == (3.5, True)
        assert executor_mod._coerce_arg(2, "float") == (2.0, True)
        assert executor_mod._coerce_arg(True, "float") == (1.0, True)

    @pytest.mark.parametrize("raw, expected", [
        ("true", True), ("FALSE", False), ("1", True), ("0", False), (1, True),
    ])
    def test_bool(self, raw, expected):
        assert executor_mod._coerce_arg(raw, "bool") == (expected, True)

    def test_str(self):
        assert executor_mod._coerce_arg(2, "str") == ("2", True)
        assert executor_mod._coerce_arg(True, "str") == ("true", True)

    def test_unconvertible_kept(self):
        assert executor_mod._coerce_arg("不是数字", "int")[1] is False
        assert executor_mod._coerce_arg("也许", "bool")[1] is False
        assert executor_mod._coerce_arg({"a": 1}, "str")[1] is False

    def test_json_string_to_list_and_dict(self):
        assert executor_mod._coerce_arg('[{"op": "point"}]', "list") == (
            [{"op": "point"}], True)
        assert executor_mod._coerce_arg('{"x": 1}', "dict") == ({"x": 1}, True)
        assert executor_mod._coerce_arg('[1, 2', "list")[1] is False
        assert executor_mod._coerce_arg('{"a": 1}', "list")[1] is False
        assert executor_mod._coerce_arg("普通字符串", "list")[1] is False

    def test_bool_not_matched_as_number(self):
        assert executor_mod._match_type(True, int, "int") is False
        assert executor_mod._match_type(True, (int, float), "float") is False
        assert executor_mod._match_type(True, bool, "bool") is True

    def test_int_string_keeps_precision(self):
        assert executor_mod._coerce_arg("9007199254740993", "int") == (9007199254740993, True)

    def test_float_rejects_non_finite(self):
        assert executor_mod._coerce_arg("inf", "float")[1] is False
        assert executor_mod._coerce_arg("nan", "float")[1] is False
        assert executor_mod._coerce_arg(float("inf"), "float")[1] is False


class TestSideEffectDeclaration:
    def test_declared_tools(self, registry):
        registry.register("writer", "写工具", side_effect=True)
        registry.register("reader", "读工具")
        assert registry.is_side_effect("writer__do") is True
        assert registry.is_side_effect("reader__read") is False

    def test_unknown_tool_treated_as_side_effect(self, registry):
        assert registry.is_side_effect("ghost__x") is True


class TestToolContextVision:
    def test_unbound_context_reports_no_vision(self):
        assert ToolContext().has_vision() is False

    @pytest.mark.parametrize("enabled", [True, False])
    def test_vision_follows_behavior(self, enabled):
        ctx = ToolContext()
        ctx.bind(SimpleNamespace(behavior=SimpleNamespace(has_vision=enabled)))
        assert ctx.has_vision() is enabled


class TestBuiltinToolActionFrames:
    """内置（meta）工具 handler 切动作帧的契约。"""

    @pytest.fixture(autouse=True)
    def _record(self, monkeypatch):
        self.frames: list[str] = []
        monkeypatch.setattr(TOOL_CTX, "play_action_frame",
                            lambda name, index=0: self.frames.append(name))

    def test_tool_search_reads(self, registry):
        registry.get_method("tool_search__list_groups").handler()
        registry.get_method("tool_search__search").handler("天气")
        assert self.frames == ["read", "read"]

    def test_food(self, registry, monkeypatch):
        food = SimpleNamespace(spawn=lambda *a, **k: {}, status=lambda *a, **k: {})
        monkeypatch.setattr("pet.food.food.FOOD", food)
        registry.get_method("food__spawn").handler()
        registry.get_method("food__status").handler()
        assert self.frames == ["operate", "read"]

    def test_game(self, registry, monkeypatch):
        game = SimpleNamespace(list_games=lambda: {}, init=lambda n: {},
                               stop=lambda n: {})
        monkeypatch.setattr("pet.game.gamebase.GAME", game)
        registry.get_method("game__list").handler()
        registry.get_method("game__init").handler("x")
        registry.get_method("game__stop").handler("x")
        assert self.frames == ["read", "operate", "operate"]

    def test_recall(self, registry, monkeypatch):
        TestRecallOutput._patch(monkeypatch, [])
        registry.get_method("recall__search").handler("猫")
        registry.get_method("recall__browse").handler()
        assert self.frames == ["read", "read"]

    def test_terminal(self, monkeypatch):
        from pet.config import config

        monkeypatch.setattr(config, "TERMINAL_ENABLED", True)
        fake_runner = SimpleNamespace(set_confirm=lambda fn: None,
                                      run=lambda **kw: {}, list=lambda: {},
                                      method_timeout=60)
        monkeypatch.setattr(terminal_meta, "get_runner", lambda: fake_runner)
        reg = ToolRegistry()
        reg.get_method("terminal__run").handler(command="echo hi")
        reg.get_method("terminal__list").handler()
        assert self.frames == ["operate", "read"]
