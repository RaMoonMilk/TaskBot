import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tg_inbox import ping
from tg_inbox.db import DB

URL = "https://github.com/example-team/app/pull/42"


def test_sources_paginate_and_ignore_bots_self_and_empty_reviews(monkeypatch):
    def event(n, login="reviewer", kind="User", **kwargs):
        return dict(id=n, user=dict(login=login, type=kind), **kwargs)

    async def github(_, *args):
        if args[-1].endswith("/42"):
            return {"state": "open", "user": {"login": "author"}}
        assert "--paginate" in args and "--slurp" in args
        if "/issues/" in args[-1]:
            return [[event(1, "author"), event(2, "robot", "Bot")], [event(3)]]
        if "/comments" in args[-1]:
            return [[event(3)]]
        return [[event(4, state="COMMENTED", body="  "), event(5, state="APPROVED", body=""),
                 event(6, state="CHANGES_REQUESTED", body=""), event(7, state="PENDING", body="draft"),
                 event(8, state="COMMENTED", body="question")]]

    monkeypatch.setattr(ping, "github", github)
    opened, events = asyncio.run(ping.feedback_snapshot("gh", URL))
    assert opened and set(events) == {"issuecomment-3", "discussion_r3", "pullrequestreview-6", "pullrequestreview-8"}
    assert "запросил правки" in events["pullrequestreview-6"]


def test_feedback_subscription_cli_restart_retry_close_and_cancel(tmp_path, monkeypatch):
    cfg = SimpleNamespace(data_dir=tmp_path, gh_bin="gh", owner_id=23)
    monkeypatch.setattr(ping, "load", lambda: cfg)
    path = tmp_path / "tg-inbox.db"
    db = DB(path)
    db.set_setting(ping.TOPIC_KEY, "54")
    events = {"issuecomment-3": "Old"}
    snapshot = AsyncMock(return_value=(True, events))
    monkeypatch.setattr(ping, "feedback_snapshot", snapshot)
    bot = SimpleNamespace(send_message=AsyncMock())

    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["taskbot ping", *args])
        ping.main()

    with pytest.raises(SystemExit):
        cli("add", "Review", f"feedback={URL}", f"approved={URL}")
    cli("add", "Review", f"feedback={URL}")
    cli("add", "Review", f"feedback={URL}")
    assert len(ping.active_watches(db)) == 1
    assert "Комментарии" in ping.watch_text(ping.active_watches(db)[0])
    asyncio.run(ping.poll(bot, cfg, db))
    bot.send_message.assert_not_called()
    events.update({"discussion_r7": "First", "pullrequestreview-8": "Second"})
    bot.send_message.side_effect = [None, RuntimeError("network")]
    asyncio.run(ping.poll(bot, cfg, db))
    assert json.loads(db.get_setting("ping.feedback.1")) == ["discussion_r7", "issuecomment-3"]
    db.conn.close()
    db = DB(path)
    bot.send_message.side_effect = None
    asyncio.run(ping.poll(bot, cfg, db))
    asyncio.run(ping.poll(bot, cfg, db))
    assert bot.send_message.await_count == 3
    assert bot.send_message.await_args.args[1].endswith(f"{URL}#pullrequestreview-8")
    assert bot.send_message.await_args.kwargs["message_thread_id"] == 54
    events["discussion_r9"] = "Final"
    snapshot.return_value = (False, events)
    asyncio.run(ping.poll(bot, cfg, db))
    assert bot.send_message.await_count == 4
    assert not ping.active_watches(db)
    assert db.get_setting("ping.feedback.1") is None
    snapshot.return_value = (True, events)
    cli("add", "Review", f"feedback={URL}")
    cli("cancel", "2")
    assert not ping.active_watches(db)
    assert db.get_setting("ping.feedback.2") is None
