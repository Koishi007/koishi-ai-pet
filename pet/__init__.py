"""Koishi AI Pet 桌宠程序包；pet/ 下按 action、agent、brain、food、game、pulse、tools、ui、voice 分层。"""

# 尽早安装崩溃信息收集钩子；即使安装失败也不阻塞主程序启动
try:
    from pet.crash_reporter import install as _install_crash_reporter

    _crash_reporter = _install_crash_reporter()
except Exception:
    pass

