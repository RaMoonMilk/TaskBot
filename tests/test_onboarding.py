import asyncio
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from yarl import URL

from tg_inbox import onboarding
from tg_inbox.db import DB
from tg_inbox.web import guard


def client(db, codex="missing-codex", orca="missing-orca"):
    panel = SimpleNamespace(db=db, cfg=SimpleNamespace(codex_bin=codex), orca=SimpleNamespace(bin=orca))
    app = web.Application(middlewares=[guard])
    onboarding.install(app, panel)
    return TestClient(TestServer(app))


def test_progress_survives_reopen_and_supports_partial_updates(tmp_path):
    async def run():
        path = tmp_path / "test.db"
        db = DB(path)
        async with client(db) as c:
            response = await c.get("/api/onboarding")
            assert response.headers["Cache-Control"] == "no-store"
            result = await response.json()
            assert result["alias"] == "" and result["step"] == 0 and result["status"] == "new"
            assert result["has_tasks"] is False
            assert db.get_setting(onboarding.SETTING) is None
            response = await c.post("/api/onboarding", json={"alias": " Ра ", "status": "active", "step": 2})
            assert response.status == 200
            assert (await response.json())["alias"] == "Ра"
        db.conn.close()
        db = DB(path)
        async with client(db) as c:
            result = await (await c.get("/api/onboarding")).json()
            assert result["alias"] == "Ра" and result["status"] == "active" and result["step"] == 2
            response = await c.post("/api/onboarding", json={"status": "skipped"})
            assert (await response.json())["step"] == 2
            response = await c.post("/api/onboarding", json={"status": "done", "step": 3})
            assert (await response.json())["status"] == "done"
            response = await c.post("/api/onboarding", json={"status": "active", "step": 0})
            result = await response.json()
            assert result["alias"] == "Ра" and result["status"] == "active" and result["step"] == 0
        db.conn.close()

    asyncio.run(run())


def test_rejects_invalid_updates_without_partially_saving():
    async def run():
        db = DB(":memory:")
        async with client(db) as c:
            await (await c.post("/api/onboarding", json={"step": 1})).read()
            for invalid in [{"step": True}, {"step": -1}, {"step": 13}, {"status": []}, {"status": "unknown"},
                            {"alias": "я" * 61}, {"alias": "\n"}, {"alias": None}, {"other": 1}, ["active"]]:
                response = await c.post("/api/onboarding", json=invalid)
                assert response.status == 400
                assert (await response.json())["error"]
            response = await c.post("/api/onboarding", data="{", headers={"Content-Type": "application/json"})
            assert response.status == 400
            assert (await (await c.get("/api/onboarding")).json())["step"] == 1
        db.conn.close()

    asyncio.run(run())


def test_reports_local_tools_and_tasks(tmp_path, monkeypatch):
    codex = tmp_path / "codex"
    codex.touch()
    codex.chmod(0o700)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    app_binary = tmp_path / "Applications/iTerm.app/Contents/MacOS/iTerm2"
    app_binary.parent.mkdir(parents=True)
    app_binary.touch()

    async def run():
        db = DB(":memory:")
        db.create_task("Test task", "", "", "local")
        async with client(db, codex=str(codex)) as c:
            result = await (await c.get("/api/onboarding")).json()
            assert result["tools"] == {"codex": True, "orca": False, "iterm": True}
            assert result["has_tasks"] is True
        db.conn.close()

    asyncio.run(run())


def test_serves_only_tour_assets(tmp_path, monkeypatch):
    monkeypatch.setattr(onboarding, "STATIC", tmp_path)
    for filename in ("tour.js", "tour.css", "tik.png", "index.html"):
        (tmp_path / filename).write_text(filename)

    async def run():
        db = DB(":memory:")
        async with client(db) as c:
            for filename in ("tour.js", "tour.css", "tik.png"):
                response = await c.get("/onboarding/" + filename)
                assert response.status == 200
                assert response.headers["Cache-Control"] == "no-cache"
                assert await response.text() == filename
            for path in ("/onboarding/index.html", "/onboarding/%2E%2E%2Findex.html", "/onboarding/tour.js.bak"):
                response = await c.get(URL(path, encoded=True))
                assert response.status == 404
        db.conn.close()

    asyncio.run(run())


def test_project_scope_and_preferences(tmp_path):
    async def run():
        db = DB(":memory:")
        skill = tmp_path / ".agents/skills/example"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("private")
        (tmp_path / "AGENTS.md").write_text("private")
        from unittest.mock import AsyncMock
        panel = SimpleNamespace(db=db, cfg=SimpleNamespace(codex_bin="codex"), orca=SimpleNamespace(bin="orca"),
                                repos=AsyncMock(return_value={"demo": [{"path": str(tmp_path)}]}))
        app = web.Application(middlewares=[guard])
        onboarding.install(app, panel)
        async with TestClient(TestServer(app)) as c:
            assert await (await c.get("/api/onboarding/workspace?project=demo")).json() == {
                "skills": ["example"], "rules": True, "available": True}
            assert not (await (await c.get("/api/onboarding/workspace?project=/tmp")).json())["available"]
            assert (await c.post("/api/onboarding", json={"autonomy":"invalid"})).status == 400
            assert (await c.post("/api/onboarding", json={"autonomy":"plan"})).status == 200
            assert onboarding.preferences(db)["autonomy"] == "plan"
            assert not db.all_tasks()
            assert db.conn.execute("SELECT count(*) FROM ping_watches").fetchone()[0] == 0

    asyncio.run(run())


