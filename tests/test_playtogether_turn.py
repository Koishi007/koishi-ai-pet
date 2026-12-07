"""单轮计算：工具轮次、历史合并与投影配额。"""

from types import SimpleNamespace

from pet.brain.events import EventStore
from pet.brain.llm_types import Completion, ToolCall
from pet.brain.projection import elastic_cap
from pet.playtogether.minecraft.core import MinecraftAdapter
from pet.playtogether.input_types import Delivery, lookup, register
from pet.playtogether.turn import PlaytogetherTurn, history_messages, playtogether_budget


class ScriptedGateway:
    """按脚本依次返回补全结果；记录每次请求的 messages 与 tools。

    `complete` 现在是流式调用，返回 (原始文本, 工具调用表)。
    """

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list = []

    def __call__(self, messages, tools=None, **_kwargs):
        self.calls.append((messages, tools))
        reply = self.replies.pop(0)
        calls = [{"id": call.id, "name": call.name, "arguments": call.arguments}
                 for call in (reply.tool_calls or ())]
        return reply.content or "", calls


def turn(replies, **kwargs) -> tuple[PlaytogetherTurn, ScriptedGateway]:
    gateway = ScriptedGateway(replies)
    kwargs.setdefault("playtogether_name", "minecraft")
    return PlaytogetherTurn(complete=gateway, **kwargs), gateway


class TestEntryImages:
    """用户递来的画面：有视觉就附图，没视觉只留一句说明。"""

    IMAGE = {"mime": "image/jpeg", "base64": "AAAA"}

    @staticmethod
    def entry():
        return SimpleNamespace(type="image", text="看看这个", ts=0.0, images=(TestEntryImages.IMAGE,))

    def test_picture_sits_in_its_own_block(self):
        """画面和「用户在说」同级：自己一块，图和正文排在同一条 user 消息里。"""
        game, gateway = turn([Completion(content="Summary: 看到了\n")], vision=lambda: True)
        game([self.entry()], None)

        message = gateway.calls[0][0][-1]
        assert message["role"] == "user"
        assert isinstance(message["content"], list)
        text = message["content"][0]["text"]
        assert "### 用户发来画面" in text
        assert "看看这个" in text
        assert any(part.get("type") == "image" for part in message["content"])

    def test_missing_vision_degrades_to_text(self):
        game, gateway = turn([Completion(content="Summary: 看到了\n")], vision=lambda: False)
        game([self.entry()], None)

        messages = gateway.calls[0][0]
        assert not any(isinstance(message.get("content"), list) for message in messages)
        assert "不支持图片输入" in messages[-1]["content"]

    def test_steered_picture_also_carries_image(self):
        steered = []

        def steer(_token=None):
            if steered:
                return []
            steered.append(1)
            return [self.entry()]

        replies = [
            Completion(tool_calls=(ToolCall(id="c1", name="missing__op", arguments="{}"),)),
            Completion(content="Summary: 看到了\n"),
        ]
        game, gateway = turn(replies, steer=steer, vision=lambda: True)
        game([], None)

        steered_messages = [message for message in gateway.calls[1][0]
                            if isinstance(message.get("content"), list)]
        assert steered_messages, "插话消息应带图片"
        assert any(part.get("type") == "image"
                   for part in steered_messages[0]["content"])


