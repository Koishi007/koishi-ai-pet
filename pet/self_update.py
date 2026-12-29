"""启动时应用遗留的 update 脚本更新"""

import logging
import os
from pathlib import Path

from pet.update_sync import repair_legacy_update_sh, run_startup_cleanup

logger = logging.getLogger(__name__)


def apply_pending_update_scripts(root: Path | None = None) -> None:
    """应用 update.*.new 脚本，并执行 update.sh 修复与废弃文件清理。"""
    if root is None:
        root = Path(__file__).resolve().parent.parent
    for name in ("update.bat.new", "update.sh.new"):
        src = root / name
        if not src.is_file():
            continue
        dst = root / name.removesuffix(".new")
        if dst.name == "update.sh":
            try:
                os.chmod(src, src.stat().st_mode | 0o111)
            except OSError as e:
                logger.warning(f"[SelfUpdate] 设置 {name} 执行权限失败（下次启动重试）: {e}")
                continue
        try:
            os.replace(src, dst)
        except OSError as e:
            logger.warning(f"[SelfUpdate] 替换 {name} 失败（下次启动重试）: {e}")
        else:
            logger.info(f"[SelfUpdate] 已应用待更新脚本: {name} -> {dst.name}")
    repair_legacy_update_sh(root)
    run_startup_cleanup(root)
