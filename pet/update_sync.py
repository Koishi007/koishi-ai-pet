"""更新残留文件清理与更新脚本自举修复（纯标准库，数据读根目录 update_bundle.json）。"""

import argparse
import hashlib
import json
import logging
import os
import sys
from pathlib import Path, PurePosixPath

logger = logging.getLogger(__name__)

_BUNDLE_NAME = "update_bundle.json"
_STATE_NAME = ".update_sync_state.json"
_SKIP_SEGMENTS = frozenset({".git", "venv", ".venv", "__pycache__", "logs"})
_PROTECTED_NAMES = frozenset({
    "config.json", "credential.json", ".deps_installed",
    "update.bat", "update.sh", _BUNDLE_NAME, _STATE_NAME,
})
_SKIP_SUFFIXES = (".new", ".pyc", ".log", ".db")


def _load_bundle(root: Path) -> dict | None:
    """读取根目录 update_bundle.json；缺失或格式错误返回 None。"""
    path = root / _BUNDLE_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning(f"[UpdateSync] 读取 {_BUNDLE_NAME} 失败: {e}")
        return None
    return data if isinstance(data, dict) else None


def _is_cleanable(rel: object) -> bool:
    """纵深防御：只放行非保护位置、非敏感类型的规范相对路径。"""
    if not isinstance(rel, str) or not rel or "\\" in rel:
        return False
    p = PurePosixPath(rel)
    if p.is_absolute() or not p.parts or ".." in p.parts:
        return False
    if p.parts[0].startswith("."):
        return False
    if any(seg.lower() in _SKIP_SEGMENTS for seg in p.parts):
        return False
    name = p.name.lower()
    if name in _PROTECTED_NAMES:
        return False
    if name.endswith(_SKIP_SUFFIXES) or ".db-" in name:
        return False
    return True


def _remove_pycache_files(py_file: Path) -> bool:
    """删除 .py 对应的孤儿 .pyc（仅 __pycache__ 下 <stem>.*.pyc），全部成功返回 True。"""
    cache_dir = py_file.parent / "__pycache__"
    if cache_dir.is_symlink() or not cache_dir.is_dir():
        return True
    ok = True
    try:
        prefix = py_file.stem + "."
        for entry in cache_dir.iterdir():
            if entry.name.startswith(prefix) and entry.name.endswith(".pyc") and entry.is_file():
                try:
                    entry.unlink()
                except OSError as e:
                    logger.warning(f"[UpdateSync] 删除孤儿字节码失败 {entry.name}: {e}")
                    ok = False
    except OSError as e:
        logger.warning(f"[UpdateSync] 扫描 __pycache__ 失败: {e}")
        ok = False
    return ok


def _prune_empty_dirs(start: Path, root: Path) -> None:
    """向上回收空目录（仅二级及以下目录，rmdir 对非空目录天然失败）。"""
    d = start
    while d != root and root in d.parents:
        if len(d.relative_to(root).parts) < 2:
            break
        try:
            d.rmdir()
        except OSError:
            break
        d = d.parent


def cleanup_obsolete_files(root: Path) -> tuple[list[str], list[str]]:
    """按根目录 update_bundle.json 的 obsolete_files 清理残留，返回 (已删除, 失败)。"""
    root = root.resolve()
    bundle = _load_bundle(root)
    if bundle is None:
        return [], []
    raw = bundle.get("obsolete_files")
    rels = raw if isinstance(raw, list) else []

    removed: list[str] = []
    failed: list[str] = []
    for rel in rels:
        if not _is_cleanable(rel):
            continue
        target = root.joinpath(*PurePosixPath(rel).parts)
        try:
            parent_real = target.parent.resolve()
            if not parent_real.is_relative_to(root):
                logger.warning(f"[UpdateSync] 父目录解析越出根目录，跳过: {rel}")
                continue
            exists = target.is_symlink() or target.is_file()
            if exists:
                target.unlink()
        except OSError as e:
            logger.warning(f"[UpdateSync] 删除残留文件失败 {rel}: {e}")
            failed.append(rel)
            continue
        if exists:
            removed.append(rel)
        if target.suffix.lower() == ".py" and not _remove_pycache_files(parent_real / target.name):
            failed.append(rel)
        _prune_empty_dirs(parent_real, root)

    if removed:
        logger.info(f"[UpdateSync] 已清理 {len(removed)} 个废弃文件: {removed}")
    if failed:
        logger.warning(f"[UpdateSync] 有 {len(failed)} 个残留文件暂未删除，将稍后重试: {failed}")
    return removed, failed


