#!/usr/bin/env python3
"""控制桥的依赖准备：检测 Node 并执行 npm install。

用法：
    python scripts/setup_game_bridge.py           # 检测并安装
    python scripts/setup_game_bridge.py --check   # 只检测，不安装

安装输出不参与就绪判定：桥的就绪行只认带固定前缀的那一行。
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "game-bridge"


def find_node() -> str | None:
    return shutil.which("node")


def find_npm() -> str | None:
    return shutil.which("npm")


def deps_installed() -> bool:
    return (BRIDGE / "node_modules").is_dir()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="准备游戏控制桥的 Node 依赖")
    parser.add_argument("--check", action="store_true", help="只检测，不安装")
    args = parser.parse_args(argv)

    if not BRIDGE.is_dir():
        print(f"缺少控制桥目录：{BRIDGE}", file=sys.stderr)
        return 1

    node = find_node()
    npm = find_npm()
    if node is None or npm is None:
        print("未找到 node 或 npm，先安装 Node.js 18 以上版本", file=sys.stderr)
        return 1
    print(f"node: {node}")
    print(f"npm:  {npm}")

    if deps_installed():
        print("依赖已就绪，无需安装")
        return 0
    if args.check:
        print("依赖缺失，运行 python scripts/setup_game_bridge.py 安装", file=sys.stderr)
        return 1

    result = subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=BRIDGE)
    if result.returncode != 0:
        print("npm install 失败，按上面的输出处理", file=sys.stderr)
        return result.returncode
    print("依赖安装完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
