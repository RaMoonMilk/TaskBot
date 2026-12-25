import asyncio
from contextlib import closing

import pytest

from tg_inbox import instance, iterm_environment as env, web
from tg_inbox.db import DB


def test_invalid_marker_never_falls_back_to_shared_services(tmp_path):
    marker = tmp_path / ".taskbot-instance"
    assert instance.read_instance(marker) == ""
    marker.write_text("unexpected")
    with pytest.raises(ValueError):
        instance.read_instance(marker)
    marker.unlink()
    marker.symlink_to(tmp_path / "other")
    with pytest.raises(ValueError):
        instance.read_instance(marker)


def test_two_profiles_and_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr(env.themes, "PROFILE", tmp_path / "profiles/original.json")
    monkeypatch.setattr(env.tabs, "read_preferences", lambda: {"Default Bookmark Guid": "mine"})
    monkeypatch.setattr(env.tabs, "tab_preferences", lambda *_: pytest.fail("global settings"))
    for key in ("a", "b", "a"):
        tag = key * 32
        for module in (env, env.themes):
            monkeypatch.setattr(module, "INSTANCE", tag)
            monkeypatch.setattr(module, "SUFFIX", "-" + tag)
        db = DB(tmp_path / (key + ".db"))
        with closing(db.conn):
            backup = tmp_path / key / "backup"
            if key == "a" and db.get_setting(env.ENABLED):
                assert not env.change(db, False, backup)["enabled"]
            else:
                state = env.change(db, True, backup, installer=True)
                assert state["isolated"] and tag[:8] in state["profile"]
                assert asyncio.run(env.themes.launch_profile(db)) == state["profile"]
            assert not backup.exists()
    files = list((tmp_path / "profiles").iterdir())
    assert len(files) == 1 and "b" * 32 in files[0].name


def test_fresh_panel_does_not_import_projects(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "INSTANCE", "a" * 32)
    panel = object.__new__(web.Panel)
    panel.db = DB(tmp_path / "isolated.db")
    with closing(panel.db.conn):
        assert asyncio.run(panel.repos()) == {}


@pytest.mark.parametrize("upgrade_to_vertical", [False, True])
def test_new_copy_window_size_opt_in_and_rollback(tmp_path, monkeypatch, upgrade_to_vertical):
    current = {"TabViewType": 0, "HideTab": True, "Default Bookmark Guid": "original"}
    before = current.copy()
    monkeypatch.setattr(env, "INSTANCE", "a" * 32)
    monkeypatch.setattr(env.tabs, "read_preferences", current.copy)
    monkeypatch.setattr(env.themes, "PROFILE", tmp_path / "profiles/original.json")
    monkeypatch.setattr(env.themes, "INSTANCE", "a" * 32)
    monkeypatch.setattr(env.themes, "SUFFIX", "-" + "a" * 32)

    def write(key, value):
        if value is None:
            current.pop(key)
        else:
            current[key] = value

    monkeypatch.setattr(env.tabs, "write_preference", write)
    db = DB(tmp_path / "new.db")
    path = tmp_path / "support/backup.json"
    with closing(db.conn):
        env.change(db, True, path, installer=True, keep_size=True)
        assert current == {**before, "PreserveWindowSizeWhenTabBarVisibilityChanges": True,
                           "PreserveWindowSizeToKeepOnScreenWhenTabBarVisibilityChanges": False}
        backup = path.read_bytes()
        env.change(db, True, path, installer=True, keep_size=True)
        assert path.read_bytes() == backup
        if upgrade_to_vertical:
            state = env.change(db, True, path, installer=True, vertical_tabs=True)
            assert "Вкладки слева" in state["message"]
            assert current == {**before, **{
                key: value for key, value in env.tabs.PREFERENCES.items() if key != "HideTab"
            }}
            assert env.tabs.read_backup(path) == {
                "TabViewType": 0,
                **{key: None for key in env.tabs.SIZE_KEYS},
            }
            backup = path.read_bytes()
            env.change(db, True, path, installer=True, vertical_tabs=True)
            assert path.read_bytes() == backup
        env.change(db, False, path)
        assert current == before and not path.exists()


def test_codex_exclusions_are_local(tmp_path, monkeypatch):
    monkeypatch.setattr(instance, "SUPPORT", tmp_path)
    monkeypatch.setattr(instance.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(instance, "INSTANCE", "a" * 32)
    assert not instance.codex_options()
    local = tmp_path / ".config/taskbot/disabled-mcp.txt"
    local.parent.mkdir(parents=True)
    local.write_text("sample_service")
    assert len(instance.codex_options()) == 2
    path = tmp_path / "disabled-mcp.txt"
    path.write_text("sample_service")
    assert instance.codex_options() == ["-c", 'mcp_servers.sample_service={enabled=false,command="/usr/bin/false"}']
    path.write_text("invalid.argument")
    with pytest.raises(ValueError):
        instance.codex_options()
    monkeypatch.setattr(instance, "INSTANCE", "")
    assert not instance.codex_options()
