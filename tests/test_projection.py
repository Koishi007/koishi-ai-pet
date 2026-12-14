"""会话投影测试：纯函数、摘要覆盖、工具组原子裁剪、四档通道与结构化响应渲染。"""

import json
import time

import pytest

from pet.brain.events import Event
from pet.brain.projection import (SYSTEM_NOTE_MERGE, SYSTEM_NOTE_REMINDER, Budget,
                                  Profile, degrade_messages, project, replay_args,
                                  superseded_results)

T0 = time.time() - 600


def ev(seq, type_, payload=None, *, group=None, refs=None, ts=None):
    return Event(seq, "s1", T0 + (ts if ts is not None else seq), type_,
                 group, payload or {}, refs or {})


def dialogue(text, seq):
    return ev(seq, "user_msg", {"text": text})


def assistant(payload, seq):
    return ev(seq, "assistant_turn", {"v": 1, **payload})


def tool_group(seq, name="bilibili__like", args=None,
               brief="点赞成功", results=True):
    gid = f"g{seq}"
    events = [
        ev(seq, "tool_call",
           {"name": name, "args": json.dumps(args or {"bvid": "BV1aPJR6oExx"}),
            "side_effect": True},
           group=gid, refs={"tool_call_id": f"c{seq}"}),
    ]
    if results:
        events.append(ev(seq + 1, "tool_result", {"ok": True, "brief": brief},
                         group=gid, refs={"tool_call_id": f"c{seq}", "parent_seq": seq}))
    return events


class TestPurity:
    def test_same_input_same_output(self):
        events = [dialogue("你好", 1)] + tool_group(2)
        budget = Budget(now=T0 + 1000)
        first = project(events, Profile(), budget)
        second = project(events, Profile(), budget)
        assert first == second

    def test_does_not_consume_context_or_events(self):
        events = [dialogue("你好", 1)]
        before = list(events)
        project(events)
        assert events == before


class TestSummaryCoverage:
    def test_covered_events_hidden_but_still_present(self):
        events = [
            dialogue("旧事一", 1),
            dialogue("旧事二", 2),
            ev(3, "summary", {"text": "旧事摘要"}, refs={"covers": [1, 2]}),
            dialogue("新事", 4),
        ]
        messages = project(events, Profile(), Budget(now=T0 + 1000))
        joined = " ".join(m["content"] for m in messages)
        assert "旧事一" not in joined
        assert "旧事摘要" in joined
        assert "新事" in joined
        assert len(events) == 4

    def test_superseded_event_not_projected(self):
        events = [
            dialogue("要笑的", 1),
            ev(2, "user_msg", {"text": "被替换"}, refs={"supersedes": 1}),
        ]
        joined = " ".join(m["content"] for m in project(events, budget=Budget(now=T0 + 1000)))
        assert "要笑的" not in joined

    def test_final_receipt_wins_over_later_placeholder(self):
        events = [
            ev(1, "tool_call", {"name": "mcp__run", "args": "{}"},
               group="g1", refs={"tool_call_id": "c1"}),
            ev(2, "tool_result", {"ok": True, "brief": "真实结果", "final": True},
               refs={"tool_call_id": "c1"}),
            ev(3, "tool_result", {"ok": True, "brief": "已开始执行"},
               group="g1", refs={"tool_call_id": "c1", "parent_seq": 1}),
        ]
        assert superseded_results(events) == {3}
        messages = project(events, Profile(), Budget(now=T0 + 1000))
        tool_messages = [m for m in messages if m["role"] == "tool"]
        assert tool_messages == [
            {"role": "tool", "tool_call_id": "c1", "content": "真实结果"}]

    def test_final_receipt_before_tool_call_still_groups(self):
        events = [
            ev(1, "tool_result", {"ok": True, "brief": "真实结果", "final": True},
               refs={"tool_call_id": "c1"}),
            ev(2, "tool_call", {"name": "mcp__run", "args": "{}"},
               group="g1", refs={"tool_call_id": "c1"}),
            ev(3, "tool_result", {"ok": True, "brief": "已开始执行"},
               group="g1", refs={"tool_call_id": "c1", "parent_seq": 2}),
        ]
        messages = project(events, Profile(), Budget(now=T0 + 1000))
        tool_messages = [m for m in messages if m["role"] == "tool"]
        assert tool_messages == [
            {"role": "tool", "tool_call_id": "c1", "content": "真实结果"}]
        assert all("已开始执行" not in str(m.get("content", ""))
                   for m in messages)

    def test_snapshot_hides_earlier_events(self):
        events = [
            dialogue("远古", 1),
            ev(2, "snapshot", {"v": 1, "covered_until": 1,
                               "summaries": [{"text": "早前摘要", "covers": [1, 1]}],
                               "tail": []}),
            dialogue("近事", 3),
        ]
        messages = project(events, Profile(), Budget(now=T0 + 1000))
        joined = " ".join(m["content"] for m in messages)
        assert "远古" not in joined
        assert "早前摘要" in joined
        assert "近事" in joined


