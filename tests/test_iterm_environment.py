import asyncio
from contextlib import closing
import json

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tg_inbox import iterm_environment as env
from tg_inbox.db import DB


def test_environment_switch_and_rollback(tmp_path, monkeypatch):
    backup = tmp_path / "support/iterm-appearance.json"
    monkeypatch.setattr(env, "BACKUP", backup)
    monkeypatch.setattr(env.themes, "PROFILE", tmp_path / "profiles/legacy.json")
    prefs = {"Default Bookmark Guid": "mine", "TabViewType": 1, "HideTab": True}
    original = dict(prefs)
    monkeypatch.setattr(env.tabs, "read_preferences", prefs.copy)

    def write(key, value):
        if value is None:
            prefs.pop(key, None)
        else:
            prefs[key] = value
    monkeypatch.setattr(env.tabs, "write_preference", write)

    async def scenario(db):
        app = web.Application()
        env.install(app, db)
        path = "/api/iterm/environment"
        async with TestClient(TestServer(app)) as client:
            headers = {"Origin": str(client.make_url("/")).rstrip("/")}
            async def switch(enabled):
                response = await client.post(path, json={"enabled": enabled}, headers=headers)
                assert response.status == 200
                return await response.json()

            assert not (await (await client.get(path)).json())["enabled"]
            assert (await client.post(path, json={"enabled": True})).status == 403
            assert not backup.exists()
            started = await switch(True)
            assert started["enabled"] and started["theme"] == {"theme": "graphite", "size": 15}
            assert await env.themes.launch_profile(db) == "TaskBot Graphite 15"
            assert prefs["HideTab"] and prefs["Default Bookmark Guid"] == "mine"
            assert prefs["PreserveWindowSizeWhenTabBarVisibilityChanges"]
            assert not prefs["PreserveWindowSizeToKeepOnScreenWhenTabBarVisibilityChanges"]
            snapshot = backup.read_bytes()
            env.themes.configure_theme(db, "navy", 14)
            env.change(db, True, backup, installer=True)
            assert backup.read_bytes() == snapshot
            assert await env.themes.launch_profile(db) == "TaskBot Navy 14"
            assert not (await switch(False))["enabled"]
            assert not await env.themes.launch_profile(db)
            assert prefs == original and not backup.exists()
            assert not list((tmp_path / "profiles").glob("*.json"))
            assert (await switch(True))["theme"] == {"theme": "navy", "size": 14}
            prefs["TabViewType"] = 3
            await switch(False)
            assert prefs == {**original, "TabViewType": 3}
    db = DB(tmp_path / "test.db")
    with closing(db.conn):
        asyncio.run(scenario(db))
