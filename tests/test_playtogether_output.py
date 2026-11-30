"""输出规范：标签解析、未知标签忽略、Goal 拼进 summary 后能被投影读回。"""

from pet.brain.events import EventStore
from pet.brain.output import EMOTIONS, EMOTION_NAMES
from pet.brain.projection import Budget, Profile, project
from pet.playtogether.playtogether_output import PlaytogetherSessionOutput, parse
from pet.playtogether.playtogether_prompts import build_system_prompt


class TestParse:
    def test_full_output(self):
        out = parse(
            "Summary: 去挖点木头\n"
            "Speech: 我先把这片树砍了\n"
            "Emotion: happy\n"
            "Goal: 采满 64 个原木\n"
        )
        assert isinstance(out, PlaytogetherSessionOutput)
        assert out.summary == "去挖点木头"
        assert out.speech == "我先把这片树砍了"
        assert out.emotion == "happy"
        assert out.goal == "采满 64 个原木"

    def test_multiline_field_keeps_following_lines(self):
        out = parse("Summary: 先看看周围\n再看有没有矿\n")
        assert out.summary == "先看看周围\n再看有没有矿"

    def test_summary_only(self):
        out = parse("Summary: 站着等天黑\n")
        assert out.summary == "站着等天黑"
        assert out.speech is None
        assert out.emotion is None

    def test_unknown_tags_ignored(self):
        out = parse("Summary: 挖矿\nAction: walk\nMood: joy+3\nVitals: energy-2\n")
        assert out.summary == "挖矿"
        assert not hasattr(out, "actions")
        assert not hasattr(out, "mood_deltas")

    def test_memory_line_is_kept_apart_from_summary(self):
        out = parse("Summary: 挖矿\nMemory: user_preference 主人喜欢先挖铁 | keywords:铁 | importance:4\n")
        assert out.summary == "挖矿"
        assert "先挖铁" in out.memory
        assert "先挖铁" not in out.summary
        assert out.memory not in out.assistant_fields().values()

    def test_unlabeled_body_ignored(self):
        out = parse("我先去砍树了\nSummary: 砍树\n")
        assert out.summary == "砍树"

    def test_silence_markers_become_none(self):
        out = parse("Summary: 挖矿\nSpeech: none\nGoal: 无\n")
        assert out.speech is None
        assert out.goal is None

    def test_emotion_filtered_by_whitelist(self):
        out = parse("Summary: 挖矿\nEmotion: happy, 兴奋, crazy\n")
        assert out.emotion == "happy, crazy"
        assert all(name in EMOTION_NAMES for name in out.emotion.split(", "))

    def test_empty_response_has_no_fields(self):
        out = parse("")
        assert out.has_fields() is False


class TestHistorySummary:
    def test_goal_appended_to_summary(self):
        out = parse("Summary: 挖矿收集木材\nGoal: 采满 64 个原木\n")
        assert out.history_summary() == "挖矿收集木材 | 目标: 采满 64 个原木"

    def test_no_goal_keeps_summary_alone(self):
        out = parse("Summary: 挖矿收集木材\n")
        assert out.history_summary() == "挖矿收集木材"

    def test_assistant_fields_only_uses_projection_whitelist(self):
        out = parse("Summary: 挖矿\nGoal: 采满原木\nSpeech: 动手了\nEmotion: happy\n")
        fields = out.assistant_fields()
        assert fields["summary"] == "挖矿 | 目标: 采满原木"
        assert fields["emotion"] == "happy"
        assert fields["speech_parts"] == ["动手了"]
        assert set(fields) == {"v", "summary", "emotion", "speech_parts"}

    def test_goal_survives_projection(self, tmp_path):
        out = parse("Summary: 挖矿收集木材\nGoal: 采满 64 个原木\n")
        store = EventStore(str(tmp_path / "pet.db"))
        store.append("assistant_turn", out.assistant_fields())
        messages = project(store.load(), Profile(), Budget())
        joined = "\n".join(str(message) for message in messages)
        assert "采满 64 个原木" in joined


class TestSystemPrompt:
    def test_contains_identity_and_output_spec(self):
        text = build_system_prompt("Minecraft")
        assert "陪主人一起玩游戏" in text
        assert "一起玩中：Minecraft" in text
        assert "Summary:" in text
        assert EMOTIONS[0] in text

    def test_does_not_claim_desktop_body(self):
        text = build_system_prompt("Minecraft")
        assert "生活在电脑桌面上" not in text

    def test_game_guide_lands_after_personality(self):
        text = build_system_prompt("Minecraft", "GAME-GUIDE-MARK")
        assert "GAME-GUIDE-MARK" in text
        assert text.index("GAME-GUIDE-MARK") < text.index("[表达底线]")

    def test_no_guide_leaves_no_empty_block(self):
        assert build_system_prompt("Minecraft", "") == build_system_prompt("Minecraft")

    def test_prompt_is_stable_across_calls(self):
        assert build_system_prompt("Minecraft") == build_system_prompt("Minecraft")