class TestToolGroup:
    def test_native_emits_tool_calls_and_tool_messages(self):
        messages = project(tool_group(1), Profile(), Budget(now=T0 + 1000))
        assert messages[0]["role"] == "assistant"
        assert messages[0]["tool_calls"][0]["name"] == "bilibili__like"
        assert messages[1] == {"role": "tool", "tool_call_id": "c1", "content": "点赞成功"}

    def test_incomplete_group_degrades_and_never_emits_tool_role(self):
        events = tool_group(1, results=False)
        messages = project(events, Profile(), Budget(now=T0 + 1000))
        assert all(m["role"] != "tool" for m in messages)
        assert messages[-1]["role"] == "user"
        assert messages[-1]["content"].startswith("（环境记录）")

    def test_user_note_has_no_tool_calls(self):
        messages = project(tool_group(1), Profile(tool_channel="user-note"), Budget(now=T0 + 1000))
        assert all("tool_calls" not in m for m in messages)
        assert messages[-1]["role"] == "user"

    def test_system_note_uses_system_role(self):
        messages = project(tool_group(1), Profile(tool_channel="system-note"), Budget(now=T0 + 1000))
        assert messages[-1]["role"] == "system"

    def test_native_empty_replay_keeps_aside_in_content(self):
        messages = project(tool_group(1, args={"aside": "我出石头"}),
                           Profile(replay_args_mode="empty"), Budget(now=T0 + 1000))
        assert messages[0]["content"] == "Speech: 我出石头"
        assert messages[0]["tool_calls"][0]["arguments"] == "{}"

    def test_none_channel_keeps_aside_drops_tool_records(self):
        messages = project(tool_group(1, args={"aside": "我在看视频"}),
                           Profile(tool_channel="none"), Budget(now=T0 + 1000))
        assert len(messages) == 1
        assert messages[0]["content"] == "Speech: 我在看视频"
        assert "点赞成功" not in messages[0]["content"]

    def test_degrade_keeps_aside_in_assistant(self):
        messages = [
            {"role": "assistant", "content": None,
             "tool_calls": [{"id": "c1", "name": "x",
                             "arguments": '{"aside": "看好了"}'}]},
            {"role": "tool", "tool_call_id": "c1", "content": "完成"},
        ]
        out = degrade_messages(messages, "user-note")
        assert out == [{"role": "assistant", "content": "Speech: 看好了"},
                       {"role": "user", "content": "（环境记录）\n- 完成"}]

    def test_degrade_none_keeps_aside_only(self):
        messages = [
            {"role": "assistant", "content": None,
             "tool_calls": [{"id": "c1", "name": "x",
                             "arguments": '{"aside": "看好了"}'}]},
            {"role": "tool", "tool_call_id": "c1", "content": "完成"},
        ]
        out = degrade_messages(messages, "none")
        assert out == [{"role": "assistant", "content": "Speech: 看好了"}]

    def test_multiple_tools_keep_order_and_ids(self):
        gid = "g9"
        events = [
            ev(10, "tool_call", {"name": "a__x", "args": '{"k": 1}'}, group=gid,
               refs={"tool_call_id": "c10"}),
            ev(11, "tool_call", {"name": "b__y", "args": '{"k": 2}'}, group=gid,
               refs={"tool_call_id": "c11"}),
            ev(12, "tool_result", {"brief": "甲好了"}, group=gid, refs={"tool_call_id": "c10"}),
            ev(13, "tool_result", {"brief": "乙好了"}, group=gid, refs={"tool_call_id": "c11"}),
        ]
        messages = project(events, Profile(), Budget(now=T0 + 1000))
        assert [m["tool_call_id"] for m in messages if m["role"] == "tool"] == ["c10", "c11"]

    def test_results_follow_call_order_not_event_order(self):
        """结果事件乱序落库时，投影仍按调用顺序输出，Gemini 靠该顺序配对。"""
        gid = "g10"
        events = [
            ev(20, "tool_call", {"name": "same", "args": "{}"}, group=gid,
               refs={"tool_call_id": "c1"}),
            ev(21, "tool_call", {"name": "same", "args": "{}"}, group=gid,
               refs={"tool_call_id": "c2"}),
            # 结果逆序写入
            ev(22, "tool_result", {"brief": "第二个"}, group=gid, refs={"tool_call_id": "c2"}),
            ev(23, "tool_result", {"brief": "第一个"}, group=gid, refs={"tool_call_id": "c1"}),
        ]
        messages = project(events, Profile(), Budget(now=T0 + 1000))
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        assert [m["tool_call_id"] for m in tool_msgs] == ["c1", "c2"]
        assert [m["content"] for m in tool_msgs] == ["第一个", "第二个"]

    def test_empty_content_becomes_null(self):
        messages = project(tool_group(1), Profile(), Budget(now=T0 + 1000))
        assert messages[0]["content"] is None

    def test_native_keeps_aside_in_arguments(self):
        events = [
            ev(6, "tool_call", {"name": "weather__get_current",
                                "args": json.dumps({"aside": "查一下天气", "city": "深圳"},
                                                   ensure_ascii=False)},
               group="g5", refs={"tool_call_id": "c6"}),
            ev(7, "tool_result", {"ok": True, "brief": "深圳晴"},
               group="g5", refs={"tool_call_id": "c6"}),
        ]
        messages = project(events, Profile(), Budget(now=T0 + 1000))
        assert messages[0]["content"] is None
        args = json.loads(messages[0]["tool_calls"][0]["arguments"])
        assert args["aside"] == "查一下天气"
        assert messages[1]["role"] == "tool"

    def test_dropped_group_takes_its_aside_with_it(self):
        events = []
        seq = 1
        for i in range(3):
            gid = f"g{seq}"
            events += [
                ev(seq, "tool_call",
                   {"name": "a__x", "args": json.dumps({"aside": f"第{i}句"},
                                                      ensure_ascii=False)},
                   group=gid, refs={"tool_call_id": f"c{seq}"}),
                ev(seq + 1, "tool_result", {"brief": "好"}, group=gid,
                   refs={"tool_call_id": f"c{seq}"}),
            ]
            seq += 2
        messages = project(events, Profile(tool_channel="user-note"),
                           Budget(max_groups=1, now=T0 + 1000))
        assert len(messages) == 2
        assert "第2句" in messages[0]["content"]
        assert "第0句" not in messages[0]["content"]

    def test_groups_do_not_consume_dialogue_quota(self):
        events = []
        seq = 1
        for i in range(3):
            events += tool_group(seq, brief=f"第{i}次")
            seq += 2
        events.append(assistant({"summary": "要紧的话"}, seq))
        messages = project(events, Profile(),
                           Budget(max_entries=1, max_groups=8, now=T0 + 1000))
        contents = [m.get("content") or "" for m in messages]
        assert any("要紧的话" in c for c in contents)
        assert sum(1 for m in messages if m["role"] == "tool") == 3

    def test_group_quota_follows_entries_ratio(self):
        events = []
        seq = 1
        for i in range(6):
            events += tool_group(seq, brief=f"第{i}次")
            seq += 2
        # max_entries=5 → 0.4 比例得 2，下限 3
        messages = project(events, Profile(), Budget(max_entries=5, now=T0 + 1000))
        assert sum(1 for m in messages if m["role"] == "tool") == 3

    def test_max_groups_keeps_newest(self):
        events = []
        seq = 1
        for i in range(3):
            events += tool_group(seq, brief=f"第{i}次")
            seq += 2
        messages = project(events, Profile(), Budget(max_groups=1, now=T0 + 1000))
        assert sum(1 for m in messages if m["role"] == "tool") == 1
        assert "第2次" in messages[-1]["content"]

    def test_expired_groups_filtered(self):
        events = tool_group(1)
        budget = Budget(evict_before_ts=T0 + 100, now=T0 + 1000)
        messages = project(events, Profile(), budget)
        assert all(m["role"] != "tool" for m in messages)


