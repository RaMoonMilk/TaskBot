import asyncio
import hmac
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tg_inbox import hub_desk as desk, web as panel


def test_connection_requires_app_opt_in_and_live_proof(tmp_path, monkeypatch):
    monkeypatch.setattr(desk, "ROOT", tmp_path)
    monkeypatch.setattr(desk, "APPLICATIONS", (tmp_path,))
    bundle = tmp_path / "Hub Desk.app"
    binary = bundle / "Contents/MacOS/HubDesk"
    marker = tmp_path / "taskbot.enabled"
    (tmp_path / "token").write_text("secret\n")
    marker.write_text("1")
    calls = []
    key = b"wrong"
    default = ("local", "medium")

    async def proof(request):
        calls.append(request.path)
        nonce = request.query["nonce"]
        digest = hmac.digest(key, f"taskbot:{nonce}:1".encode(), "sha256").hex()
        return web.json_response(dict(hubDesk=True, enabled=True, proof=digest))

    async def profile(request):
        return web.json_response(dict(projects=[dict(name="demo", enabled=True,
            effectiveTuning=dict(coordinator="astra", effort="low"))],
            pending={"2": dict(project="demo", enabled=False)}))

    async def scenario():
        nonlocal key
        app = web.Application()
        app.router.add_get("/api/taskbot-capability", proof)
        app.router.add_get("/api/hub", profile)
        async with TestServer(app) as server:
            monkeypatch.setattr(desk, "URL", str(server.make_url("/")).rstrip("/"))
            assert not await desk.connected()
            binary.parent.mkdir(parents=True)
            binary.touch(mode=0o700)
            marker.unlink()
            assert await desk.settings("demo", None, 1, default) == default
            assert not calls
            marker.write_text("1")
            assert not await desk.connected()
            key = b"secret"
            assert await desk.connected() == bundle
            assert await desk.settings("demo", None, 1, default) == ("gpt-6.3-astra", "low")
            assert "hub_status" in await desk.guidance("demo", 1)
            assert not await desk.guidance("demo", 2)
            assert await desk.settings("demo", None, 2, default) == default
            binary.unlink()
            assert not await desk.guidance("demo", 1)
            binary.touch(mode=0o700)
        assert not await desk.connected()
    asyncio.run(scenario())


def test_settings_proxy_removed_and_native_open_checked(monkeypatch):
    instance = object.__new__(panel.Panel)
    instance.db = None
    launch = AsyncMock(return_value=(0, ""))
    monkeypatch.setattr(panel, "run", launch)
    connection = AsyncMock(return_value=None)
    monkeypatch.setattr(desk, "connected", connection)

    async def scenario():
        app = instance.app()
        app.on_startup.clear()
        app.on_cleanup.clear()
        async with TestClient(TestServer(app)) as client:
            path = "/api/hub-desk/open"
            headers = {"Origin": str(client.make_url("/")).rstrip("/")}
            for route in ("/api/agent-hub", "/api/agent-hub/development"):
                assert (await client.get(route)).status == 404
                assert (await client.post(route, json={})).status == 404
            assert (await client.post(path, json={}, headers=headers)).status == 404
            connection.return_value = "/Applications/Hub Desk.app"
            assert (await client.post(path, json={}, headers={"Origin": "https://example.org"})).status == 403
            launch.assert_not_awaited()
            assert (await client.post(path, json={}, headers=headers)).status == 200
            launch.assert_awaited_once_with("/usr/bin/open", connection.return_value, timeout=5)
    asyncio.run(scenario())


def test_live_task_switch_checks_session_and_liveness(tmp_path, monkeypatch):
    from tg_inbox.db import DB
    instance = object.__new__(panel.Panel)
    instance.db = DB(tmp_path / "test.db")
    task_id = instance.db.create_task("Task", "", "", "demo")
    task = instance.db.get_task(task_id)
    monkeypatch.setattr(desk, "ROOT", tmp_path)
    (tmp_path / "token").write_text("secret")
    live = True
    sent = []

    async def connect(cards):
        if not live:
            return None
        cards.append(dict(id=task_id, project="demo", session_id=None, enabled=False))
        return True

    async def control(request):
        assert request.headers["X-Hub-Token"] == "secret"
        sent.append(await request.json())
        return web.json_response({"ok": True})

    monkeypatch.setattr(desk, "connected", connect)

    async def scenario():
        nonlocal live
        upstream = web.Application()
        upstream.router.add_post("/api/control", control)
        app = instance.app()
        app.on_startup.clear()
        app.on_cleanup.clear()
        async with TestServer(upstream) as server, TestClient(TestServer(app)) as client:
            monkeypatch.setattr(desk, "URL", str(server.make_url("/")).rstrip("/"))
            headers = {"Origin": str(client.make_url("/")).rstrip("/")}
            path = f"/api/tasks/{task_id}/hub"
            data = dict(enabled=True, project="demo", session_id=None)
            assert (await desk.access([task]))["hub_choices"] == {str(task_id): False}
            assert (await client.post(path, json=data)).status == 403
            for patch, code in [({"enabled": 1}, 400), ({"project": "other"}, 409),
                                ({"session_id": "stale"}, 409), ({"action": "other"}, 400)]:
                assert (await client.post(path, json={**data, **patch}, headers=headers)).status == code
            assert not sent
            assert (await client.post(path, json=data, headers=headers)).status == 200
            assert sent == [dict(data, taskId=task_id, action="taskPreference")]
            live = False
            assert await desk.access([task]) == {"hub_desk": False, "hub_choices": {}}
            assert (await client.post(path, json=data, headers=headers)).status == 409
            assert len(sent) == 1
    try:
        asyncio.run(scenario())
    finally:
        instance.db.conn.close()
