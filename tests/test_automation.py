import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tg_inbox import automation, onboarding, orca
from tg_inbox.db import DB
from tg_inbox.web import Panel, guard


def test_auto_default_and_individual_choice(tmp_path):
    path = tmp_path / "tasks.db"
    db = DB(path)
    # Simulate a pre-Auto database and an already running writer.
    db.conn.execute("DROP TRIGGER task_auto_default")
    for col in ("auto_enabled", "auto_pending"):
        db.conn.execute(f"ALTER TABLE tasks DROP COLUMN {col}")
    legacy = db.create_task("existing", "", "", "demo")
    panel = object.__new__(Panel)
    panel.db = DB(path)
    panel.cfg = SimpleNamespace(codex_bin="codex", card_url="", data_dir=tmp_path)
    panel.orca = SimpleNamespace(bin="orca")
    panel.repos = AsyncMock(return_value={})
    panel.prs = SimpleNamespace(get=AsyncMock(return_value=[]))
    panel.links_for = lambda *args: []
    app = web.Application(middlewares=[guard])
    onboarding.install(app, panel)
    automation.install(app, panel)

    async def scenario():
        async with TestClient(TestServer(app)) as c:
            assert not panel.db.get_task(legacy)["auto_enabled"]
            first = db.create_task("first", "", "", "demo")
            assert db.get_task(first)["auto_enabled"]
            assert (await c.post("/api/onboarding", json={"auto_default": 1})).status == 400
            assert (await c.post("/api/onboarding", json={"auto_default": False, "autonomy":"plan"})).status == 200
            second = db.create_task("second", "", "", "demo")
            assert not db.get_task(second)["auto_enabled"]
            assert not db.get_or_create_report_task("demo", "ref", "target", "report")["auto_enabled"]
            before = await panel.task_prompt(db.get_task(first))
            assert all(skill in before for skill in automation.SKILLS)
            assert "Файлы не меняй" in before
            url = f"/api/tasks/{first}/auto"
            for invalid in ({"enabled": 1}, {"enabled":"false"}, {}, []):
                assert (await c.post(url, json=invalid)).status == 400
            assert (await c.post("/api/tasks/999/auto", json={"enabled": True})).status == 404
            assert (await c.post(url, json={"enabled": False})).status == 200
            task = db.get_task(first)
            assert await panel.task_prompt(task) == before.removesuffix(automation.PROMPT)
            assert "выключен" in automation.resume_prompt(task)
            assert (await c.post(url, json={"enabled": True})).status == 200
            automation.applied(db, task)
            new = db.get_task(first)
            assert automation.PROMPT in automation.resume_prompt(new)
            automation.applied(db, new)
            assert not automation.resume_prompt(db.get_task(first))
            return first, second

    first, second = asyncio.run(scenario())
    panel.db.conn.close()
    db.conn.close()
    reopened = DB(path)
    assert reopened.get_task(first)["auto_enabled"]
    assert not reopened.get_task(second)["auto_enabled"]
    reopened.conn.close()


def test_resume_no_replay():
    import shlex
    sid = "11111111-1111-4111-8111-111111111111"
    client = orca.Orca("orca")
    client.open_tab = AsyncMock()
    note = automation.resume_prompt({"auto_pending": 1, "auto_enabled": 1})
    asyncio.run(client.resume_session("work", "title", sid, "codex", prompt=note))
    args = shlex.split(client.open_tab.await_args.args[2])
    assert args[-2:] == [sid, note]
    assert "не запускай задачу повторно" in note.lower()