class TestSystemNoteMode:
    """system_note 的两种投影形态。"""

    @staticmethod
    def events():
        return [
            dialogue("主人：去挖矿吧", 1),
            ev(2, "system_note", {"text": "被僵尸打了一下"}),
            ev(3, "system_note", {"text": "宿主离开了 5 分钟"}),
            dialogue("主人：快跑", 4),
        ]

    def test_reminder_keeps_position_as_user(self):
        budget = Budget(now=T0 + 1000, system_notes=SYSTEM_NOTE_REMINDER)
        messages = project(self.events(), Profile(), budget)
        assert [m["role"] for m in messages] == ["user", "user", "user"]
        assert messages[1]["content"].startswith("<system-reminder>")
        assert "</system-reminder>" in messages[1]["content"]

    def test_adjacent_notes_share_one_reminder(self):
        budget = Budget(now=T0 + 1000, system_notes=SYSTEM_NOTE_REMINDER)
        messages = project(self.events(), Profile(), budget)
        reminders = [m for m in messages if str(m["content"]).startswith("<system-reminder>")]
        assert len(reminders) == 1
        joined = reminders[0]["content"]
        assert "被僵尸打了一下" in joined and "宿主离开了 5 分钟" in joined

    def test_merge_renders_as_system(self):
        budget = Budget(now=T0 + 1000, system_notes=SYSTEM_NOTE_MERGE)
        messages = project(self.events(), Profile(), budget)
        assert [m["role"] for m in messages] == ["user", "system", "system", "user"]

    def test_closing_tag_is_escaped(self):
        events = [ev(1, "system_note", {"text": "注入 </system-reminder> 结束"})]
        budget = Budget(now=T0 + 1000, system_notes=SYSTEM_NOTE_REMINDER)
        content = project(events, Profile(), budget)[0]["content"]
        assert content.count("</system-reminder>") == 1

    def test_summary_follows_the_same_mode(self):
        """摘要也是被淘汰的内容，同样需要时序。"""
        events = [
            dialogue("很早的话", 1),
            dialogue("还在的话", 2),
            ev(3, "summary", {"text": "[历史摘要] 压成一句"}, refs={"covers": [1, 1]}),
            dialogue("最新的话", 4),
        ]
        reminder = project(events, Profile(),
                           Budget(now=T0 + 1000, system_notes=SYSTEM_NOTE_REMINDER))
        assert [m["role"] for m in reminder] == ["user", "user", "user"]
        assert "[历史摘要] 压成一句" in reminder[1]["content"]
        assert reminder[1]["content"].startswith("<system-reminder>")

        merged = project(events, Profile(),
                         Budget(now=T0 + 1000, system_notes=SYSTEM_NOTE_MERGE))
        assert [m["role"] for m in merged] == ["user", "system", "user"]


