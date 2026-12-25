from pathlib import Path
import plistlib
import subprocess
from types import SimpleNamespace

import pytest

from tg_inbox import setup_iterm


def test_tab_preferences_reuse_and_restore(tmp_path, monkeypatch):
    current = {"TabViewType": 0, "HideTab": True, "Other": "keep"}
    changes = []
    monkeypatch.setattr(setup_iterm, "read_preferences", current.copy)

    def write(key, value):
        changes.append((key, value))
        if value is None:
            del current[key]
        else:
            current[key] = value

    monkeypatch.setattr(setup_iterm, "write_preference", write)
    backup = tmp_path / "taskbot" / "iterm.json"
    setup_iterm.tab_preferences(backup, False)
    assert current == {**setup_iterm.PREFERENCES, "HideTab": True, "Other": "keep"}
    assert backup.stat().st_mode & 0o077 == 0
    assert len(changes) == 3
    before = backup.read_bytes()
    setup_iterm.tab_preferences(backup, False)
    assert backup.read_bytes() == before
    assert len(changes) == 3

    current["TabViewType"] = 3
    setup_iterm.tab_preferences(backup, True)
    assert current == {"TabViewType": 3, "HideTab": True, "Other": "keep"}
    assert not backup.exists()


def test_legacy_hide_tab_backup_can_still_be_restored(tmp_path, monkeypatch):
    current = {"HideTab": False, "TabViewType": 2}
    monkeypatch.setattr(setup_iterm, "read_preferences", current.copy)
    monkeypatch.setattr(setup_iterm, "write_preference", current.__setitem__)
    backup = tmp_path / "prefs.json"
    backup.write_text('{"HideTab": true, "TabViewType": 1}')
    setup_iterm.tab_preferences(backup, True)
    assert current == {"HideTab": True, "TabViewType": 1}
    assert not backup.exists()


@pytest.mark.parametrize(("prefs", "expected"), [
    ({"TabViewType": 2}, "Расположение вкладок iTerm2 — слева."),
    ({"TabViewType": 0}, "Вкладки iTerm2 можно переместить влево с --iterm --vertical-tabs."),
    ({"TabViewType": 2, "LoadPrefsFromCustomFolder": True},
     "Расположение вкладок iTerm2 — настройки из отдельной папки."),
])
def test_check_reports_tab_position(tmp_path, monkeypatch, capsys, prefs, expected):
    app = tmp_path / "iTerm.app"
    write_iterm_app(app, "3.7.10")
    monkeypatch.setattr(setup_iterm.sys, "platform", "darwin")
    monkeypatch.setattr(setup_iterm, "app_path", lambda dirs: app)
    monkeypatch.setattr(setup_iterm, "iterm_running", lambda: False)
    monkeypatch.setattr(setup_iterm, "read_preferences", lambda: prefs)
    monkeypatch.setattr(setup_iterm, "check_plugin", lambda applications: None)

    assert setup_iterm.main(["--check"]) == 0
    assert expected in capsys.readouterr().out


def test_installer_vertical_tabs_and_restore(tmp_path, monkeypatch):
    from tg_inbox import config, instance, iterm_environment as env

    current = {"TabViewType": 1, "HideTab": False, "Default Bookmark Guid": "mine"}
    before = current.copy()
    def write(key, value):
        if value is None:
            del current[key]
        else:
            current[key] = value

    monkeypatch.setattr(env, "INSTANCE", "a" * 32)
    monkeypatch.setattr(env.themes, "INSTANCE", "a" * 32)
    monkeypatch.setattr(env.themes, "SUFFIX", "-" + "a" * 32)
    monkeypatch.setattr(env.themes, "PROFILE", tmp_path / "profiles/original.json")
    monkeypatch.setattr(instance, "SUPPORT", tmp_path / "support")
    monkeypatch.setattr(config, "load", lambda _: SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(setup_iterm.sys, "platform", "darwin")
    monkeypatch.setattr(setup_iterm, "ensure_app", lambda dirs: None)
    monkeypatch.setattr(setup_iterm, "ensure_plugin", lambda applications: None)
    monkeypatch.setattr(setup_iterm, "check_plugin", lambda applications: None)
    monkeypatch.setattr(setup_iterm, "read_preferences", current.copy)
    monkeypatch.setattr(setup_iterm, "write_preference", write)

    assert setup_iterm.main(["--vertical-tabs"]) == 0
    assert current == {**before, **{
        key: value for key, value in setup_iterm.PREFERENCES.items() if key != "HideTab"
    }}
    assert (instance.SUPPORT / "iterm-appearance.json").exists()
    assert setup_iterm.main(["--restore"]) == 0
    assert current == before
    assert not (instance.SUPPORT / "iterm-appearance.json").exists()


def write_iterm_app(app, version):
    executable = app / "Contents/MacOS/iTerm2"
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.touch()
    if version is not None:
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "com.googlecode.iterm2",
            "CFBundleShortVersionString": version,
        }))


