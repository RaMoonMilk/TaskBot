import asyncio
import json
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web

from tg_inbox import iterm, iterm_graphite as themes, sessions
from tg_inbox.db import DB
from test_hub import FakeOrca, make_panel, Request, SID


def test_iterm_new_switch_and_resume(monkeypatch, tmp_path):
    fake = FakeOrca()
    panel = make_panel(fake, tmp_path, monkeypatch)
    db = panel.db
    n = db.create_task("Тест", "", "", "proj")
    panel.task_prompt = AsyncMock(return_value="строка\n$(false) ' #")
    monkeypatch.setattr(iterm, "local_path", lambda task: tmp_path)
    calls = []

    async def control(op, value, profile=""):
        assert profile == ""
        calls.append(op)
        if op == "open":
            script = Path(value.split()[-1])
            assert script.stat().st_mode & 0o077 == 0
            content = script.read_text()
            script.unlink()
            assert "gpt-6.3-astra" in content
            assert ("resume" in content) == (len(calls) > 1)
            if "resume" in content:
                assert SID in content
            return "tab"
        return "tab" if len(calls) == 2 else ""

    monkeypatch.setattr(iterm, "control", control)
    def click():
        req = Request({"terminal": "iterm"}, task_id=n)
        return json.loads(asyncio.run(panel.agent_open(req)).text)["action"]

    assert click() == "started"
    entry = iterm.binding(db, db.get_task(n))
    sessions.CODEX_HOME.mkdir()
    with sqlite3.connect(sessions.CODEX_HOME / "state_5.sqlite") as idx:
        idx.execute("CREATE TABLE threads(id, cwd, first_user_message, archived, rollout_path)")
        idx.execute("INSERT INTO threads VALUES (?, ?, ?, 0, 'a')", (SID, str(tmp_path), entry["marker"]))
        idx.execute("INSERT INTO threads VALUES ('other', ?, 'other', 0, 'b')", (str(tmp_path),))
    assert click() == "switched"
    assert db.get_task(n)["session_id"] == SID
    assert click() == "resumed"
    assert calls == ["open", "focus", "focus", "open"]
    assert not fake.calls
    assert iterm.state(db, db.get_task(n), {"tab"})["alive"]
    db.edit_task(n, "тест", "", "", "other")
    assert not iterm.binding(db, db.get_task(n))


def test_iterm_declines_busy_thread(monkeypatch, tmp_path):
    panel = make_panel(FakeOrca(), tmp_path, monkeypatch)
    n = panel.db.create_task("Тест", "", "", "proj")
    panel.db.set_session(n, SID)
    monkeypatch.setattr(iterm, "local_path", lambda task: tmp_path)
    monkeypatch.setattr(sessions, "active_turn", lambda sid: True)
    response = asyncio.run(panel.agent_open(Request({"terminal":"iterm"}, task_id=n)))
    assert response.status == 409


@pytest.fixture
def theme_db(tmp_path, monkeypatch):
    path = tmp_path / "iTerm2/DynamicProfiles/taskbot-graphite.json"
    monkeypatch.setattr(themes, "PROFILE", path)
    return DB(":memory:")


def test_legacy_graphite_profile_keeps_its_setting_and_file(theme_db, tmp_path, monkeypatch):
    panel = make_panel(FakeOrca(), tmp_path, monkeypatch)
    panel.db = theme_db
    path = themes.PROFILE
    path.parent.mkdir(parents=True)
    original = json.dumps(themes.document(15))
    path.write_text(original)
    theme_db.set_setting(themes.SETTING, "15")

    assert themes.active_theme(theme_db) == {"theme": "graphite", "size": 15}
    assert themes.active_size(theme_db) == 15
    n = theme_db.create_task("Test", "", "", "proj")
    panel.task_prompt = AsyncMock(return_value="test")
    monkeypatch.setattr(iterm, "local_path", lambda task: tmp_path)
    control = AsyncMock(return_value="demo-tab")
    monkeypatch.setattr(iterm, "control", control)
    asyncio.run(panel.agent_open(Request({"terminal": "iterm"}, task_id=n)))
    op, command, profile = control.await_args.args
    assert op == "open"
    assert profile == "TaskBot Graphite"
    Path(command.split()[-1]).unlink()

    themes.configure(theme_db, 13)
    assert themes.active_size(theme_db) == 13
    assert asyncio.run(themes.launch_profile(theme_db)) == "TaskBot Graphite 13"
    themes.configure(theme_db, None)
    assert themes.active_size(theme_db) is None
    assert asyncio.run(themes.launch_profile(theme_db)) == ""
    assert path.read_text() == original


