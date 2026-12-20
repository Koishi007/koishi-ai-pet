"""输出预算：固定输出上限与思考开关解析。"""

from pet.brain.budget import output_budget, thinking_active
from pet.config import config


class TestThinkingActive:
    """思考状态的解析规则要和请求参数注入保持一致。"""

    def test_none_follows_global_switch(self, monkeypatch):
        monkeypatch.setattr(config, "LLM_THINKING_DISABLED", False)
        assert thinking_active(None) is True
        monkeypatch.setattr(config, "LLM_THINKING_DISABLED", True)
        assert thinking_active(None) is False

    def test_explicit_value_overrides_global_switch(self, monkeypatch):
        monkeypatch.setattr(config, "LLM_THINKING_DISABLED", True)
        assert thinking_active(True) is True
        monkeypatch.setattr(config, "LLM_THINKING_DISABLED", False)
        assert thinking_active(False) is False


class TestOutputBudget:
    def test_fixed_budget(self):
        assert output_budget() == 16384

    def test_budget_ignores_thinking_switch(self, monkeypatch):
        monkeypatch.setattr(config, "LLM_THINKING_DISABLED", False)
        assert output_budget() == 16384
        monkeypatch.setattr(config, "LLM_THINKING_DISABLED", True)
        assert output_budget() == 16384
