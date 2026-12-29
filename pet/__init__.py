"""Koishi AI Pet 桌宠程序包；pet/ 下按 action、agent、brain、food、game、pulse、tools、ui、voice 分层。"""

import os as _os

# 尽早安装崩溃信息收集钩子；即使安装失败也不阻塞主程序启动
# 更新脚本调用 python -m pet.* 子命令时设 KOISHI_SKIP_CRASH_HOOK=1 跳过，避免覆盖运行中桌宠的启动标记
if _os.environ.get("KOISHI_SKIP_CRASH_HOOK") != "1":
    try:
        from pet.crash_reporter import install as _install_crash_reporter

        _crash_reporter = _install_crash_reporter()
    except Exception:
        pass

