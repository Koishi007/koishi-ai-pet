"""鱼篓记录测试：写入、当天汇总、跨天隔离与状态行。"""

from pet.action.fishing import FishBasket


def _basket(tmp_path):
    return FishBasket(str(tmp_path / "pet.db"))


class TestFishBasket:
    def test_empty_basket_has_no_line(self, tmp_path):
        basket = _basket(tmp_path)
        assert basket.today_summary("2026-12-17") == []
        assert basket.today_line("2026-12-17") == ""

    def test_record_and_summary_counts(self, tmp_path):
        basket = _basket(tmp_path)
        basket.record("鲫鱼", "common", "2026-12-17")
        basket.record("锦鲤", "rare", "2026-12-17")
        basket.record("鲫鱼", "common", "2026-12-17")
        assert basket.today_summary("2026-12-17") == [("鲫鱼", 2), ("锦鲤", 1)]

    def test_other_days_excluded(self, tmp_path):
        basket = _basket(tmp_path)
        basket.record("鲫鱼", "common", "2026-12-16")
        basket.record("鲤鱼", "common", "2026-12-17")
        assert basket.today_summary("2026-12-17") == [("鲤鱼", 1)]

    def test_line_includes_names_and_counts(self, tmp_path):
        basket = _basket(tmp_path)
        basket.record("鲫鱼", "common", "2026-12-17")
        basket.record("鲫鱼", "common", "2026-12-17")
        basket.record("锦鲤", "rare", "2026-12-17")
        line = basket.today_line("2026-12-17")
        assert "鲫鱼×2" in line
        assert "锦鲤" in line

    def test_persists_across_instances(self, tmp_path):
        _basket(tmp_path).record("金龙鱼", "legendary", "2026-12-17")
        assert _basket(tmp_path).today_summary("2026-12-17") == [("金龙鱼", 1)]
