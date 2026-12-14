"""MCP 配置校验：名字、传输二选一、环境变量展开、坏文件容错。"""

import json

from pet.tools.mcp.config import load_config, parse_servers


def _parse(servers, taken=()):
    return parse_servers({"servers": servers}, set(taken))


class TestParse:
    def test_stdio_and_http(self):
        cfgs = _parse({
            "files": {"command": "npx", "args": ["-y", "srv"]},
            "remote": {"url": "https://example.com/mcp"},
        })
        assert [c.error for c in cfgs] == ["", ""]
        assert cfgs[0].transport == "stdio"
        assert cfgs[1].transport == "http"
        assert cfgs[0].timeout_s == 30.0
        assert cfgs[0].confirm == "annotations"

    def test_command_url_exactly_one(self):
        both, neither = _parse({
            "both": {"command": "x", "url": "https://e.com"},
            "neither": {},
        })
        assert both.error
        assert neither.error

    def test_name_rules(self):
        cfgs = _parse({
            "a__b": {"command": "x"},
            "has space": {"command": "x"},
            "mcp": {"command": "x"},
            "weather": {"command": "x"},
            "terminal": {"command": "x"},
        }, taken={"weather", "terminal"})
        assert all(c.error for c in cfgs)

    def test_env_expansion(self, monkeypatch):
        monkeypatch.setenv("MCP_TEST_TOKEN", "secret")
        cfg = _parse({"r": {"url": "https://e.com",
                            "headers": {"Authorization": "Bearer ${MCP_TEST_TOKEN}",
                                        "X-Missing": "${MCP_TEST_UNSET}"}}})[0]
        assert cfg.headers["Authorization"] == "Bearer secret"
        assert cfg.headers["X-Missing"] == ""

    def test_bad_values_fall_back(self):
        cfg = _parse({"s": {"command": "x", "timeout_s": -1,
                            "confirm": "sometimes"}})[0]
        assert cfg.timeout_s == 30.0
        assert cfg.confirm == "annotations"
        assert cfg.error == ""


class TestLoad:
    def test_missing_file(self, tmp_path):
        assert load_config(tmp_path / "config.json", set()) == []

    def test_bad_json(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text("{oops", encoding="utf-8")
        assert load_config(path, set()) == []

    def test_roundtrip(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(json.dumps(
            {"servers": {"s": {"command": "x", "enabled": False}}}),
            encoding="utf-8")
        cfgs = load_config(path, set())
        assert len(cfgs) == 1
        assert cfgs[0].enabled is False