@pytest.mark.parametrize(("theme", "background"), [
    ("graphite", "151618"), ("onedark", "282c34"), ("navy", "0e1726"),
    ("nord", "2e3440"), ("light", "f4f4f5"),
])
def test_themes_keep_separate_profiles_per_size(theme_db, theme, background):
    assert themes.active_theme(theme_db) == {"theme": "default", "size": None}
    themes.configure_theme(theme_db, theme, 12)
    path = themes.theme_path(theme, 12)
    original = path.read_text()
    first = json.loads(original)["Profiles"][0]
    assert first["Normal Font"] == "Menlo-Regular 12"
    assert first["Background Color"] == themes.color(background)
    assert "Ansi 15 Color" in first
    assert not first["Use Separate Colors for Light and Dark Mode"]

    themes.configure_theme(theme_db, theme, 15)
    second = json.loads(themes.theme_path(theme, 15).read_text())["Profiles"][0]
    assert second["Normal Font"] == "Menlo-Regular 15"
    assert first["Guid"] != second["Guid"]
    assert first["Name"] != second["Name"]
    assert asyncio.run(themes.launch_profile(theme_db)) == second["Name"]
    assert path.read_text() == original
    assert not themes.PROFILE.exists()


def test_auto_checks_macos_on_each_launch(theme_db, monkeypatch):
    themes.configure_theme(theme_db, "auto", 14)
    assert themes.active_theme(theme_db) == {"theme": "auto", "size": 14}
    appearances = iter([
        subprocess.CompletedProcess([], 0, "Dark\n"),
        subprocess.CompletedProcess([], 1, ""),
    ])

    def defaults(args, **kwargs):
        assert args == ["/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle"]
        return next(appearances)

    monkeypatch.setattr(themes.subprocess, "run", defaults)
    assert asyncio.run(themes.launch_profile(theme_db)) == "TaskBot One Dark 14"
    assert asyncio.run(themes.launch_profile(theme_db)) == "TaskBot Light 14"


def test_theme_leaves_foreign_profiles_and_settings_intact(theme_db, tmp_path):
    themes.configure_theme(theme_db, "nord", 13)
    nord = themes.theme_path("nord", 13)
    nord.unlink()
    assert asyncio.run(themes.launch_profile(theme_db)) == ""

    light = themes.theme_path("light", 12)
    light.write_text('{"Profiles": []}')
    with pytest.raises(ValueError, match=light.name):
        themes.configure_theme(theme_db, "auto", 12)
    assert light.read_text() == '{"Profiles": []}'
    assert not themes.theme_path("onedark", 12).exists()

    navy = themes.theme_path("navy", 12)
    missing = tmp_path / "missing.json"
    navy.symlink_to(missing)
    with pytest.raises(ValueError, match=navy.name):
        themes.configure_theme(theme_db, "navy", 12)
    assert navy.is_symlink()
    assert not missing.exists()
    assert themes.active_theme(theme_db) == {"theme": "nord", "size": 13}