@pytest.mark.parametrize("version", ["3.7.10", None])
def test_existing_app_requires_known_compatible_version(tmp_path, monkeypatch, version):
    app = tmp_path / "iTerm.app"
    write_iterm_app(app, version)

    def unexpected_command(*args, **kwargs):
        pytest.fail(f"Unexpected command: {args}")

    monkeypatch.setattr(setup_iterm, "brew_path", unexpected_command)
    monkeypatch.setattr(setup_iterm, "run", unexpected_command)
    if version is None:
        with pytest.raises(setup_iterm.SetupError):
            setup_iterm.ensure_app((tmp_path,))
    else:
        assert setup_iterm.ensure_app((tmp_path,)) == app


@pytest.mark.parametrize("allow_update, running", [(False, False), (True, True)])
def test_old_app_cannot_upgrade_without_permission_or_while_running(
    tmp_path, monkeypatch, allow_update, running,
):
    app = tmp_path / "iTerm.app"
    write_iterm_app(app, "3.5.9")
    monkeypatch.setattr(setup_iterm, "brew_path", lambda: "/fake/brew")
    monkeypatch.setattr(setup_iterm, "iterm_running", lambda: running)

    def run(*args, **kwargs):
        assert args == ("/fake/brew", "list", "--cask", "--versions", "iterm2")
        return subprocess.CompletedProcess(args, 0, stdout=b"iterm2 3.5.9")

    monkeypatch.setattr(setup_iterm, "run", run)
    with pytest.raises(setup_iterm.SetupError):
        if allow_update:
            setup_iterm.ensure_app((tmp_path,), allow_update=True)
        else:
            setup_iterm.ensure_app((tmp_path,))


@pytest.mark.parametrize("upgraded_version", ["3.7.10", "3.5.9"])
def test_upgrade_closed_app_checks_bundle_version(tmp_path, monkeypatch, upgraded_version):
    app = tmp_path / "iTerm.app"
    write_iterm_app(app, "3.5.9")
    monkeypatch.setattr(setup_iterm, "brew_path", lambda: "/fake/brew")
    monkeypatch.setattr(setup_iterm, "iterm_running", lambda: False)
    calls = []
    list_cask = ("/fake/brew", "list", "--cask", "--versions", "iterm2")
    upgrade_cask = ("/fake/brew", "upgrade", "--cask", "--greedy", "iterm2")

    def run(*args, **kwargs):
        calls.append(args)
        if args == list_cask:
            return subprocess.CompletedProcess(args, 0, stdout=b"iterm2 3.5.9")
        assert args == upgrade_cask
        write_iterm_app(app, upgraded_version)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(setup_iterm, "run", run)
    if upgraded_version == "3.5.9":
        with pytest.raises(setup_iterm.SetupError):
            setup_iterm.ensure_app((tmp_path,), allow_update=True)
    else:
        assert setup_iterm.ensure_app((tmp_path,), allow_update=True) == app
    assert calls == [list_cask, upgrade_cask]


@pytest.mark.parametrize("version", ["3.7.10", None])
def test_fresh_app_install_checks_bundle_version(tmp_path, monkeypatch, version):
    monkeypatch.setattr(setup_iterm, "brew_path", lambda: "/fake/brew")
    monkeypatch.setattr(setup_iterm, "iterm_running", lambda: False)
    app = tmp_path / "iTerm.app"

    def run(*args, **kwargs):
        if args == ("/fake/brew", "list", "--cask", "--versions", "iterm2"):
            return subprocess.CompletedProcess(args, 1, stdout=b"")
        assert args == ("/fake/brew", "install", "--cask", "iterm2")
        write_iterm_app(app, version)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(setup_iterm, "run", run)
    if version is None:
        with pytest.raises(setup_iterm.SetupError):
            setup_iterm.ensure_app((tmp_path,))
        assert app.is_dir()
    else:
        assert setup_iterm.ensure_app((tmp_path,)) == app


@pytest.mark.parametrize("signature_valid", [True, False])
def test_check_installed_browser_plugin_requires_valid_signature(tmp_path, monkeypatch, signature_valid):
    plugin = tmp_path / setup_iterm.PLUGIN_NAME
    info = plugin / "Contents/Info.plist"
    info.parent.mkdir(parents=True)
    info.write_bytes(plistlib.dumps({
        "CFBundleIdentifier": "com.googlecode.iterm2.iTermBrowserPlugin",
        "CFBundleShortVersionString": "1.0",
    }))
    calls = []

    def run(*args, **kwargs):
        calls.append(args)
        if not signature_valid:
            raise subprocess.CalledProcessError(1, args)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(setup_iterm, "run", run)
    if signature_valid:
        setup_iterm.check_plugin(tmp_path)
    else:
        with pytest.raises(setup_iterm.SetupError, match="подпись Browser Plugin"):
            setup_iterm.check_plugin(tmp_path)
    assert calls == [(
        "/usr/bin/codesign", "--verify", "--deep", "--strict",
        "-R=" + setup_iterm.PLUGIN_REQUIREMENT, str(plugin),
    )]


