"""能力发现转工具注册：op 自动成为方法、参数声明转换、会话后清理。"""

import pytest

from pet.playtogether.minecraft import register as register_minecraft
from pet.playtogether.op_tools import clear_ops, op_args_schema, register_ops
from pet.tools.registry import TOOL_REGISTRY

OPS = [
    {"name": "state", "async": False, "timeout": 5, "args": {},
     "desc": "状态快照"},
    {"name": "goto", "async": True, "timeout": 10,
     "args": {"x": "number", "y": "number", "z": "number", "range": "number?"},
     "desc": "寻路到坐标"},
]


class FakeClient:
    def __init__(self, data=None, error=None):
        self.data = data or {"headline": "桥返回"}
        self.error = error
        self.calls: list = []

    def call(self, op, args=None, timeout_s=None):
        self.calls.append((op, args))
        if self.error:
            raise self.error
        return self.data


@pytest.fixture
def minecraft_tool():
    register_minecraft()
    yield TOOL_REGISTRY.get_tool("minecraft")
    clear_ops("minecraft", keep=("start", "stop"))


class TestArgsSchema:
    def test_required_and_optional_from_trailing_question(self):
        schema = op_args_schema({"x": "number", "range": "number?"})
        assert schema["x"]["required"] is True
        assert schema["x"]["type"] == "float"
        assert schema["range"]["required"] is False

    def test_unknown_type_defaults_to_str(self):
        assert op_args_schema({"blob": "weird"})["blob"]["type"] == "str"

    def test_empty_args(self):
        assert op_args_schema({}) == {}
        assert op_args_schema(None) == {}

    def test_plan_steps_get_structured_desc(self):
        schema = op_args_schema({"steps": "array"}, "plan")
        assert schema["steps"]["type"] == "list"
        assert "op" in schema["steps"]["desc"]

    def test_other_ops_keep_generic_desc(self):
        schema = op_args_schema({"steps": "array"}, "goto")
        assert "array" in schema["steps"]["desc"]


class TestRegisterOps:
    def test_ops_become_tool_methods(self, minecraft_tool):
        client = FakeClient()
        registered = register_ops(client, "minecraft", OPS)
        assert registered == ["state", "goto"]
        assert {"state", "goto"} <= set(minecraft_tool.methods)

    def test_sync_op_returns_bridge_data(self, minecraft_tool):
        register_ops(FakeClient({"headline": "坐标 0,64,0"}), "minecraft", OPS)
        result = minecraft_tool.methods["state"].handler()
        assert result["headline"] == "坐标 0,64,0"

    def test_async_op_only_reports_acceptance(self, minecraft_tool):
        client = FakeClient({"headline": ""})
        register_ops(client, "minecraft", OPS)
        result = minecraft_tool.methods["goto"].handler(x=1, y=2, z=3)
        assert result["data"]["headline"] == "" or result["headline"]
        assert client.calls[0] == ("goto", {"x": 1, "y": 2, "z": 3})

    def test_tool_timeout_exceeds_channel(self, minecraft_tool):
        register_ops(FakeClient(), "minecraft", OPS)
        assert minecraft_tool.methods["state"].timeout >= 15.0
        assert minecraft_tool.methods["goto"].timeout >= 15.0

    def test_unknown_tool_raises(self):
        with pytest.raises(KeyError):
            register_ops(FakeClient(), "ghost", OPS)

    def test_reregister_replaces_method(self, minecraft_tool):
        register_ops(FakeClient(), "minecraft", OPS)
        register_ops(FakeClient(), "minecraft", OPS)
        assert {"state", "goto"} <= set(minecraft_tool.methods)


class TestClearOps:
    def test_clear_drops_dynamic_ops_only(self, minecraft_tool):
        register_ops(FakeClient(), "minecraft", OPS)
        clear_ops("minecraft")
        assert "state" not in minecraft_tool.methods
        assert "goto" not in minecraft_tool.methods
        assert {"start", "stop", "remember_place", "list_places"} <= set(minecraft_tool.methods)

    def test_clear_unknown_tool_is_noop(self):
        clear_ops("ghost")


class TestMinecraftRegistration:
    def test_tool_is_meta_so_hidden_from_menus(self, minecraft_tool):
        assert minecraft_tool.meta is True
        assert minecraft_tool.serial is True

    def test_start_and_stop_exist_as_real_methods(self, minecraft_tool):
        assert "start" in minecraft_tool.methods
        assert "stop" in minecraft_tool.methods

    def test_game_types_registered_under_owner(self):
        from pet.playtogether.input_types import Delivery, lookup

        assert lookup("hurt").owner == "minecraft"
        assert lookup("hurt").always_urgent is True
        assert lookup("inventory").delivery is Delivery.AMBIENT

    def test_registration_is_idempotent(self):
        register_minecraft()
        register_minecraft()
        tool = TOOL_REGISTRY.get_tool("minecraft")
        assert list(tool.methods).count("start") == 1