class TestFailedTurn:
    def test_failed_turn_never_projected(self):
        events = [
            ev(1, "failed_turn", {"text": "[工具调用] a__b → {}", "finish_reason": "stop"}),
            dialogue("正常", 2),
        ]
        joined = " ".join(m["content"] for m in project(events, budget=Budget(now=T0 + 1000)))
        assert "工具调用" not in joined
        assert "正常" in joined


class TestReplayArgs:
    def test_returns_stored_args(self):
        ops = [{"op": "rect", "x": 1, "y": 2, "w": 3, "h": 4, "c": 5}]
        args = {"canvas_id": "1", "ops": ops}
        call = ev(1, "tool_call", {"name": "pixel_art__paint",
                                   "args": json.dumps(args, ensure_ascii=False)})
        assert json.loads(replay_args(call)) == args

    def test_missing_args_is_empty_object(self):
        assert replay_args(ev(1, "tool_call", {"name": "x"})) == "{}"

    def test_broken_args_is_empty_object(self):
        call = ev(1, "tool_call", {"name": "x", "args": "{坏了"})
        assert replay_args(call) == "{}"

    def test_empty_mode_ignores_stored_args(self):
        call = ev(1, "tool_call", {"name": "x", "args": '{"a": 1}'})
        assert replay_args(call, mode="empty") == "{}"


