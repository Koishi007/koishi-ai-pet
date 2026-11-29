#!/usr/bin/env python3
"""控制桥的依赖准备：检测 Node 并执行 npm install。

用法：
    python scripts/setup_game_bridge.py           # 检测并安装
    python scripts/setup_game_bridge.py --check   # 只检测，不安装
    python scripts/setup_game_bridge.py --machine # 进度行供桌宠面板解析

安装输出不参与就绪判定：桥的就绪行只认带固定前缀的那一行。
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "game-bridge"
NODE = shutil.which("node")

STEP_PREFIX = "KOISHI_SETUP_STEP "
DONE_PREFIX = "KOISHI_SETUP_DONE "
FAIL_PREFIX = "KOISHI_SETUP_FAIL "

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _step(machine: bool, text: str) -> None:
    if machine:
        print(f"{STEP_PREFIX}{text}", flush=True)


def find_node() -> str | None:
    return shutil.which("node")


def find_npm() -> str | None:
    return shutil.which("npm")


def _required_packages() -> tuple[str, ...]:
    """要解析的包：以 package.json 的 dependencies 为准，不另维护名单。"""
    try:
        manifest = json.loads((BRIDGE / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ()
    return tuple(sorted((manifest.get("dependencies") or {}).keys()))


def deps_installed() -> bool:
    """逐个校验桥声明的包能否解析；目录存在不代表安装完成。"""
    if NODE is None:
        return False
    packages = _required_packages()
    if not packages:
        return False
    result = subprocess.run(
        [NODE, "-e",
         "const pkgs = %s;"
         "const missing = pkgs.filter((name) => {"
         "  try { require.resolve(name); return false; } catch (e) { return true; }"
         "});"
         "process.stdout.write(missing.join(','));" % json.dumps(list(packages))],
        cwd=BRIDGE, capture_output=True, text=True, encoding="utf-8",
        creationflags=_NO_WINDOW)
    if result.returncode != 0:
        return False
    return not (result.stdout or "").strip()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="准备游戏控制桥的 Node 依赖")
    parser.add_argument("--check", action="store_true", help="只检测，不安装")
    parser.add_argument("--machine", action="store_true",
                        help="输出供桌宠面板解析的进度行")
    args = parser.parse_args(argv)
    machine = args.machine

    def fail(message: str) -> int:
        print(f"{FAIL_PREFIX}{message}" if machine else message, file=sys.stderr)
        return 1

    if not BRIDGE.is_dir():
        return fail(f"缺少控制桥目录：{BRIDGE}")

    node = find_node()
    npm = find_npm()
    if node is None or npm is None:
        return fail("未找到 node 或 npm，先安装 Node.js 18 以上版本")
    if not machine:
        print(f"node: {node}")
        print(f"npm:  {npm}")

    _step(machine, "检查桥依赖")
    if deps_installed():
        _step(machine, "依赖已就绪")
        print(f"{DONE_PREFIX}依赖已就绪" if machine else "依赖已就绪，无需安装")
        return 0
    if args.check:
        return fail("依赖缺失，运行 python scripts/setup_game_bridge.py 安装")

    _step(machine, "正在下载依赖，首次安装可能要几分钟")
    result = subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=BRIDGE,
                            creationflags=_NO_WINDOW)
    if result.returncode != 0:
        return fail("npm install 失败，检查网络或代理后重试")
    _step(machine, "依赖安装完成")
    print(f"{DONE_PREFIX}依赖安装完成" if machine else "依赖安装完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