class TestToolRounds:
    def test_final_answer_without_tools(self):
        game, gateway = turn([Completion(content="Summary: 等一下\n")])
        output = game([], None)
        assert output.summary == "等一下"
        assert len(gateway.calls) == 1

    def test_tool_call_is_executed_and_feeds_next_round(self):
        replies = [
            Completion(tool_calls=(ToolCall(id="c1", name="missing__op", arguments="{}"),)),
            Completion(content="Summary: 挖好了\n"),
        ]
        records = []
        game, gateway = turn(replies, record_tool_events=lambda *args: records.append(args))
        output = game([], None)

        assert output.summary == "挖好了"
        assert len(gateway.calls) == 2
        second_messages = gateway.calls[1][0]
        assert any(message.get("role") == "tool" for message in second_messages)
        assert records, "工具调用应写成同组事件"

    def test_urgent_input_is_injected_between_rounds(self):
        """在途急件在工具批次后插进当前对话，模型不必等停轮。"""
        steered = []

        def steer(_token=None):
            if steered:
                return []
            steered.append(1)
            return [SimpleNamespace(type="normal_chat", text="别挖了", ts=0.0)]

        replies = [
            Completion(tool_calls=(ToolCall(id="c1", name="missing__op", arguments="{}"),)),
            Completion(content="Summary: 停手\n"),
        ]
        game, gateway = turn(replies, steer=steer)

        assert game([], None).summary == "停手"
        second_messages = gateway.calls[1][0]
        assert any(message.get("role") == "user" and "别挖了" in str(message.get("content"))
                   for message in second_messages)

    def test_tool_rounds_are_bounded(self):
        call = ToolCall(id="c1", name="missing__op", arguments="{}")
        game, gateway = turn([Completion(tool_calls=(call,))] * 6, max_rounds=2)
        game([], None)
        assert len(gateway.calls) == 3

    def test_meta_tool_round_does_not_consume_budget(self):
        call = ToolCall(id="c1", name="plan__update", arguments="{}")
        game, gateway = turn([Completion(tool_calls=(call,)),
                              Completion(tool_calls=(call,)),
                              Completion(content="Summary: 好了\n")], max_rounds=1)
        game([], None)
        assert len(gateway.calls) == 3

    def test_speech_in_tool_round_is_narrated_before_tools_run(self):
        """工具轮次的台词必须先播，动作下发前主人已经听到。"""
        order = []
        replies = [
            Completion(content="Summary: 去挖\nSpeech: 我这就去挖\n",
                       tool_calls=(ToolCall(id="c1", name="missing__op", arguments="{}"),)),
            Completion(content="Summary: 挖好了\n"),
        ]
        game, _gateway = turn(replies, narrate=order.append)
        game([], None)
        assert [o.speech for o in order] == ["我这就去挖"]

    def test_final_answer_is_not_narrated_twice(self):
        narrated = []
        game, _gateway = turn([Completion(content="Summary: 好了\nSpeech: 挖到了\n")],
                              narrate=narrated.append)
        output = game([], None)
        assert narrated == []
        assert output.speech == "挖到了"

    def test_aside_reaches_speaker(self):
        spoken = []
        replies = [
            Completion(tool_calls=(ToolCall(id="c1", name="missing__op",
                                            arguments='{"aside": "唔...动手了"}'),)),
            Completion(content="Summary: ok\n"),
        ]
        game, _gateway = turn(replies, speak_aside=spoken.append)
        game([], None)
        assert spoken == ["唔...动手了"]

    def test_aside_is_not_passed_to_handler(self):
        replies = [
            Completion(tool_calls=(ToolCall(id="c1", name="missing__op",
                                            arguments='{"aside": "自言自语"}'),)),
            Completion(content="Summary: ok\n"),
        ]
        game, gateway = turn(replies, speak_aside=lambda text: None)
        game([], None)
        tool_message = [m for m in gateway.calls[1][0] if m.get("role") == "tool"][0]
        assert "自言自语" not in str(tool_message)