def test_cleanup_only_removes_unchanged_profiles_created_by_taskbot(theme_db, tmp_path):
    foreign = themes.theme_path("graphite", 12)
    foreign.parent.mkdir(parents=True)
    foreign.write_text(json.dumps(themes.themed_document("graphite", 12)))
    themes.configure_theme(theme_db, "graphite", 12)

    themes.configure_theme(theme_db, "auto", 13)
    unchanged = themes.theme_path("onedark", 13)
    edited = themes.theme_path("light", 13)
    edited.write_text(edited.read_text() + "\n")

    themes.configure_theme(theme_db, "navy", 14)
    replaced = themes.theme_path("navy", 14)
    replacement = tmp_path / "replacement.json"
    replacement.write_bytes(replaced.read_bytes())
    replacement.replace(replaced)

    themes.configure_theme(theme_db, "nord", 15)
    linked = themes.theme_path("nord", 15)
    linked.unlink()
    linked.symlink_to(foreign)

    assert themes.cleanup_profiles(theme_db) == 1
    assert not unchanged.exists()
    assert foreign.is_file()
    assert edited.is_file()
    assert replaced.is_file()
    assert linked.is_symlink()
    assert themes.cleanup_profiles(theme_db) == 0


def test_cleanup_retains_the_default_profile_until_it_is_switched(theme_db):
    themes.configure_theme(theme_db, "graphite", 14)
    path = themes.theme_path("graphite", 14)
    guid = themes.themed_document("graphite", 14)["Profiles"][0]["Guid"]
    assert themes.cleanup_profiles(theme_db, keep_guid=guid.lower()) == 0
    assert path.is_file()
    assert themes.cleanup_profiles(theme_db) == 1
    assert not path.exists()


def test_theme_and_legacy_routes_share_setting(theme_db):
    app = web.Application()
    themes.install(app, theme_db)
    routes = {(route.resource.canonical, route.method): route.handler for route in app.router.routes()}

    def request(endpoint, method, data=None):
        handler = routes[f"/api/iterm/{endpoint}", method]
        req = SimpleNamespace(method=method, json=AsyncMock(return_value=data))
        response = asyncio.run(handler(req))
        return response.status, json.loads(response.text)

    assert request("theme", "GET") == (200, {"theme": "default", "size": None})
    assert request("graphite", "POST", {"size": 15}) == (200, {"size": 15})
    assert request("theme", "GET") == (200, {"theme": "graphite", "size": 15})
    assert request("theme", "POST", {"theme": "auto", "size": 12}) == (200, {"theme": "auto", "size": 12})
    assert request("graphite", "GET") == (200, {"size": None})
    for invalid in [
        {"theme": "unknown", "size": 13}, {"theme": [], "size": 13}, {"theme": "default", "size": 13},
        {"theme": "navy", "size": None}, {"theme": "navy", "size": True}, {"theme": "navy", "size": 13.0},
        {"theme": "navy", "size": 16}, {"theme": "nord"}, ["navy", 13],
    ]:
        assert request("theme", "POST", invalid)[0] == 400
    assert request("theme", "GET") == (200, {"theme": "auto", "size": 12})
    assert request("theme", "POST", {"theme": "default", "size": None}) == (200, {"theme": "default", "size": None})
    assert not asyncio.run(themes.launch_profile(theme_db))


def test_prompt_receipt_only_matches_target_user_text(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "CODEX_HOME", tmp_path)
    assert sessions.prompt_position(SID, "test") is None
    with sqlite3.connect(tmp_path / "thread_history_1.sqlite") as db:
        db.execute("CREATE TABLE thread_items(thread_id, rollout_ordinal, item_type, item_json)")
        for ordinal, (sid, kind, text) in enumerate([
            (SID, "userMessage", "test"), (SID, "agentMessage", "test"),
            ("another", "userMessage", "test"), (SID, "userMessage", "test2"),
        ]):
            db.execute("INSERT INTO thread_items VALUES(?,?,?,?)",
                       (sid, ordinal, kind, json.dumps({"content": [{"text": text}]})))
    assert sessions.prompt_position(SID, "test") == 0
    assert sessions.prompt_position(SID, "absent") == -1


@pytest.mark.parametrize("position", [None, 7])
def test_unconfirmed_prompt_never_repeats_enter(monkeypatch, position):
    control = AsyncMock(return_value="target")
    monkeypatch.setattr(iterm, "control", control)
    monkeypatch.setattr(sessions, "prompt_position", lambda *_: position)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    with pytest.raises(TimeoutError):
        asyncio.run(iterm.send_prompt({"sid": SID, "tab": "target"}, "test"))
    control.assert_awaited_once_with("prompt", "target", "test", SID)
