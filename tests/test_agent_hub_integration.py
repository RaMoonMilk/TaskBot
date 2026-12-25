import asyncio
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import web as aiohttp
from aiohttp.test_utils import TestClient, TestServer

from tg_inbox import web
from tg_inbox.db import DB


def test_standalone_excludes_external_routes_and_state(tmp_path, monkeypatch):
    monkeypatch.setattr(web.hub_desk, "APPLICATIONS", ())
    db = DB(tmp_path / "taskbot.sqlite3")
    db.get_or_create_report_task("sample", "report-1", "editor", "Настройка")
    panel = object.__new__(web.Panel)
    panel.db = db
    panel.cfg = SimpleNamespace(card_url="", codex_bin="codex")
    panel.prs = SimpleNamespace(searches={}, get=AsyncMock(return_value=[]))
    panel.repos = AsyncMock(return_value={})
    panel.agent_state = AsyncMock(return_value={})
    panel.hub_states = AsyncMock(return_value={})
    panel.orca = SimpleNamespace(start_agent=AsyncMock(return_value={}))
    monkeypatch.setattr(web, "run", AsyncMock(return_value=(1, "")))
    monkeypatch.setenv("TASKBOT_REPORT_PROJECT", "sample")

    upstream = AsyncMock(return_value=aiohttp.json_response({}))
    fake_hub = aiohttp.Application()
    async def record(request):
        return await upstream(request)

    fake_hub.router.add_route("*", "/{path:.*}", record)
    app = panel.app()
    app.on_startup.clear()
    app.on_cleanup.clear()

    async def scenario():
        async with TestServer(fake_hub) as server, TestClient(TestServer(app)) as client:
            monkeypatch.setenv("AGENT_HUB_URL", str(server.make_url("/")).rstrip("/"))

            for path in ("/api/agent-hub", "/api/agent-hub/development"):
                assert (await client.get(path)).status == 404
            for path in ("/api/agent-hub", "/api/hub/return", "/api/reports/task", "/api/reports/bind"):
                assert (await client.post(path, json={})).status == 404

            state = await (await client.get("/api/state")).json()
            assert "hub_url" not in state and "report_project" not in state
            assert len(state["tasks"]) == 1
            assert "report_id" not in state["tasks"][0] and "target_id" not in state["tasks"][0]

            active = await (await client.get("/api/agents")).json()
            assert active == {"agents": {"1": {}}, "hubs": {}, "hub_desk": False, "hub_choices": {}}
            assert (await client.post("/api/hub", json={"project": "unknown"})).status == 400

            prompt = await panel.task_prompt(db.get_task(1))
            assert "hub_status" not in prompt
            await panel.open_session({"id": "repo"}, "Задача", None, prompt, project="sample", task_id=1)
            panel.orca.start_agent.assert_awaited_once_with(
                "repo", "Задача", prompt + "\n\n" + web.auto_models.guidance(panel, "sample"),
                model="gpt-6.3-astra", effort="medium",
            )
            upstream.assert_not_awaited()

    panel._hub_locks = {}
    with closing(db.conn):
        asyncio.run(scenario())
