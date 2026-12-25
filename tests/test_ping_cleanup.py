import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tg_inbox import ping
from tg_inbox.db import DB

PR = "https://github.com/example/repo/pull/1"
OTHER_PR = "https://github.com/example/repo/pull/2"


def pr(state):
    return {
        "state": state,
        "reviewDecision": "REVIEW_REQUIRED",
        "isDraft": False,
        "headRefOid": "first-head",
    }


def poll(monkeypatch, conditions, states):
    db = DB(":memory:")
    db.set_setting(ping.TOPIC_KEY, "9")
    with db.conn:
        db.conn.execute(
            "INSERT INTO ping_watches (message, conditions) VALUES (?, ?)",
            ("Test watch", json.dumps(conditions)),
        )
    bot = SimpleNamespace(send_message=AsyncMock())
    cfg = SimpleNamespace(gh_bin="gh", owner_id=1)

    async def pr_state(binary, url):
        state = states[url]
        if isinstance(state, Exception):
            raise state
        return pr(state)

    monkeypatch.setattr(ping, "pr_state", pr_state)
    workflow_passed = AsyncMock(return_value=False)
    monkeypatch.setattr(ping, "workflow_passed", workflow_passed)
    asyncio.run(ping.poll(bot, cfg, db))
    status = db.conn.execute("SELECT status FROM ping_watches").fetchone()["status"]
    assert bool(ping.active_watches(db)) == (status == "pending")
    return status, bot.send_message, workflow_passed


@pytest.mark.parametrize("condition", ["approved", "ci", "full"])
@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_poll_cancels_open_pr_conditions_when_pr_finishes(monkeypatch, condition, state):
    status, send, workflow = poll(monkeypatch, [[condition, PR]], {PR: state})
    assert status == "cancelled"
    send.assert_not_awaited()
    workflow.assert_not_awaited()


def test_poll_cancels_merge_condition_for_pr_closed_without_merge(monkeypatch):
    status, send, _ = poll(monkeypatch, [["merged", PR]], {PR: "CLOSED"})
    assert status == "cancelled"
    send.assert_not_awaited()


def test_poll_checks_later_pr_after_unmet_condition(monkeypatch):
    status, send, _ = poll(
        monkeypatch,
        [["approved", PR], ["merged", OTHER_PR]],
        {PR: "OPEN", OTHER_PR: "CLOSED"},
    )
    assert status == "cancelled"
    send.assert_not_awaited()


def test_poll_delivers_successful_merge(monkeypatch):
    status, send, _ = poll(monkeypatch, [["merged", PR]], {PR: "MERGED"})
    assert status == "sent"
    send.assert_awaited_once_with(1, f"🔔 Test watch\n\n{PR}", message_thread_id=9)


@pytest.mark.parametrize("state", ["OPEN", RuntimeError("GitHub API unavailable")])
def test_poll_retains_watch_until_result_is_known(monkeypatch, state):
    status, send, _ = poll(monkeypatch, [["approved", PR]], {PR: state})
    assert status == "pending"
    send.assert_not_awaited()
