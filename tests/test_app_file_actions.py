"""装配层文件动作的冒烟测试。

pet/app.py 只在进程入口被导入，此前没有测试覆盖；这里用桩 dispatcher 触发两条动作分支，
断言后台线程能启动、正文能送达，不构造 QApplication 与 PetWindow。
"""

import logging
import threading

from pet.app import (_FileActionDispatcher, _file_meta_lines, _run_tool_file_action,
                     _start_file_action)
from pet.file_intake import KIND_LABELS, FileRef
from pet.file_intake.sniff import make_ref
from pet.tools.context import TOOL_CTX
from pet.tools.registry import TOOL_REGISTRY


class _SpeechSpy:
    """替代 TOOL_CTX.speech，记录核心替工具播报的提示。"""

    def __init__(self):
        self.calls = []
        self.done = threading.Event()

    def __call__(self, text, duration=5000):
        self.calls.append(text)
        self.done.set()


def _register_tool(monkeypatch, action_id, handler, accepts="any"):
    monkeypatch.setattr(TOOL_REGISTRY, "file_actions", lambda: [
        {"tool": "probe", "id": action_id, "label": "探测",
         "handler": handler, "accepts": accepts}])


class _Signal:
    """替代 _FileActionDispatcher.ready：记录 emit 参数并放行等待。"""

    def __init__(self):
        self.calls = []
        self.done = threading.Event()

    def emit(self, *args):
        self.calls.append(args)
        self.done.set()


class _Dispatcher:
    def __init__(self):
        self.ready = _Signal()


def _text_ref(tmp_path, body: str = "恋恋的测试文本"):
    path = tmp_path / "note.txt"
    path.write_text(body, encoding="utf-8")
    return make_ref(str(path)), body


def test_core_action_reads_body_in_thread(tmp_path):
    ref, body = _text_ref(tmp_path)
    dispatcher = _Dispatcher()
    _start_file_action(dispatcher, "taste", [ref])
    assert dispatcher.ready.done.wait(5), "后台读取未回调"
    action_id, refs, image, text, message = dispatcher.ready.calls[0]
    assert action_id == "taste"
    assert list(refs) == [ref]
    assert image is None
    assert body in text
    assert message == ""


def test_tool_action_calls_handler_in_thread(monkeypatch, tmp_path):
    ref, _ = _text_ref(tmp_path)
    seen = []
    done = threading.Event()

    def handler(files):
        seen.append(files)
        done.set()

    _register_tool(monkeypatch, "x", handler)
    _run_tool_file_action("tool:probe:x", [ref])
    assert done.wait(5), "工具 handler 未被调用"
    assert [r.name for r in seen[0]] == ["note.txt"]


def test_tool_failure_summary_is_spoken(monkeypatch, tmp_path):
    ref, _ = _text_ref(tmp_path)
    spy = _SpeechSpy()
    monkeypatch.setattr(TOOL_CTX, "speech", spy)
    _register_tool(monkeypatch, "x", lambda files: {"ok": False, "summary": "读不出文字"})
    _run_tool_file_action("tool:probe:x", [ref])
    assert spy.done.wait(5), "失败提示未播出"
    assert spy.calls == ["读不出文字"]


def test_tool_success_stays_silent(monkeypatch, tmp_path):
    ref, _ = _text_ref(tmp_path)
    spy = _SpeechSpy()
    ran = threading.Event()
    monkeypatch.setattr(TOOL_CTX, "speech", spy)
    _register_tool(monkeypatch, "x",
                   lambda files: (ran.set(), {"ok": True, "summary": "已收进知识库 1 份"})[1])
    _run_tool_file_action("tool:probe:x", [ref])
    assert ran.wait(5), "工具 handler 未被调用"
    assert spy.calls == []


def test_tool_exception_reports_generic_summary(monkeypatch, tmp_path):
    ref, _ = _text_ref(tmp_path)
    spy = _SpeechSpy()

    def handler(files):
        raise RuntimeError("boom")

    monkeypatch.setattr(TOOL_CTX, "speech", spy)
    _register_tool(monkeypatch, "x", handler)
    _run_tool_file_action("tool:probe:x", [ref])
    assert spy.done.wait(5), "异常未转成提示"
    assert len(spy.calls) == 1
    assert spy.calls[0].strip()
    assert "boom" not in spy.calls[0]


class _AgentStub:
    """记录 trigger 参数，不启动任何管线。"""

    def __init__(self):
        self.calls = []

    def trigger(self, intent, **kwargs):
        self.calls.append((intent, kwargs))


def test_taste_branch_disables_cooldown(tmp_path):
    ref, _ = _text_ref(tmp_path)
    agent = _AgentStub()
    _FileActionDispatcher(agent)._dispatch("taste", [ref], None, "正文")

    intent, kwargs = agent.calls[0]
    assert intent == "interact"
    assert kwargs["cooldown_ms"] == 0