def test_local_folder_selection_and_launch(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    from tg_inbox import iterm
    from tg_inbox.web import Panel
    from test_hub import FakeOrca, make_panel, Request

    async def run():
        panel = make_panel(FakeOrca(), tmp_path, monkeypatch)
        panel.repos = Panel.repos.__get__(panel)
        panel.task_tree = Panel.task_tree.__get__(panel)
        panel.task_prompt = AsyncMock(return_value="demo")
        folder = tmp_path / "Мой проект"
        folder.mkdir()
        other = tmp_path / "other" / folder.name
        other.mkdir(parents=True)
        custom_folder = tmp_path / "directory"
        custom_folder.mkdir()
        shortcut = tmp_path / "shortcut"
        shortcut.symlink_to(custom_folder, target_is_directory=True)
        app = web.Application(middlewares=[guard])
        onboarding.install(app, panel)
        route = "/api/onboarding/folder"
        async with TestClient(TestServer(app)) as c:
            choose = AsyncMock(side_effect=["", str(folder)])
            monkeypatch.setattr(onboarding, "choose_folder", choose)
            for path in ("", str(folder)):
                assert await (await c.post(route, json={"choose": True})).json() == {"path": path}
            for invalid in ("", ".", "/", str(tmp_path / "missing"), __file__):
                assert (await c.post(route, json={"path": invalid})).status == 400
            assert not onboarding.folders(panel.db)
            for body, target, name in [
                ({"path": str(folder)}, folder, folder.name),
                ({"path": str(other), "name": "  "}, other, other.name + " (2)"),
                ({"path": str(folder)}, folder, folder.name),
                ({"path": str(custom_folder), "name": "  Проект с пробелами  "}, custom_folder, "Проект с пробелами"),
                ({"path": str(shortcut), "name": folder.name}, custom_folder, "Проект с пробелами"),
            ]:
                response = await c.post(route, json=body)
                assert response.status == 200
                result = await response.json()
                assert result == {"project": name, "path": str(target), "local": True}
            assert onboarding.folders(panel.db) == {
                folder.name: str(folder),
                other.name + " (2)": str(other),
                "Проект с пробелами": str(custom_folder),
            }
            assert (await panel.repos())["Проект с пробелами"][0]["path"] == str(custom_folder)
            ident = panel.db.create_task("test", "", "", "Проект с пробелами")
            monkeypatch.setattr(iterm, "local_path", lambda task: other)
            launch = AsyncMock(return_value="started")
            monkeypatch.setattr(iterm, "launch", launch)
            assert (await panel.agent_open(Request({"terminal": "orca"}, task_id=ident))).status == 400
            assert (await panel.agent_open(Request({"terminal": "iterm"}, task_id=ident))).status == 200
            assert launch.await_args.args[2] == custom_folder
        panel.db.conn.close()

    asyncio.run(run())


def test_explicit_folder_names_validate_and_do_not_overwrite_projects(tmp_path):
    async def run():
        db = DB(":memory:")
        existing = tmp_path / "existing"
        existing.mkdir()
        target = tmp_path / "target"
        target.mkdir()
        db.create_task("test", "", "", "Имя в задаче")

        async def repos():
            return onboarding.with_folders(db, {"Проект Orca": [{"path": str(existing)}]})

        app = web.Application(middlewares=[guard])
        onboarding.install(app, SimpleNamespace(db=db, repos=repos))
        route = "/api/onboarding/folder"
        name_at_limit = "я" * 180
        async with TestClient(TestServer(app)) as c:
            response = await c.post(route, json={"path": str(target), "name": name_at_limit})
            assert response.status == 200
            assert (await response.json())["project"] == name_at_limit
            new_folder = tmp_path / "new"
            new_folder.mkdir()
            for name in [None, 123, "..", ".", "__proto__", "constructor", "prototype", "foo/bar", "foo\\bar",
                         "Имя\nпроекта", "я" * 181, "Имя в задаче",
                         "Проект Orca", name_at_limit]:
                response = await c.post(route, json={"path": str(new_folder), "name": name})
                assert response.status == 400, name
                assert (await response.json())["error"]
            assert onboarding.folders(db) == {name_at_limit: str(target)}
            response = await c.post(route, json={"path": str(existing), "name": "Новое имя"})
            assert response.status == 200
            assert await response.json() == {"project": "Проект Orca", "path": str(existing), "local": False}
            assert "Новое имя" not in onboarding.folders(db)
        db.conn.close()

    asyncio.run(run())
