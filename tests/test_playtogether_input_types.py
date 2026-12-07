"""类型表：五档声明推出全部行为，登记机制与落库映射按声明决定。"""

from pet.brain.events import EVENT_TYPES
from pet.playtogether.input_types import (
    PRIORITY_EVENT, PRIORITY_SELF, Delivery, Joins, input_types, lookup, register,
    validate_delivery, waking_types,
)


class TestDeliveryDeclarations:
    def test_five_levels_match_doc(self):
        expected = {
            "STEER": (True, Joins.ANY_CALL, False),
            "FOLLOW_UP": (True, Joins.OWN_CALL, False),
            "CONTROL": (False, Joins.NONE, False),
            "AMBIENT": (False, Joins.ANY_CALL, False),
            "NOTICE": (False, Joins.ANY_CALL, True),
        }
        assert {level.name: (level.wakes, level.joins, level.escalates)
                for level in Delivery} == expected

    def test_wakes_decides_wake_participation(self):
        for item in input_types().values():
            assert (item.type_id in waking_types()) is item.delivery.wakes

    def test_joins_decides_take_inclusion(self):
        for level in Delivery:
            contains_plain = level.joins is Joins.ANY_CALL
            contains_when_answer_due = level.joins is not Joins.NONE
            assert contains_plain <= contains_when_answer_due

    def test_illegal_combinations_rejected(self):
        for wakes, joins, escalates in ((True, Joins.NONE, False),
                                        (False, Joins.OWN_CALL, False),
                                        (True, Joins.ANY_CALL, True),
                                        (False, Joins.NONE, True)):
            try:
                validate_delivery(wakes, joins, escalates)
            except ValueError:
                continue
            raise AssertionError(
                f"wakes={wakes} joins={joins} escalates={escalates} 应当被拒绝")


class TestSystemTypes:
    def test_system_package_registers_generic_types(self):
        system_types = {name: item for name, item in input_types().items()
                        if item.owner == "playtogether"}
        assert set(system_types) == {"normal_chat", "image", "end", "tick", "self_start"}

    def test_image_rides_in_as_owner_speech(self):
        """用户递来的画面与玩家话语同档：恒急、算玩家说的话，逐轮可见但图只在内存里。"""
        spec = lookup("image")
        assert spec.delivery is Delivery.STEER
        assert spec.always_urgent is True
        assert spec.from_owner is True
        assert spec.ephemeral is False

    def test_self_start_is_lower_priority_than_events(self):
        assert lookup("self_start").priority == PRIORITY_SELF
        for name in ("normal_chat", "image", "end", "tick"):
            assert lookup(name).priority == PRIORITY_EVENT

    def test_every_type_maps_within_event_whitelist(self):
        for item in input_types().values():
            assert item.event_type == "" or item.event_type in EVENT_TYPES

    def test_query_maps_to_user_msg(self):
        assert lookup("normal_chat").event_type == "user_msg"

    def test_owner_speech_is_recorded_and_world_events_are_not(self):
        """玩家话语要跨轮可见；世界事件只在触发那一轮呈现，落库会与下一轮状态冲突。"""
        import pet.playtogether.minecraft as minecraft

        minecraft._register_types()
        assert lookup("minecraft_chat").event_type == "user_msg"
        assert lookup("minecraft_whisper").event_type == "user_msg"
        for name in ("hurt", "weather", "dusk", "advancement", "tick", "self_start"):
            assert lookup(name).event_type == "", name

    def test_self_start_is_not_recorded(self):
        """自驱轮自己说的话已落成 assistant_turn，不再补一条「我开了一轮」。"""
        spec = lookup("self_start")
        assert spec.ephemeral is True
        assert spec.label != ""

    def test_end_is_control_and_not_recorded(self):
        spec = lookup("end")
        assert spec.delivery is Delivery.CONTROL
        assert spec.event_type == ""
        assert spec.label == ""

    def test_only_control_types_carry_a_handler(self):
        for item in input_types().values():
            assert (item.handler is not None) is (item.delivery is Delivery.CONTROL)

    def test_control_without_handler_rejected(self):
        try:
            register("pause", Delivery.CONTROL, owner="shooter")
        except ValueError:
            return
        raise AssertionError("控制档缺少执行函数应当被拒绝")

    def test_always_urgent_on_non_waking_level_rejected(self):
        try:
            register("bad_urgent", Delivery.AMBIENT, always_urgent=True, owner="test")
        except ValueError:
            return
        raise AssertionError("不参与熟度的档声明恒急应当被拒绝")

    def test_unknown_type_raises(self):
        try:
            lookup("ammo_low")
        except KeyError:
            return
        raise AssertionError("未登记类型应当抛 KeyError")


class TestRegistration:
    def test_subpackage_registration_extends_table(self):
        register("ammo_low", Delivery.STEER, always_urgent=True, owner="shooter")
        spec = lookup("ammo_low")
        assert spec.owner == "shooter"
        assert spec.always_urgent is True
        assert spec.event_type == "system_note"

    def test_owner_speech_maps_to_user_msg(self):
        register("squad_talk", Delivery.STEER, from_owner=True, owner="shooter")
        assert lookup("squad_talk").event_type == "user_msg"

    def test_duplicate_id_rejected(self):
        register("turn_start", Delivery.STEER, owner="card")
        try:
            register("turn_start", Delivery.AMBIENT, owner="card")
        except ValueError:
            return
        raise AssertionError("重复登记同一 id 应当抛 ValueError")