def test_read_branch_sends_meta_as_message(tmp_path):
    ref, _ = _text_ref(tmp_path)
    agent = _AgentStub()
    _FileActionDispatcher(agent)._dispatch("read", [ref], None, "正文")

    intent, kwargs = agent.calls[0]
    assert intent == "analyze"
    message = kwargs["message"]
    assert ref.name in message
    assert KIND_LABELS["text"] in message
    assert str(ref.size) in message
    assert "正文" not in message
    assert kwargs["attachment_text"] == "正文"


def test_read_branch_appends_user_message(tmp_path):
    ref, _ = _text_ref(tmp_path)
    agent = _AgentStub()
    _FileActionDispatcher(agent)._dispatch("read", [ref], None, "正文", "看这个")

    intent, kwargs = agent.calls[0]
    assert intent == "analyze"
    assert kwargs["message"].endswith("看这个")


def test_taste_branch_appends_user_message(tmp_path):
    ref, _ = _text_ref(tmp_path)
    agent = _AgentStub()
    _FileActionDispatcher(agent)._dispatch("taste", [ref], None, "正文", "尝一下")

    intent, kwargs = agent.calls[0]
    assert intent == "interact"
    assert kwargs["hint"].endswith("尝一下")


def test_ready_signal_accepts_message(tmp_path):
    """信号自带参数表：少声明一个会在线程里抛 TypeError，界面直接崩。"""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])  # noqa: F841 持有引用
    ref, _ = _text_ref(tmp_path)
    agent = _AgentStub()
    dispatcher = _FileActionDispatcher(agent)
    dispatcher.ready.emit("read", [ref], None, "正文", "看这个")

    assert agent.calls, "信号没有把参数送到 _dispatch"


def test_session_push_carries_jpeg_image(monkeypatch, tmp_path):
    """一起玩期间：图片压成 JPEG 入队，文字用气泡输入框那句。"""
    import pet.app as app_module
    from PIL import Image

    pushed = []

    class _SessionStub:
        def push(self, type_id, text, **kwargs):
            pushed.append((type_id, text, kwargs))

        def pump(self):
            pushed.append(("pump", "", {}))

    monkeypatch.setattr(app_module, "get_playtogether_session", lambda: _SessionStub())
    ref, _ = _text_ref(tmp_path)
    app_module._push_session_image([ref], Image.new("RGB", (2000, 1000)), "看这个", "元信息")

    type_id, text, kwargs = pushed[0]
    assert type_id == "image"
    assert text == "看这个"
    image = kwargs["images"][0]
    assert image["mime"] == "image/jpeg"
    assert image["base64"]


def test_dispatch_routes_to_session_when_active(monkeypatch, tmp_path):
    import pet.app as app_module
    from PIL import Image

    pushed = []

    class _SessionStub:
        def push(self, type_id, text, **kwargs):
            pushed.append((type_id, text))

        def pump(self):
            pass

    monkeypatch.setattr(app_module, "session_active", lambda: True)
    monkeypatch.setattr(app_module, "get_playtogether_session", lambda: _SessionStub())
    ref, _ = _text_ref(tmp_path)
    agent = _AgentStub()
    app_module._FileActionDispatcher(agent)._dispatch(
        "show", [ref], Image.new("RGB", (8, 8)), "", "看这个")

    assert pushed and pushed[0][0] == "image"
    assert not agent.calls, "会话里不应再走 analyze/interact"


def test_meta_lines_include_kind_and_size(tmp_path):
    ref, _ = _text_ref(tmp_path)
    lines = _file_meta_lines([ref])
    assert len(lines) == 1
    assert ref.name in lines[0]
    assert KIND_LABELS["text"] in lines[0]
    assert str(ref.size) in lines[0]


def test_meta_lines_skip_dir_size(tmp_path):
    ref = FileRef(path=str(tmp_path), name="d", suffix="", size=0, kind="dir")
    line = _file_meta_lines([ref])[0]
    assert ref.name in line
    assert KIND_LABELS["dir"] in line
    assert str(ref.size) not in line


def test_missing_tool_action_only_warns(monkeypatch, tmp_path, caplog):
    """注册表里查不到的动作不抛异常，只留一条告警。"""
    ref, _ = _text_ref(tmp_path)
    spy = _SpeechSpy()
    monkeypatch.setattr(TOOL_CTX, "speech", spy)
    monkeypatch.setattr(TOOL_REGISTRY, "file_actions", lambda: [])
    with caplog.at_level(logging.WARNING, logger="pet.app"):
        _run_tool_file_action("tool:gone:x", [ref])
    assert [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert spy.calls == []