@pytest.mark.parametrize("reject", [None, "hash", "codesign", "spctl"])
def test_plugin_is_installed_only_after_verification(tmp_path, monkeypatch, reject):
    import hashlib

    archive_bytes = b"test"
    expected = hashlib.sha256(archive_bytes).hexdigest()
    monkeypatch.setattr(setup_iterm, "PLUGIN_SHA256", "wrong" if reject == "hash" else expected)
    calls = []
    target = tmp_path / setup_iterm.PLUGIN_NAME

    def run(*args, **kwargs):
        name = Path(args[0]).name
        calls.append(name)
        assert not target.exists()
        if name == "curl":
            Path(args[args.index("--output") + 1]).write_bytes(archive_bytes)
        elif name == "ditto":
            (Path(args[-1]) / setup_iterm.PLUGIN_NAME).mkdir()
        elif name == "codesign":
            assert setup_iterm.PLUGIN_REQUIREMENT in args[-2]
        if name == reject:
            raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(setup_iterm, "run", run)
    if reject:
        with pytest.raises(setup_iterm.SetupError):
            setup_iterm.ensure_plugin(tmp_path)
        assert not target.exists()
    else:
        setup_iterm.ensure_plugin(tmp_path)
        setup_iterm.ensure_plugin(tmp_path)
        assert target.is_dir()
        assert calls == ["curl", "ditto", "codesign", "spctl"]


def test_custom_preferences_remain_under_user_control(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_iterm, "read_preferences", lambda: {"LoadPrefsFromCustomFolder": True})
    backup = tmp_path / "prefs.json"
    with pytest.raises(setup_iterm.SetupError, match="отдельной папки"):
        setup_iterm.tab_preferences(backup, False)
    assert not backup.exists()


def test_browser_profiles_are_reusable_and_follow_port(tmp_path, monkeypatch):
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader

    script = Path(__file__).resolve().parents[1] / "bin/taskbot-terminal"
    loader = SourceFileLoader("taskbot_terminal", str(script))
    launcher = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(launcher)
    dynamic = tmp_path / "Library/Application Support/iTerm2/DynamicProfiles"
    dynamic.mkdir(parents=True)
    legacy = dynamic / "taskbot.json"
    legacy.write_text('{"Profiles":[{"Name":"TaskBot Panel"}]}')
    foreign = {"Name": "Taskbot", "Custom Command": "Browser", "Initial URL": "http://localhost:8765/"}
    original_is_dir = Path.is_dir
    expected_plugin = Path("/Applications/iTermBrowserPlugin.app")
    monkeypatch.setattr(Path, "is_dir", lambda path: path == expected_plugin or original_is_dir(path))
    monkeypatch.setattr(launcher, "HOME", tmp_path)
    monkeypatch.setattr(launcher.time, "sleep", lambda duration: None)
    monkeypatch.setattr(launcher.subprocess, "check_output",
                        lambda args: plistlib.dumps({"New Bookmarks": [foreign]}))
    monkeypatch.setattr(launcher, "URL", "http://127.0.0.1:8765/", raising=False)
    assert launcher.profile() == "Taskbot"

    launcher.URL = "http://127.0.0.1:18765/"
    assert launcher.profile() == "TaskBot Panel 18765"
    now = dynamic / "taskbot-panel-18765.json"
    assert "?terminal=iterm" in now.read_text()
    content = now.read_bytes()
    import json
    dynamic_item = json.loads(content)["Profiles"][0]
    dynamic_item.update({"Is Dynamic Profile": True, "Dynamic Profile Filename": str(now)})
    monkeypatch.setattr(launcher.subprocess, "check_output",
                        lambda args: plistlib.dumps({"New Bookmarks": [dynamic_item]}))
    assert launcher.profile() == "TaskBot Panel 18765"
    assert now.read_bytes() == content
    assert legacy.read_text() == '{"Profiles":[{"Name":"TaskBot Panel"}]}'
    from tg_inbox import iterm_environment as env
    monkeypatch.setattr(env.themes, "PROFILE", dynamic / "legacy.json")
    monkeypatch.setenv("WEB_PORT", "18765")
    support = tmp_path / "Library/Application Support/TaskBot"
    env.remove_panel(support, "other")
    assert not now.exists()
    assert launcher.profile() == "TaskBot Panel 18765"
    now.write_text("{}")
    env.remove_panel(support, "other")
    with pytest.raises(SystemExit, match="уже занят"):
        launcher.profile()
    assert now.read_text() == "{}"
