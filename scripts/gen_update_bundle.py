#!/usr/bin/env python3
"""生成根目录 update_bundle.json；--check 校验是否与当前 HEAD / tag / update.sh 一致。"""

import argparse
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "update_bundle.json"

_SKIP_SEGMENTS = frozenset({".git", "venv", ".venv", "__pycache__", "logs"})
_PROTECTED_NAMES = frozenset({
    "config.json", "credential.json", ".deps_installed",
    "update.bat", "update.sh", ".update_sync_state.json", "update_bundle.json",
})
_SKIP_SUFFIXES = (".new", ".pyc", ".log", ".db")


def _is_cleanable(rel: str) -> bool:
    """与 pet/update_sync.py 的路径保护规则保持一致。"""
    if not rel or "\\" in rel:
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


def _git_bytes(args: list[str]) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL)


def _archive_files(ref: str) -> set[str]:
    raw = _git_bytes(["archive", "--format=tar", ref])
    files: set[str] = set()
    with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
        for m in tf.getmembers():
            if m.isfile() or m.issym():
                files.add(PurePosixPath(m.name).as_posix())
    return files


def _legacy_sh_hashes(tags: list[str]) -> list[str]:
    hashes: set[str] = set()
    for tag in tags:
        try:
            raw = _git_bytes(["show", f"{tag}:update.sh"])
        except subprocess.CalledProcessError:
            continue  # 早期 tag 没有 update.sh
        if b"update.sh.new" in raw:
            continue
        normalized = raw.replace(b"\r\n", b"\n")
        hashes.add(hashlib.sha256(normalized).hexdigest())
    return sorted(hashes)


def render() -> str:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    tags = subprocess.check_output(
        ["git", "tag", "--list", "v*", "--sort=version:refname"],
        cwd=ROOT, text=True, encoding="utf-8",
    ).split()

    union_hist: set[str] = set()
    for tag in tags:
        union_hist.update(_archive_files(tag))
    current_files = _archive_files("HEAD")

    head_files = set(_git_bytes(["ls-tree", "-r", "--name-only", "HEAD"]).decode("utf-8").splitlines())
    obsolete = sorted(
        rel for rel in union_hist - current_files
        if _is_cleanable(rel) and rel not in head_files
    )
    hashes = _legacy_sh_hashes(tags)

    sh_text = (ROOT / "update.sh").read_bytes().decode("utf-8").replace("\r\n", "\n")
    if "update.sh.new" not in sh_text or "pet.update_sync" not in sh_text:
        raise SystemExit("根目录 update.sh 尚未包含 .new 自举与清理逻辑，拒绝生成 update_bundle.json")

    data = {
        "version": version,
        "obsolete_files": obsolete,
        "update_sh_legacy_sha256": hashes,
        "update_sh_text": sh_text,
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成根目录 update_bundle.json")
    parser.add_argument("--check", action="store_true", help="只校验，不写入")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    content = render()
    if args.check:
        current = OUT_PATH.read_text(encoding="utf-8") if OUT_PATH.is_file() else None
        if current != content:
            print("update_bundle.json 已过期，请运行 python scripts/gen_update_bundle.py")
            return 1
        print("update_bundle.json 与 HEAD / tag / update.sh 一致")
        return 0

    OUT_PATH.write_text(content, encoding="utf-8", newline="\n")
    print(f"写入 update_bundle.json（{len(content.splitlines())} 行）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
