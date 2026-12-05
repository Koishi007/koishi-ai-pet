"""操作指引：按主题取 guidance_docs 目录下的 markdown 正文。"""

from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent / "guidance_docs"

# 每个主题文件首行形如 `# 显示名：一句话说明`，正文用陈述句写事实与约束
_CACHE: dict[str, tuple[str, str, str]] = {}


def _load() -> dict[str, tuple[str, str, str]]:
    if _CACHE:
        return _CACHE
    for path in sorted(DIRECTORY.glob("*.md")):
        body = path.read_text(encoding="utf-8").strip()
        head, _, _ = body.partition("\n")
        title = head.lstrip("#").strip()
        name, _, summary = title.partition("：")
        _CACHE[path.stem] = (name.strip() or path.stem, summary.strip(), body)
    return _CACHE


def topics() -> list[str]:
    """全部主题名，按文件名排序。"""
    return list(_load())


def names() -> list[tuple[str, str]]:
    """主题名与显示名，供工具描述与索引使用。"""
    return [(key, name) for key, (name, _, _) in _load().items()]


def index_text() -> str:
    """系统提示里的主题清单，一行一个主题。"""
    rows = [f"- {key}（{name}）：{summary}"
            for key, (name, summary, _) in _load().items()]
    return "操作指引（需要细节时调 `guidance({topic})`，不带 topic 列清单）：\n" + "\n".join(rows)


def resolve(topic: str) -> str:
    """把主题名归一化为文件名。"""
    raw = str(topic or "").strip()
    stripped = raw.replace("（", "(").replace("）", ")")
    if "(" in stripped:
        stripped = stripped.split("(", 1)[0]
    wanted = stripped.strip().lower()
    table = _load()
    if not wanted or wanted in table:
        return wanted
    for key, (display, _, _) in table.items():
        if wanted == display.strip().lower():
            return key
    return wanted


def text(topic: str = "") -> str:
    """主题正文；主题为空或不存在时返回主题清单。"""
    table = _load()
    key = resolve(topic)
    if not key:
        return index_text()
    found = table.get(key)
    if found is None:
        names = "、".join(table)
        return f"没有 {topic} 这份指引；可用的有：{names}"
    return found[2]