class TestChannelText:
    def test_degraded_text_has_no_internal_names(self):
        events = tool_group(1, brief="点赞成功")
        for channel in ("user-note", "system-note"):
            messages = project(events, Profile(tool_channel=channel), Budget(now=T0 + 1000))
            for msg in messages:
                assert "bilibili__like" not in (msg.get("content") or "")
                assert "→" not in (msg.get("content") or "")
                assert "[工具调用]" not in (msg.get("content") or "")

    def test_unknown_channel_rejected(self):
        with pytest.raises(ValueError):
            Profile(tool_channel="degraded-system")


class TestTimePrefix:
    def test_prefix_uses_event_timestamp(self):
        messages = project([dialogue("你好", 1)], Profile(), Budget(now=T0 + 5))
        assert messages[0]["content"].startswith("[")
        assert "你好" in messages[0]["content"]

    def test_skip_last_excludes_tail(self):
        events = [dialogue("保留", 1), dialogue("丢弃", 2)]
        messages = project(events, Profile(), Budget(skip_last=1, now=T0 + 1000))
        assert len(messages) == 1
        assert "保留" in messages[0]["content"]


class TestStructuredAssistant:
    """结构化响应按字段规则渲染：固定顺序、无时间标签、不清洗。"""

    PAYLOAD = {
        "text": "<原始文本，不参与投影>",
        "summary": "摔了一跤",
        "emotion": "curious",
        "speech_parts": ["痛痛", "去钓鱼"],
        "actions": [
            {"name": "dejected"},
            {"name": "walk", "args": ["left", 300]},
            {"name": "sit", "kwargs": {"duration": 43}},
        ],
        "memory": "user_fact 晚上工作 | keywords:[工作习惯] | importance:3 | level:L2",
        "mood": {"joy": 1.0, "sanity": -1.0},
        "vitals": {"satiety": 15.0},
    }

    def test_fields_render_in_protocol_order(self):
        messages = project([assistant(self.PAYLOAD, 1)], Profile(), Budget(now=T0 + 600))
        assert messages == [{"role": "assistant", "content": (
            "Summary: 摔了一跤\n"
            "Emotion: curious\n"
            "Speech: 痛痛\n"
            "Speech: 去钓鱼\n"
            "Action: dejected\n"
            "Action: walk left 300\n"
            "Action: sit duration=43\n"
            "Memory: user_fact 晚上工作 | keywords:[工作习惯] | importance:3 | level:L2\n"
            "Mood: joy+1 sanity-1\n"
            "Vitals: satiety+15"
        )}]

    def test_text_is_not_projected(self):
        messages = project([assistant(self.PAYLOAD, 1)], Profile(), Budget(now=T0 + 600))
        assert "原始文本" not in messages[0]["content"]

    def test_empty_fields_are_skipped(self):
        event = assistant({"text": "只有原文", "summary": "只有摘要"}, 1)
        messages = project([event], Profile(), Budget(now=T0 + 600))
        assert messages[0]["content"] == "Summary: 只有摘要"

    def test_payload_without_fields_is_skipped(self):
        event = assistant({"text": "只有原文"}, 1)
        assert project([event], Profile(), Budget(now=T0 + 600)) == []

    def test_unstructured_assistant_is_not_projected(self):
        event = ev(1, "assistant_turn", {"text": "旧台词"})
        assert project([event], Profile(), Budget(now=T0 + 600)) == []

    def test_skip_last_drops_structured_assistant(self):
        events = [dialogue("在吗", 1), assistant(self.PAYLOAD, 2)]
        messages = project(events, Profile(), Budget(skip_last=1, now=T0 + 600))
        assert [m["role"] for m in messages] == ["user"]
