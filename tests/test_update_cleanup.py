"""更新残留文件清理、纵深防御保护、启动幂等与更新脚本自举修复测试。"""

import hashlib
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from unittest import mock

import pytest

from _helpers import PROJECT_ROOT, read_script
from pet import update_sync
from pet.self_update import apply_pending_update_scripts


def _touch(path: Path, content: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _write_bundle(root: Path, *, version: str = "1.9.0", obsolete=(), hashes=(), sh_text: str = "") -> None:
    (root / "update_bundle.json").write_text(
        json.dumps({
            "version": version,
            "obsolete_files": list(obsolete),
            "update_sh_legacy_sha256": list(hashes),
            "update_sh_text": sh_text,
        }, ensure_ascii=False),
        encoding="utf-8",
    )


def test_cleanup_removes_files_orphan_pyc_and_empty_dirs(tmp_path):
    confirm_py = _touch(tmp_path / "pet/terminal/confirm.py")
    pyc1 = _touch(tmp_path / "pet/terminal/__pycache__/confirm.cpython-312.pyc")
    pyc2 = _touch(tmp_path / "pet/terminal/__pycache__/confirm.cpython-311.pyc")
    other_pyc = _touch(tmp_path / "pet/terminal/__pycache__/other.cpython-312.pyc")
    png = _touch(tmp_path / "assets/actions/idle/1.png")
    webp = _touch(tmp_path / "assets/actions/idle/1.webp")
    # 仅含废弃文件的子目录在清空后应被回收
    only_png = _touch(tmp_path / "assets/actions/old_action/1.png")
    only_py = _touch(tmp_path / "pet/old_pkg/mod.py")
    nested_keep = _touch(tmp_path / "assets/actions/idle/idle.json")

    obsolete = (
        "pet/terminal/confirm.py",
        "assets/actions/idle/1.png",
        "assets/actions/old_action/1.png",
        "pet/old_pkg/mod.py",
        "pet/does_not_exist/ghost.py",
    )
    _write_bundle(tmp_path, obsolete=obsolete)
    removed, failed = update_sync.cleanup_obsolete_files(tmp_path)

    assert failed == []
    assert set(removed) == set(obsolete[:4])
    for gone in (confirm_py, pyc1, pyc2, png, only_png, only_py):
        assert not gone.exists()
    for kept in (other_pyc, webp, nested_keep):
        assert kept.exists()
    assert not (tmp_path / "assets/actions/old_action").exists()
    assert not (tmp_path / "pet/old_pkg").exists()
    assert (tmp_path / "pet/terminal").is_dir()
    assert (tmp_path / "pet").is_dir()
    assert (tmp_path / "assets").is_dir()
    assert tmp_path.is_dir()


def test_cleanup_defense_in_depth_protects_user_and_system_files(tmp_path):
    protected_rel = [
        ".gitignore", ".gitattributes", ".git/HEAD",
        "config.json", "credential.json", "pet/tools/x/config.json", "pet/tools/x/credential.json",
        ".deps_installed", "a.db", "a.db-wal", "a.db-journal", "a.db-shm", "a.log",
        "__pycache__/x.pyc", "pet/__pycache__/x.pyc",
        "update.bat", "update.sh", "update.sh.new", "update.bat.new",
        "venv/Scripts/python.exe", ".venv/bin/python", "logs/app.log", ".venv/x/y.log",
        "pet/Logs/a.log", ".github/workflows/tests.yml",
        # Windows 大小写变体同样必须受保护
        "CONFIG.JSON", "pet/Config.json", "UPDATE.BAT", "X.DB", "X.DB-WAL",
        # 内部 .. 跳转也不能绕过 config.json 保护
        "sub/../config.json",
    ]
    paths = [_touch(tmp_path / rel) for rel in protected_rel]
    abs_keep = _touch(tmp_path / "abs_keep.txt")
    outside_like = [
        str(abs_keep.resolve()),
        abs_keep.resolve().as_posix(),
        "/etc/passwd",
        "../outside.txt",
        "pet/../../outside.txt",
        "pet\\config.json",
        "",
        "update_bundle.json",
    ]
    _write_bundle(tmp_path, obsolete=tuple(protected_rel + outside_like))
    removed, failed = update_sync.cleanup_obsolete_files(tmp_path)

    assert removed == []
    assert failed == []
    for p in paths + [abs_keep]:
        assert p.exists(), f"受保护文件被误删: {p}"
    data = json.loads((tmp_path / "update_bundle.json").read_text(encoding="utf-8"))
    assert data["version"] == "1.9.0"


def test_symlink_parent_outside_root_not_touched(tmp_path):
    outside_dir = tmp_path / "outside_real"
    target_file = _touch(outside_dir / "old.py", "keep")
    # 在子目录 root_a 内建一个指向外部目录的符号链接；不支持时跳过
    root_a = tmp_path / "root_a"
    root_a.mkdir()
    link = root_a / "linked"
    try:
        os.symlink(outside_dir, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")
    try:
        _write_bundle(root_a, obsolete=("linked/old.py",))
        removed, _ = update_sync.cleanup_obsolete_files(root_a)
        assert removed == []
        assert target_file.exists()
    finally:
        link.unlink()


def test_git_workspace_skips_cleanup_repair_and_state(tmp_path):
    (tmp_path / ".git").mkdir()
    legacy_py = _touch(tmp_path / "pet/terminal/confirm.py")
    legacy_sh_text = "#!/usr/bin/env bash\n# old\n"
    _touch(tmp_path / "update.sh", legacy_sh_text)
    digest = hashlib.sha256(legacy_sh_text.encode("utf-8")).hexdigest()
    _write_bundle(
        tmp_path,
        obsolete=("pet/terminal/confirm.py",),
        hashes=[digest],
        sh_text="# new\n# update.sh.new\n",
    )
    apply_pending_update_scripts(tmp_path)

    assert legacy_py.exists()
    assert (tmp_path / "update.sh").read_text(encoding="utf-8") == legacy_sh_text
    assert not (tmp_path / ".update_sync_state.json").exists()


def test_startup_cleanup_version_idempotency(tmp_path):
    _write_bundle(tmp_path, version="1.9.1", obsolete=("pet/old.py",))
    f1 = _touch(tmp_path / "pet/old.py")
    update_sync.run_startup_cleanup(tmp_path)
    assert not f1.exists()
    state_file = tmp_path / ".update_sync_state.json"
    assert json.loads(state_file.read_text(encoding="utf-8"))["cleaned_version"] == "1.9.1"

    # 同版本重复启动不再扫描删除
    f2 = _touch(tmp_path / "pet/old.py")
    update_sync.run_startup_cleanup(tmp_path)
    assert f2.exists()

    # 升级到新版本后重新清理
    _write_bundle(tmp_path, version="1.9.2", obsolete=("pet/old.py",))
    update_sync.run_startup_cleanup(tmp_path)
    assert not f2.exists()
    assert json.loads(state_file.read_text(encoding="utf-8"))["cleaned_version"] == "1.9.2"


def test_startup_cleanup_retries_after_permission_error(tmp_path):
    _write_bundle(tmp_path, version="1.9.1", obsolete=("pet/terminal/confirm.py",))
    target = _touch(tmp_path / "pet/terminal/confirm.py")
    with mock.patch("pathlib.Path.unlink", side_effect=PermissionError("locked")):
        update_sync.run_startup_cleanup(tmp_path)  # 不抛异常
        assert target.exists()
        assert not (tmp_path / ".update_sync_state.json").exists()

    # 解除占用后下次启动能继续重试并写状态
    update_sync.run_startup_cleanup(tmp_path)
    assert not target.exists()
    assert (tmp_path / ".update_sync_state.json").exists()


def test_repair_legacy_skips_outdated_bundle_text(tmp_path):
    legacy = "#!/usr/bin/env bash\n# old\n"
    _touch(tmp_path / "update.sh", legacy)
    digest = hashlib.sha256(legacy.encode("utf-8")).hexdigest()
    _write_bundle(tmp_path, hashes=[digest], sh_text="#!/usr/bin/env bash\n# stale\n")
    update_sync.repair_legacy_update_sh(tmp_path)
    assert (tmp_path / "update.sh").read_text(encoding="utf-8") == legacy


def test_missing_or_invalid_bundle_is_handled(tmp_path, capsys):
    assert update_sync.cleanup_obsolete_files(tmp_path) == ([], [])
    update_sync.run_startup_cleanup(tmp_path)
    assert not (tmp_path / ".update_sync_state.json").exists()
    assert update_sync.main(["cleanup", "--root", str(tmp_path)]) == 1
    assert "missing or invalid" in capsys.readouterr().err

    _touch(tmp_path / "update_bundle.json", "{not valid json")
    update_sync.run_startup_cleanup(tmp_path)
    assert not (tmp_path / ".update_sync_state.json").exists()
    assert update_sync.main(["cleanup", "--root", str(tmp_path)]) == 1


def test_cli_cleanup_writes_state_and_reports_failure_code(tmp_path, capsys):
    _write_bundle(tmp_path, version="1.9.1", obsolete=("pet/terminal/confirm.py",))
    _touch(tmp_path / "pet/terminal/confirm.py")
    rc = update_sync.main(["cleanup", "--root", str(tmp_path)])
    assert rc == 0
    assert not (tmp_path / "pet/terminal/confirm.py").exists()
    assert (tmp_path / ".update_sync_state.json").exists()
    assert "failed=0" in capsys.readouterr().out

    with mock.patch.object(update_sync, "cleanup_obsolete_files", return_value=([], ["pet/x.py"])):
        rc = update_sync.main(["cleanup", "--root", str(tmp_path)])
    assert rc == 1


def test_cli_module_subprocess_skips_crash_hook(tmp_path):
    # 设 KOISHI_SKIP_CRASH_HOOK=1 时，导入 pet 包不会加载 crash_reporter 或改写仓库 startup.state
    _write_bundle(tmp_path)
    marker = PROJECT_ROOT / "logs" / "startup.state"
    before = marker.read_bytes() if marker.exists() else None
    env = dict(os.environ)
    env["KOISHI_SKIP_CRASH_HOOK"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "pet.update_sync", "cleanup", "--root", str(tmp_path)],
        cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "removed=0 failed=0" in proc.stdout
    after = marker.read_bytes() if marker.exists() else None
    assert after == before

    check = subprocess.run(
        [sys.executable, "-B", "-c", "import sys, pet; print('pet.crash_reporter' in sys.modules)"],
        cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=60,
    )
    assert check.returncode == 0, check.stderr
    assert check.stdout.strip().endswith("False")


def test_scripts_contain_self_bootstrap_and_cleanup_hooks():
    sh = read_script("update.sh")
    assert '"$SCRIPT_DIR/update.sh.new"' in sh
    assert '"$SCRIPT_DIR/update.bat.new"' in sh
    assert "pet.update_sync" in sh
    # 必须在删除 $TMP_DIR（含 $SRC_DIR）之前执行复制与清理（避开下载失败分支的同名清理）
    assert sh.index("pet.update_sync") < sh.rindex('rm -rf "$TMP_DIR"')
    assert sh.index('"$SCRIPT_DIR/update.sh.new"') < sh.rindex('rm -rf "$TMP_DIR"')
    assert "KOISHI_SKIP_CRASH_HOOK=1" in sh

    bat = read_script("update.bat")
    assert "pet.update_sync" in bat
    assert "KOISHI_SKIP_CRASH_HOOK=1" in bat
    assert bat.index("pet.update_sync") < bat.rindex('del /q "!ZIP_FILE!"')


def test_update_bat_stays_gbk_and_crlf():
    raw = (PROJECT_ROOT / "update.bat").read_bytes()
    text = raw.decode("gbk")  # 非 GBK 编码会直接抛异常
    assert b"\r\n" in raw
    assert raw.replace(b"\r\n", b"").count(b"\n") == 0
    assert "残留文件清理未完成" in text


def test_root_bundle_json_real_data():
    data = json.loads((PROJECT_ROOT / "update_bundle.json").read_text(encoding="utf-8"))
    assert set(data) == {"version", "obsolete_files", "update_sh_legacy_sha256", "update_sh_text"}
    pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["version"] == pyproject["project"]["version"]

    obsolete = data["obsolete_files"]
    assert obsolete == sorted(obsolete)
    assert "pet/terminal/confirm.py" in obsolete
    assert "assets/actions/idle/1.png" in obsolete
    assert all(not p.startswith((".git", "tests/", "docs/", "scripts/")) for p in obsolete)

    hashes = data["update_sh_legacy_sha256"]
    assert hashes and all(len(h) == 64 and all(c in "0123456789abcdef" for c in h) for h in hashes)
    assert data["update_sh_text"] == read_script("update.sh").replace("\r\n", "\n")


def test_cleanup_orphan_pyc_without_source(tmp_path):
    pyc = _touch(tmp_path / "pet/terminal/__pycache__/confirm.cpython-312.pyc")
    _write_bundle(tmp_path, obsolete=("pet/terminal/confirm.py",))
    removed, failed = update_sync.cleanup_obsolete_files(tmp_path)
    assert removed == [] and failed == []
    assert not pyc.exists()


def test_cleanup_pyc_failure_counts_as_failed(tmp_path):
    _touch(tmp_path / "pet/terminal/confirm.py")
    pyc = _touch(tmp_path / "pet/terminal/__pycache__/confirm.cpython-312.pyc")
    _write_bundle(tmp_path, obsolete=("pet/terminal/confirm.py",))
    real_unlink = Path.unlink

    def flaky_unlink(self, missing_ok=False):
        if self.suffix == ".pyc":
            raise PermissionError("locked")
        return real_unlink(self, missing_ok=missing_ok)

    with mock.patch.object(Path, "unlink", flaky_unlink):
        removed, failed = update_sync.cleanup_obsolete_files(tmp_path)
    assert removed == ["pet/terminal/confirm.py"]
    assert failed == ["pet/terminal/confirm.py"]
    assert pyc.exists()


def test_cleanup_symlinked_pycache_not_touched(tmp_path):
    outside = tmp_path / "outside_cache"
    pyc = _touch(outside / "confirm.cpython-312.pyc")
    root_a = tmp_path / "root_a"
    _touch(root_a / "pet/terminal/confirm.py")
    try:
        os.symlink(outside, root_a / "pet/terminal/__pycache__", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")
    _write_bundle(root_a, obsolete=("pet/terminal/confirm.py",))
    removed, failed = update_sync.cleanup_obsolete_files(root_a)
    assert removed == ["pet/terminal/confirm.py"] and failed == []
    assert pyc.exists()
