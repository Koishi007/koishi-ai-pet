"""MCP 名字归一化、参数翻译与结果映射。"""

from pet.tools.mcp.schema import args_spec, normalize_method_name, result_output


class TestNormalize:
    def test_dots_replaced(self):
        assert normalize_method_name("srv", "fs.read") == "fs_read"

    def test_empty_after_normalize(self):
        assert normalize_method_name("srv", "...") == ""
        assert normalize_method_name("srv", "") == ""

    def test_call_name_too_long(self):
        assert normalize_method_name("s" * 32, "t" * 31) == ""
        assert normalize_method_name("s" * 32, "t" * 30) == "t" * 30


class TestArgsSpec:
    def test_basic_types_and_required(self):
        spec = args_spec({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "路径"},
                "count": {"type": "integer", "default": 3},
                "ratio": {"type": "number"},
                "flag": {"type": "boolean"},
                "items": {"type": "array"},
                "opts": {"type": "object"},
            },
            "required": ["path"],
        })
        assert spec["path"] == {"type": "str", "required": True, "desc": "路径"}
        assert spec["count"]["type"] == "int"
        assert spec["count"]["default"] == 3
        assert spec["count"]["required"] is False
        assert spec["ratio"]["type"] == "float"
        assert spec["flag"]["type"] == "bool"
        assert spec["items"]["type"] == "list"
        assert spec["opts"]["type"] == "dict"

    def test_union_null_and_enum(self):
        spec = args_spec({"properties": {
            "mode": {"type": ["string", "null"], "enum": ["a", "b"]},
        }})
        assert spec["mode"]["type"] == "str"
        assert spec["mode"]["enum"] == ["a", "b"]

    def test_local_ref_and_nested_object(self):
        spec = args_spec({
            "properties": {
                "target": {"$ref": "#/$defs/Target"},
                "filter": {"type": "object",
                           "properties": {"name": {"type": "string"}}},
            },
            "$defs": {"Target": {"type": "string", "description": "目标"}},
        })
        assert spec["target"]["type"] == "str"
        assert spec["filter"]["type"] == "dict"
        assert "对象结构" in spec["filter"]["desc"]

    def test_unmapped_type_notes_json_and_falls_back_to_name(self):
        spec = args_spec({"properties": {
            "value": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        }})
        assert spec["value"]["type"] == "any"
        assert "JSON" in spec["value"]["desc"]
        assert "value" in spec["value"]["desc"]

    def test_no_properties(self):
        assert args_spec(None) == {}
        assert args_spec({"type": "object"}) == {}


class TestResultOutput:
    def test_text_and_structured(self):
        out = result_output("srv", "read", {
            "content": [{"type": "text", "text": "第一行"},
                        {"type": "text", "text": "第二行"}],
            "structuredContent": {"size": 3},
        })
        assert out["body"] == "第一行\n\n第二行"
        assert out["data"] == {"size": 3}
        assert "srv__read" in out["headline"]

    def test_image_and_unknown_blocks(self):
        out = result_output("srv", "shot", {"content": [
            {"type": "image", "data": "aGk=", "mimeType": "image/png"},
            {"type": "audio", "data": "aGk=", "mimeType": "audio/wav"},
        ]})
        assert out["images"] == [{"base64": "aGk=", "mime": "image/png"}]
        assert "audio/wav" in out["body"]

    def test_structured_non_dict_goes_to_body(self):
        out = result_output("srv", "list", {
            "content": [], "structuredContent": [1, 2]})
        assert "data" not in out
        assert "[1, 2]" in out["body"]

    def test_is_error(self):
        out = result_output("srv", "read", {
            "isError": True,
            "content": [{"type": "text", "text": "文件不存在"}]})
        assert out == {"error": "文件不存在"}
