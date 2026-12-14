"""MCP 工具定义与结果的翻译：名字归一化、参数 spec、规范输出。"""

from __future__ import annotations

import json
import re

from pet.tools.output import IMAGES_SCHEMA

MCP_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": {"type": "string", "x-role": "headline"},
        "body": {"type": "string", "x-role": "body"},
        "data": {"type": "object", "x-role": "data"},
        "images": IMAGES_SCHEMA,
    },
}

_INVALID_NAME_CHARS = re.compile(r"[^A-Za-z0-9_-]")
_TYPE_MAP = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
    "array": "list",
    "object": "dict",
}


def normalize_method_name(server: str, tool_name: str) -> str:
    """工具名归一化为方法名；不合规或调用名超长返回空串。"""
    name = _INVALID_NAME_CHARS.sub("_", tool_name or "")
    if not name.strip("_"):
        return ""
    if len(server) + 2 + len(name) > 64:
        return ""
    return name


def _resolve_ref(schema: dict, root: dict) -> dict:
    ref = schema.get("$ref")
    if not isinstance(ref, str):
        return schema
    for prefix in ("#/$defs/", "#/definitions/"):
        if ref.startswith(prefix):
            target = (root.get(prefix[2:-1]) or {}).get(ref[len(prefix):])
            if isinstance(target, dict):
                merged = {**target, **{k: v for k, v in schema.items()
                                        if k != "$ref"}}
                return merged
    return schema


def _spec_of(name: str, prop: dict, root: dict, required: bool) -> dict:
    prop = _resolve_ref(prop if isinstance(prop, dict) else {}, root)
    desc = str(prop.get("description") or name)
    type_name = prop.get("type")
    if isinstance(type_name, list):
        non_null = [t for t in type_name if t != "null"]
        type_name = non_null[0] if len(non_null) == 1 else None
    spec_type = _TYPE_MAP.get(type_name, "any")
    if spec_type == "any":
        desc = (desc + "（按 JSON 传入）").strip()
    if spec_type == "dict" and prop.get("properties"):
        summary = json.dumps(prop, ensure_ascii=False)
        desc = (desc + f" 对象结构：{summary}").strip()
    spec: dict = {"type": spec_type, "required": required, "desc": desc}
    if "default" in prop:
        spec["default"] = prop["default"]
        spec["required"] = False
    if isinstance(prop.get("enum"), list) and prop["enum"]:
        spec["enum"] = prop["enum"]
    return spec


def args_spec(input_schema) -> dict:
    """inputSchema 转执行器 args spec。"""
    if not isinstance(input_schema, dict):
        return {}
    properties = input_schema.get("properties")
    if not isinstance(properties, dict):
        return {}
    required = set(input_schema.get("required") or [])
    return {str(name): _spec_of(str(name), prop, input_schema,
                                name in required)
            for name, prop in properties.items()}


def result_output(server: str, tool_name: str, result: dict) -> dict:
    """tools/call 结果转规范输出；isError 转错误通道写法。"""
    body_parts: list[str] = []
    images: list[dict] = []
    for block in result.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            body_parts.append(str(block.get("text") or ""))
        elif kind == "image":
            images.append({"base64": str(block.get("data") or ""),
                           "mime": str(block.get("mimeType") or "")})
        elif kind == "resource":
            resource = block.get("resource") or {}
            if resource.get("text") is not None:
                body_parts.append(str(resource["text"]))
            else:
                body_parts.append(
                    f"[资源 {resource.get('uri', '')} "
                    f"{resource.get('mimeType', '')}]")
        elif kind == "resource_link":
            body_parts.append(
                f"[资源链接 {block.get('name', '')} {block.get('uri', '')}]")
        elif kind == "audio":
            body_parts.append(f"[音频 {block.get('mimeType', '')}]")
        else:
            body_parts.append(f"[不支持的内容类型 {kind}]")
    structured = result.get("structuredContent")
    data = structured if isinstance(structured, dict) else None
    if structured is not None and data is None:
        body_parts.append(json.dumps(structured, ensure_ascii=False))
    body = "\n\n".join(part for part in body_parts if part)
    if result.get("isError"):
        return {"error": body or f"{server}__{tool_name} 执行失败"}
    output: dict = {"headline": f"{server}__{tool_name} 执行成功",
                    "body": body}
    if data is not None:
        output["data"] = data
    if images:
        output["images"] = images
    return output