def _read_state(root: Path) -> dict:
    try:
        data = json.loads((root / _STATE_NAME).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(root: Path, version: str) -> None:
    """原子写入当前版本清理完成标记（失败仅告警，下次启动多扫一次）。"""
    tmp = root / f"{_STATE_NAME}.tmp"
    target = root / _STATE_NAME
    try:
        tmp.write_text(json.dumps({"cleaned_version": version}), encoding="utf-8")
        os.replace(tmp, target)
    except OSError as e:
        logger.warning(f"[UpdateSync] 写入清理状态失败: {e}")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def run_startup_cleanup(root: Path) -> None:
    """启动兜底清理：git 工作区跳过，同一版本全部清理成功后才记录完成。"""
    try:
        if (root / ".git").exists():
            return
        bundle = _load_bundle(root)
        if bundle is None:
            return
        version = bundle.get("version")
        if not isinstance(version, str) or not version:
            return
        if _read_state(root).get("cleaned_version") == version:
            return
        _, failed = cleanup_obsolete_files(root)
        if not failed:
            _write_state(root, version)
    except Exception as e:
        logger.warning(f"[UpdateSync] 启动清理跳过: {e}")


def repair_legacy_update_sh(root: Path) -> None:
    """把命中官方历史哈希的 update.sh 原子替换为新版（含 .new 自举），自定义脚本不动。"""
    try:
        if (root / ".git").exists():
            return
        sh_path = root / "update.sh"
        if not sh_path.is_file():
            return
        bundle = _load_bundle(root)
        if bundle is None:
            return
        text = str(bundle.get("update_sh_text") or "").replace("\r\n", "\n")
        if "update.sh.new" not in text:
            logger.warning("[UpdateSync] 内置 update.sh 缺少 .new 自举逻辑，跳过修复")
            return
        legacy = bundle.get("update_sh_legacy_sha256")
        legacy_set = set(legacy) if isinstance(legacy, list) else set()
        digest = hashlib.sha256(sh_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        if digest not in legacy_set:
            return
        tmp = root / "update.sh.tmp"
        try:
            tmp.write_bytes(text.encode("utf-8"))
            try:
                os.chmod(tmp, 0o755)
            except OSError:
                pass
            os.replace(tmp, sh_path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        logger.info("[UpdateSync] 已修复旧版 update.sh（补齐 .new 自举）")
    except Exception as e:
        logger.warning(f"[UpdateSync] 修复 update.sh 跳过: {e}")


def main(argv: list[str] | None = None) -> int:
    """CLI 入口：python -B -m pet.update_sync cleanup [--root PATH]。"""
    parser = argparse.ArgumentParser(description="更新残留文件清理")
    sub = parser.add_subparsers(dest="command", required=True)
    p_clean = sub.add_parser("cleanup", help="立即清理残留文件")
    p_clean.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args(argv)

    try:
        bundle = _load_bundle(args.root)
        if bundle is None:
            print(f"[UpdateSync] {_BUNDLE_NAME} missing or invalid", file=sys.stderr)
            return 1
        removed, failed = cleanup_obsolete_files(args.root)
    except Exception as e:
        print(f"[UpdateSync] cleanup error: {e!r}", file=sys.stderr)
        return 1
    version = bundle.get("version")
    if not failed and isinstance(version, str) and version:
        _write_state(args.root, version)
    print(f"[UpdateSync] removed={len(removed)} failed={len(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
