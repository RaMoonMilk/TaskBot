import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from tg_inbox import notifications as inbox, ping
from tg_inbox.db import DB
from tg_inbox.web import Panel

URL = "https://github.com/example/demo/pull/42"
CFG = SimpleNamespace(owner_id=123, gh_bin="gh")


def enqueue(db, message="Done", conditions=()):
    with db.conn:
        return db.conn.execute("INSERT INTO ping_watches(message,conditions) VALUES (?,?)",
                               (message, json.dumps(conditions))).lastrowid


@pytest.mark.parametrize("macos,telegram", [(True, False), (False, True), (True, True), (False, False)])
def test_one_shot_across_restarts(tmp_path, monkeypatch, macos, telegram):
    path = tmp_path / "demo.db"
    db = DB(path)
    db.set_setting(ping.TOPIC_KEY, "12")
    db.set_setting(inbox.CHANNELS, json.dumps(dict(macos=macos, telegram=telegram)))
    monkeypatch.setattr(inbox, "banner", AsyncMock())
    bot = SimpleNamespace(send_message=AsyncMock())
    for i in range(3):
        enqueue(db)
        asyncio.run(ping.poll(bot, CFG, db))
        db.conn.close()
        db = DB(path)
    assert not ping.active_watches(db)
    assert len(inbox.unread(db)) == 1
    assert inbox.banner.await_count == int(macos)
    assert bot.send_message.await_count == int(telegram)


def test_new_head_only(monkeypatch):
    db = DB(":memory:")
    monkeypatch.setattr(inbox, "banner", AsyncMock())
    state = dict(headRefOid="a", state="OPEN", isDraft=False, reviewDecision="APPROVED")
    monkeypatch.setattr(ping, "pr_state", AsyncMock(return_value=state))
    for i, sha in enumerate(["a", "a", "b"]):
        state["headRefOid"] = sha
        enqueue(db, str(i), [["approved", URL]])
        asyncio.run(ping.poll(None, CFG, db))
    assert [r["message"] for r in inbox.unread(db)] == ["2", "0"]
    assert inbox.banner.await_count == 2


def test_channel_failure_keeps_inbox(monkeypatch):
    db = DB(":memory:")
    db.set_setting(ping.TOPIC_KEY, "12")
    db.set_setting(inbox.CHANNELS, '{"macos":true,"telegram":true}')
    monkeypatch.setattr(inbox, "banner", AsyncMock(side_effect=OSError()))
    bot = SimpleNamespace(send_message=AsyncMock())
    enqueue(db)
    asyncio.run(ping.poll(bot, CFG, db))
    asyncio.run(ping.poll(bot, CFG, db))
    assert "macOS" in inbox.unread(db)[0]["error"]
    assert not ping.active_watches(db)
    bot.send_message.assert_awaited_once()


def test_feedback_retry_does_not_replay_banner(monkeypatch):
    db = DB(":memory:")
    db.set_setting(ping.TOPIC_KEY, "12")
    db.set_setting(inbox.CHANNELS, '{"macos":true,"telegram":true}')
    db.set_setting("ping.feedback.1", "[]")
    enqueue(db, "Review", [["feedback", URL]])
    monkeypatch.setattr(inbox, "banner", AsyncMock())
    monkeypatch.setattr(ping, "feedback_snapshot", AsyncMock(return_value=(True, {"discussion_r3": "Review"})))
    bot = SimpleNamespace(send_message=AsyncMock(side_effect=RuntimeError()))
    for _ in range(4):
        asyncio.run(ping.poll(bot, CFG, db))
    assert bot.send_message.await_count == 2
    inbox.banner.assert_awaited_once()
    assert len(inbox.unread(db)) == 1


def test_inbox_api(monkeypatch):
    p = Panel.__new__(Panel)
    p.db = DB(":memory:")
    monkeypatch.setattr(inbox, "banner", AsyncMock())

    async def run():
        app = p.app()
        app.on_startup.clear()
        app.on_cleanup.clear()
        async with TestClient(TestServer(app)) as c:
            async def post(**kw):
                return await c.post("/api/notifications", json=kw)
            assert (await post(action="channels", macos=True, telegram=True)).status == 400
            assert (await post(action="channels", macos=False, telegram=False)).status == 200
            assert not any(inbox.channels(p.db).values())
            enqueue(p.db, "First")
            enqueue(p.db, "Next")
            await ping.poll(None, CFG, p.db)
            assert (await post(action="read", ids=[1])).status == 200
            assert [n["message"] for n in inbox.unread(p.db)] == ["Next"]
            assert (await post(action="test")).status == 200
            inbox.banner.assert_awaited_once()
            assert (await post(action="cancel", id=enqueue(p.db))).status == 200
            assert not ping.active_watches(p.db)

    asyncio.run(run())
