"""启动时应用遗留 update.*.new 的自更新逻辑测试。"""

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import pytest

from pet.self_update import apply_pending_update_scripts


@pytest.fixture
def workspace():
    d = Path(tempfile.mkdtemp(prefix="koishi_selfupd_"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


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


def test_replaces_bat(workspace):
    (workspace / "update.bat").write_text("OLD", encoding="gbk")
    (workspace / "update.bat.new").write_text("NEW", encoding="gbk")
    apply_pending_update_scripts(workspace)
    assert (workspace / "update.bat").read_text(encoding="gbk") == "NEW"
    assert not (workspace / "update.bat.new").exists()


def test_replaces_sh_without_existing_target(workspace):
    # 目标不存在时同样完成替换
    (workspace / "update.sh.new").write_text("NEW", encoding="utf-8")
    apply_pending_update_scripts(workspace)
    assert (workspace / "update.sh").read_text(encoding="utf-8") == "NEW"


def test_noop_without_new_files(workspace):
    (workspace / "update.bat").write_text("OLD", encoding="gbk")
    apply_pending_update_scripts(workspace)
    assert (workspace / "update.bat").read_text(encoding="gbk") == "OLD"


def test_replaces_both(workspace):
    (workspace / "update.bat").write_text("OLD", encoding="gbk")
    (workspace / "update.bat.new").write_text("NEWBAT", encoding="gbk")
    (workspace / "update.sh.new").write_text("NEWSH", encoding="utf-8")
    apply_pending_update_scripts(workspace)
    assert (workspace / "update.bat").read_text(encoding="gbk") == "NEWBAT"
    assert (workspace / "update.sh").read_text(encoding="utf-8") == "NEWSH"
    assert not (workspace / "update.bat.new").exists()
    assert not (workspace / "update.sh.new").exists()


def test_failure_is_swallowed_and_new_kept(workspace):
    # 目标名被目录占用 → os.replace 失败 → 不抛异常，.new 保留待下次重试
    (workspace / "update.bat").mkdir()
    (workspace / "update.bat.new").write_text("NEW", encoding="gbk")
    apply_pending_update_scripts(workspace)
    assert (workspace / "update.bat.new").exists()


def test_update_sh_chmod_before_replace(workspace):
    (workspace / "update.sh.new").write_text("NEW", encoding="utf-8")
    with mock.patch("pet.self_update.os.chmod") as m_chmod:
        apply_pending_update_scripts(workspace)
    assert m_chmod.call_count == 1
    assert m_chmod.call_args[0][0] == workspace / "update.sh.new"


def test_update_bat_no_chmod(workspace):
    (workspace / "update.bat.new").write_text("NEW", encoding="gbk")
    with mock.patch("pet.self_update.os.chmod") as m_chmod:
        apply_pending_update_scripts(workspace)
    m_chmod.assert_not_called()


def test_repair_legacy_update_sh_replaces_and_normalizes_lf(workspace):
    legacy_lf = "#!/usr/bin/env bash\n# legacy official script\n"
    new_text = "#!/usr/bin/env bash\n# new script\ncp src update.sh.new\n"
    (workspace / "update.sh").write_bytes(legacy_lf.replace("\n", "\r\n").encode("utf-8"))
    digest = hashlib.sha256(legacy_lf.encode("utf-8")).hexdigest()
    _write_bundle(workspace, hashes=[digest], sh_text=new_text)
    apply_pending_update_scripts(workspace)
    raw = (workspace / "update.sh").read_bytes()
    assert b"\r\n" not in raw
    assert raw.decode("utf-8") == new_text
    assert not (workspace / "update.sh.tmp").exists()


def test_repair_legacy_update_sh_keeps_custom_script(workspace):
    custom = "# user customized update.sh\n"
    (workspace / "update.sh").write_text(custom, encoding="utf-8")
    digest = hashlib.sha256(b"other official content\n").hexdigest()
    _write_bundle(workspace, hashes=[digest], sh_text="# new\n# update.sh.new\n")
    apply_pending_update_scripts(workspace)
    assert (workspace / "update.sh").read_text(encoding="utf-8") == custom


def test_dot_new_takes_precedence_over_legacy_repair(workspace):
    legacy = "# legacy official script\n"
    digest = hashlib.sha256(legacy.encode("utf-8")).hexdigest()
    (workspace / "update.sh").write_text(legacy, encoding="utf-8")
    (workspace / "update.sh.new").write_text("# fresh from dot new\n", encoding="utf-8")
    _write_bundle(workspace, hashes=[digest], sh_text="# new\n# update.sh.new\n")
    apply_pending_update_scripts(workspace)
    assert (workspace / "update.sh").read_text(encoding="utf-8") == "# fresh from dot new\n"


def test_bundle_json_self_consistency():
    # 不依赖 git 命令：数据文件里的替换文本本身不得属于 legacy 集合，且带 .new 自举逻辑
    path = Path(__file__).resolve().parent.parent / "update_bundle.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    legacy = set(data["update_sh_legacy_sha256"])
    assert legacy
    text = data["update_sh_text"]
    assert "update.sh.new" in text and "pet.update_sync" in text
    assert "\r\n" not in text
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert digest not in legacy


def test_update_sh_chmod_failure_keeps_new_and_original(workspace):
    (workspace / "update.sh").write_text("OLD", encoding="utf-8")
    (workspace / "update.sh.new").write_text("NEW", encoding="utf-8")
    with mock.patch("pet.self_update.os.chmod", side_effect=PermissionError):
        apply_pending_update_scripts(workspace)
    assert (workspace / "update.sh.new").exists()
    assert (workspace / "update.sh").read_text(encoding="utf-8") == "OLD"
