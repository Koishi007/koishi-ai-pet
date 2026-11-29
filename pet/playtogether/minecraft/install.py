"""桥依赖安装：后台跑 setup_game_bridge.py，把进度逐行交给界面。"""

import logging
import subprocess
import sys
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

STEP_PREFIX = "KOISHI_SETUP_STEP "
DONE_PREFIX = "KOISHI_SETUP_DONE "
FAIL_PREFIX = "KOISHI_SETUP_FAIL "

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def setup_script() -> Path:
    return Path(__file__).resolve().parents[3] / "scripts" / "setup_game_bridge.py"


class InstallProcess:
    """一次依赖安装；进度与结果经回调交给界面。"""

    def __init__(self, python: str | None = None):
        self._python = python or sys.executable
        self._process = None
        self._stderr_tail: list[str] = []
        self.message = ""
        self.error = ""
        self._done = threading.Event()

    def start(self, on_step=None, on_done=None) -> None:
        script = setup_script()
        self._process = subprocess.Popen(
            [self._python, str(script), "--machine"],
            cwd=str(script.parent.parent),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=_NO_WINDOW)
        threading.Thread(
            target=self._read, args=(on_step, on_done), daemon=True).start()

    def _drain_stderr(self) -> None:
        """常驻排空 stderr；管道写满会让子进程阻塞在写，安装永不结束。"""
        process = self._process
        if process is None or process.stderr is None:
            return
        for line in process.stderr:
            if line.strip():
                self._stderr_tail.append(line.strip())
                del self._stderr_tail[:-20]

    def _read(self, on_step, on_done) -> None:
        process = self._process
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        try:
            for line in process.stdout:
                line = line.strip()
                if line.startswith(STEP_PREFIX):
                    self.message = line[len(STEP_PREFIX):].strip()
                    if on_step is not None:
                        on_step(self.message)
                elif line.startswith(DONE_PREFIX):
                    self.message = line[len(DONE_PREFIX):].strip()
        except Exception as e:
            self.error = str(e)
        code = process.wait()
        if code != 0 and not self.error:
            for line in reversed(self._stderr_tail):
                if line.startswith(FAIL_PREFIX):
                    self.error = line[len(FAIL_PREFIX):].strip()
                    break
            else:
                self.error = self._stderr_tail[-1] if self._stderr_tail else "安装失败"
        if self.error:
            logger.warning(f"[playtogether] bridge install failed: {self.error}")
        self._done.set()
        if on_done is not None:
            on_done(self.error)

    def stop(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()

    def wait(self, timeout: float) -> bool:
        return self._done.wait(timeout)
