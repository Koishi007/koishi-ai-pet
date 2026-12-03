"""正版登录：拉起设备码授权子进程，把验证码与进度交给面板；凭据落在 app_dir()/minecraft_auth。"""

import logging
import shutil
import subprocess
import threading
import webbrowser
from pathlib import Path

from pet.settings import app_dir

logger = logging.getLogger(__name__)

CODE_PREFIX = "KOISHI_MC_CODE "
DONE_PREFIX = "KOISHI_MC_DONE "

# 子进程不创建控制台窗口
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 设备码在浏览器里要人工确认，给足时间；超时后子进程由调用方停止
LOGIN_TIMEOUT_S = 600

# 缓存文件名形如 <账号哈希>_live-cache.json，只有 live 那份存在才算登录过
_CACHE_MARKER = "_live-cache"
ACCOUNT_MARKER = "account.txt"


def login_script() -> Path:
    """登录脚本路径：Minecraft 桥代码目录下。"""
    root = Path(__file__).resolve().parents[3]
    return root / "game-bridge" / "src" / "games" / "minecraft" / "login.js"


def auth_directory() -> str:
    """登录缓存目录；与 game-bridge/src/games/minecraft/login.js 写入的位置一致。"""
    return str(Path(app_dir()) / "minecraft_auth")


def node_available() -> bool:
    return shutil.which("node") is not None


def has_cache(cache_dir: str) -> bool:
    """是否已存在登录缓存；只说明登录过，不代表 token 仍有效。"""
    directory = Path(cache_dir)
    if not directory.is_dir():
        return False
    return any(_CACHE_MARKER in item.name for item in directory.iterdir())


def clear_cache(cache_dir: str) -> None:
    """清除登录缓存；账号切换或需重新授权时调用。"""
    directory = Path(cache_dir)
    if directory.is_dir():
        shutil.rmtree(directory, ignore_errors=True)


def remember_account(cache_dir: str, account: str) -> None:
    """记下这份缓存属于哪个账号，登录态判断据此区分。"""
    directory = Path(cache_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / ACCOUNT_MARKER).write_text(account.strip(), encoding="utf-8")


def cached_account(cache_dir: str) -> str:
    """缓存对应的账号；没有记录时返回空串。"""
    try:
        return (Path(cache_dir) / ACCOUNT_MARKER).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


class LoginProcess:
    """一次设备码登录；设备码与结果经回调交给界面。"""

    def __init__(self, account: str, cache_dir: str, node: str = "node"):
        self._account = account
        self._cache_dir = cache_dir
        self._node = node
        self._process = None
        self._thread = None
        self._stderr_tail: list[str] = []
        self.code = ""
        self.url = ""
        self.profile = ""
        self.error = ""
        self._done = threading.Event()

    def start(self, on_code=None, on_done=None) -> None:
        """拉起子进程；`on_code(url, code)` 与 `on_done(profile, error)` 在子线程调用。"""
        script = login_script()
        self._process = subprocess.Popen(
            [self._node, str(script), "--account", self._account,
             "--cache-dir", self._cache_dir, "--machine"],
            cwd=str(script.parents[3]),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
            creationflags=_NO_WINDOW)
        self._thread = threading.Thread(
            target=self._read, args=(on_code, on_done), daemon=True)
        self._thread.start()

    def _drain_stderr(self) -> None:
        """常驻排空 stderr；管道写满会让子进程阻塞在写，登录永不结束。"""
        process = self._process
        if process is None or process.stderr is None:
            return
        for line in process.stderr:
            if line.strip():
                self._stderr_tail.append(line.strip())
                del self._stderr_tail[:-20]

    def _read(self, on_code, on_done) -> None:
        process = self._process
        drain = threading.Thread(target=self._drain_stderr, daemon=True)
        drain.start()
        try:
            for line in process.stdout:
                line = line.strip()
                if line.startswith(CODE_PREFIX):
                    parts = line[len(CODE_PREFIX):].split(" ", 1)
                    self.url = parts[0]
                    self.code = parts[1] if len(parts) > 1 else ""
                    if on_code is not None:
                        on_code(self.url, self.code)
                elif line.startswith(DONE_PREFIX):
                    self.profile = line[len(DONE_PREFIX):].strip()
        except Exception as e:
            self.error = str(e)
        code = process.wait()
        drain.join(timeout=1)
        if code != 0 and not self.error:
            self.error = (self._stderr_tail[-1] if self._stderr_tail else "登录失败")
        if self.error:
            logger.warning(f"[playtogether] minecraft login failed: {self.error}")
        self._done.set()
        if on_done is not None:
            on_done(self.profile, self.error)

    def stop(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()

    def wait(self, timeout: float) -> bool:
        return self._done.wait(timeout)


def open_browser(url: str) -> None:
    """打开授权页面；失败不影响登录，验证码已在面板显示。"""
    try:
        webbrowser.open(url)
    except Exception as e:
        logger.warning(f"[playtogether] open browser failed: {e}")
