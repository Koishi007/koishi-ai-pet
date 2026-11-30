"""一起玩游戏登记与依赖校验。"""

from pet.playtogether import playtogether_catalog as pet_games
from pet.playtogether.playtogether_catalog import register_playtogether, registered_playtogethers
from pet.playtogether.launcher import check_dependencies


class TestDependencyCheck:
    def test_no_requirements_means_runnable(self):
        register_playtogether("plain", "Plain")
        assert check_dependencies(pet_games.find_playtogether("plain")) == []

    def test_missing_python_module_reported(self):
        register_playtogether("needs_py", "NeedsPy",
                      python_modules=("definitely_not_a_module_xyz",))
        missing = check_dependencies(pet_games.find_playtogether("needs_py"))
        assert [(item.kind, item.name) for item in missing] == [
            ("python", "definitely_not_a_module_xyz")]

    def test_missing_node_reported(self, monkeypatch):
        from pet.config import config

        monkeypatch.setattr(config, "PLAY_BRIDGE_NODE", "node-does-not-exist-xyz")
        register_playtogether("needs_node", "NeedsNode",
                      node_packages=("mineflayer",))
        missing = check_dependencies(pet_games.find_playtogether("needs_node"))
        assert [item.kind for item in missing] == ["node"]

    def test_absent_node_modules_are_all_missing(self, tmp_path, monkeypatch):
        from pet.config import config

        monkeypatch.setattr(config, "PLAY_BRIDGE_DIR", str(tmp_path))
        register_playtogether("needs_modules", "NeedsModules",
                      node_packages=("mineflayer", "vec3"))
        missing = check_dependencies(pet_games.find_playtogether("needs_modules"))
        assert sorted(item.name for item in missing) == ["mineflayer", "vec3"]

    def test_installed_node_modules_are_not_missing(self, tmp_path, monkeypatch):
        from pet.config import config

        package_dir = tmp_path / "node_modules" / "vec3"
        package_dir.mkdir(parents=True)
        (package_dir / "package.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(config, "PLAY_BRIDGE_DIR", str(tmp_path))
        register_playtogether("has_modules", "HasModules", node_packages=("vec3",))
        assert check_dependencies(pet_games.find_playtogether("has_modules")) == []

    def test_auto_install_only_when_packages_missing(self, tmp_path, monkeypatch):
        from pet.config import config
        from pet.playtogether.launcher import MissingDependency, can_auto_install

        monkeypatch.setattr(config, "PLAY_BRIDGE_DIR", str(tmp_path))
        register_playtogether("needs_pkg", "NeedsPkg", node_packages=("vec3",))
        missing = check_dependencies(pet_games.find_playtogether("needs_pkg"))
        assert can_auto_install(missing) is True

        for kind, name in (("node", "node"), ("npm", "npm"), ("python", "x")):
            assert can_auto_install([MissingDependency(kind, name, "说明")]) is False

    def test_minecraft_declares_its_dependencies(self):
        from pet.playtogether.minecraft import register

        register()
        entry = pet_games.find_playtogether("minecraft")
        assert "mineflayer" in entry.node_packages
        assert "websockets" in entry.python_modules


class TestGameRegistration:
    def test_register_and_scan(self):
        register_playtogether("probe", "Probe Game")
        entries = [e for e in registered_playtogethers() if e.playtogether_id == "probe"]
        assert len(entries) == 1
        assert entries[0].label == "Probe Game"

    def test_reregister_overwrites(self):
        register_playtogether("probe", "First")
        register_playtogether("probe", "Second")
        entries = [e for e in registered_playtogethers() if e.playtogether_id == "probe"]
        assert len(entries) == 1
        assert entries[0].label == "Second"

    def test_minecraft_registers_itself(self):
        from pet.playtogether.minecraft import register

        register()
        assert any(e.playtogether_id == "minecraft" for e in registered_playtogethers())