class TestMessages:
    def test_system_prompt_stays_first_and_single(self):
        history = [
            {"role": "system", "content": "旧摘要"},
            {"role": "assistant", "content": "Summary: 先砍树"},
            {"role": "user", "content": "[10:00] 主人：在吗"},
        ]
        game, gateway = turn([Completion(content="Summary: ok\n")],
                             history=lambda skip=(): history)
        game([], None)
        messages = gateway.calls[0][0]
        assert [message["role"] for message in messages] == ["system", "assistant", "user", "user"]
        assert "旧摘要" in messages[0]["content"]

    def test_scene_and_note_reach_current_turn(self):
        game, gateway = turn([Completion(content="Summary: ok\n")],
                             observe=lambda: "[实时场面] 血量 20/20")
        game([], "其间还有约 2 件事没有记下")
        current = gateway.calls[0][0][-1]["content"]
        assert "血量" in current and "2 件事" in current

    def test_plan_reaches_state_block(self):
        game, gateway = turn([Completion(content="Summary: ok\n")],
                             plan=lambda: "当前计划：\n1. 进行中｜砍木头")
        game([], None)
        current = gateway.calls[0][0][-1]["content"]
        assert "砍木头" in current

    def test_each_type_gets_its_own_block_with_hint(self):
        import pet.playtogether.minecraft as minecraft
        from pet.playtogether.input_queue import Entry
        from pet.playtogether.input_types import lookup

        minecraft._register_types()
        game, gateway = turn([Completion(content="Summary: ok\n")])
        entries = [
            Entry(seq=1, type="minecraft_chat", text="帮我砍点木头", ts=0.0, urgent=True),
            Entry(seq=2, type="hurt", text="被打了一下", ts=0.0, urgent=True),
        ]
        game(entries, None)
        current = gateway.calls[0][0][-1]["content"]
        chat_at = current.index(lookup("minecraft_chat").label)
        hurt_at = current.index(lookup("hurt").label)
        assert chat_at < current.index("帮我砍点木头") < hurt_at
        assert current.index(lookup("hurt").hint) > current.index("被打了一下")

    def test_completion_result_reuses_self_start_block(self):
        """完成回执进 user 段的自驱块：结果句在标题之后、应对方向之前。"""
        import pet.playtogether.minecraft as minecraft
        from pet.playtogether.input_queue import Entry

        minecraft._register_types()
        try:
            register("completion_probe", Delivery.STEER, always_urgent=True,
                     owner="test", completion=True, label="动作回执", hint="接着做")
        except ValueError:
            pass
        game, gateway = turn([Completion(content="Summary: ok\n")])
        game([Entry(seq=1, type="completion_probe", text="挖了 10 个石头",
                    ts=0.0, urgent=True)], None)
        current = gateway.calls[0][0][-1]["content"]
        spec = lookup("completion_probe")
        assert "## 你需要关注的信息" in current
        assert current.index(spec.label) < current.index("挖了 10 个石头") < current.index(spec.hint)

    def test_user_prompt_notice_precedes_trigger_entries(self):
        """游戏给的 user 段内容：危机提示排在触发条目之前，块标题由游戏给。"""
        import pet.playtogether.minecraft as minecraft
        from pet.playtogether.input_queue import Entry
        from pet.playtogether.playtogether_prompts import block

        minecraft._register_types()
        notice = block("紧急事项") + "\n血低，先回血"
        game, gateway = turn([Completion(content="Summary: ok\n")],
                             user_prompt=lambda dialog: {"notice": notice, "steps": ""})
        game([Entry(seq=1, type="minecraft_chat", text="帮我砍树",
                    ts=0.0, urgent=True)], None)
        current = gateway.calls[0][0][-1]["content"]
        assert notice in current
        assert current.index(notice) < current.index("帮我砍树")

    def test_user_prompt_steps_close_the_message(self):
        steps = "行动步骤：\n1. 探测在前。"
        game, gateway = turn([Completion(content="Summary: ok\n")],
                             user_prompt=lambda dialog: {"notice": "", "steps": steps})
        game([], None)
        current = gateway.calls[0][0][-1]["content"]
        assert current.endswith(steps)

    def test_no_user_prompt_means_no_tail(self):
        game, gateway = turn([Completion(content="Summary: ok\n")])
        game([], None)
        current = gateway.calls[0][0][-1]["content"]
        assert "行动步骤" not in current

    def test_user_prompt_dialog_flag_follows_from_owner(self):
        """玩家话语由类型登记表的 from_owner 判定，不靠类型名列举。"""
        import pet.playtogether.minecraft as minecraft
        from pet.playtogether.input_queue import Entry

        minecraft._register_types()
        seen = []
        game, gateway = turn([Completion(content="Summary: ok\n"),
                              Completion(content="Summary: ok\n"),
                              Completion(content="Summary: ok\n")],
                             user_prompt=lambda dialog: seen.append(dialog) or {})
        game([Entry(seq=1, type="minecraft_chat", text="在吗", ts=1.0, urgent=False),
              Entry(seq=2, type="hurt", text="受伤", ts=1.0, urgent=True)], None)
        game([Entry(seq=3, type="hurt", text="受伤", ts=2.0, urgent=True)], None)
        game([], None)
        assert seen == [True, False, False]

    def test_queued_entry_carries_age_prefix(self):
        from pet.playtogether.input_queue import Entry

        game, gateway = turn([Completion(content="Summary: ok\n")], now=lambda: 1000.0)
        entry = Entry(seq=1, type="hurt", text="受伤，血量 8/20", ts=1000.0 - 42, urgent=True)
        game([entry], None)
        current = gateway.calls[0][0][-1]["content"]
        assert "[42 秒前] 受伤" in current

    def test_fresh_entry_has_no_age_prefix(self):
        from pet.playtogether.input_queue import Entry

        game, gateway = turn([Completion(content="Summary: ok\n")], now=lambda: 1000.0)
        entry = Entry(seq=1, type="hurt", text="受伤，血量 8/20", ts=999.0, urgent=True)
        game([entry], None)
        current = gateway.calls[0][0][-1]["content"]
        assert "[1 秒前]" not in current and "受伤，血量 8/20" in current


    def test_history_skips_entries_already_given_this_turn(self, tmp_path):
        store = EventStore(str(tmp_path / "pet.db"))
        session_id = store.current_session_id()
        first = store.append("user_msg", {"text": "第一条"}, session_id=session_id)
        store.append("assistant_turn", {"v": 1, "summary": "回应第一条"}, session_id=session_id)
        second = store.append("user_msg", {"text": "第二条"}, session_id=session_id)

        from pet.playtogether.turn import history_messages

        messages = history_messages(store, session_id, None, 0.0, skip=(second.seq,))
        text = "\n".join(str(m.get("content")) for m in messages)
        assert "第一条" in text
        assert "第二条" not in text
        assert first.seq != second.seq


class TestBudget:
    def test_playtogether_budget_reads_adapter_quota(self):
        adapter = MinecraftAdapter()
        adapter.connect({"context_entries": 150, "context_tokens": 16384}, None)
        budget = playtogether_budget(adapter)
        assert budget.max_entries == elastic_cap(150)
        assert budget.max_tokens == 16384
        assert budget.max_groups == -1
        assert budget.max_summaries == -1

    def test_entries_capped_at_configured_limit(self, tmp_path):
        adapter = MinecraftAdapter()
        adapter.connect({"context_entries": 20, "context_tokens": 32768}, None)
        store = EventStore(str(tmp_path / "pet.db"))
        session_id = store.current_session_id()
        for index in range(60):
            store.append("user_msg", {"text": f"第{index}条"}, session_id=session_id)
        messages = history_messages(store, session_id, adapter, 0.0)
        dialogue = [m for m in messages if str(m.get("content", "")).startswith("第")]
        assert len(dialogue) <= playtogether_budget(adapter).max_entries

    def test_history_is_empty_without_store(self):
        assert history_messages(None, "", None, 0.0) == []


class TestSystemPromptPlumbing:
    def test_adapter_insert_reaches_system_message(self):
        adapter = MinecraftAdapter()
        game, gateway = turn([Completion(content="Summary: 好\n")],
                             guide=adapter.system_prompt_insert)
        game([], None)
        system = gateway.calls[0][0][0]
        assert system["role"] == "system"
        assert adapter.system_prompt_insert() in system["content"]
