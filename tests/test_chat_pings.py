import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tg_inbox import chat_pings, ping, task_chat
from tg_inbox.db import DB

URL = "https://github.com/demo/site/pull/42"
OTHER = "https://github.com/demo/lib/pull/43"


@pytest.fixture
def chat(monkeypatch):
    db = DB(":memory:")
    cfg = SimpleNamespace(codex_bin="codex", codex_model="", gh_bin="disabled")
    monkeypatch.setattr(ping, "github", AsyncMock(side_effect=AssertionError("offline only")))
    stub = AsyncMock()
    monkeypatch.setattr(task_chat.brain, "ask_structured", stub)
    task = db.create_task("Demo", "", "", "demo")
    db.set_status(task, "done")
    for url in [URL, OTHER]:
        db.upsert_pr(task, dict(repo=url.split("/")[-3], number=int(url.split("/")[-1]),
                               url=url, state="OPEN", title="Demo"), "manual")

    def send(text, *commands, project="demo", rid=None):
        stub.return_value = json.dumps({"reply": "Ответ", "ops": [], "pings": commands})
        return asyncio.run(task_chat.answer(db, cfg, project, text, rid or f"message-{stub.await_count}"))[0]
    return db, send


def cmd(action, *pairs, ident=None):
    return dict(action=action, message="Test", watch_id=ident,
                conditions=[dict(kind=k, target=v) for k, v in pairs])


def test_group_history_retry_and_cancel(chat):
    db, send = chat
    text = "Пингани когда смержат все PR задачи №1"
    request = cmd("watch", ("merged", "task:1"))
    first = send(text, request, rid="same-request")
    assert first == send(text, request, rid="same-request") == task_chat.history(db, "demo")[0]
    assert first["pings"] == [{"id": 1, "action": "watch"}]
    assert "уже в очереди" in send(text, request)["reply"]
    assert len(ping.active_watches(db)) == 1
    assert {c["url"] for c in ping.active_watches(db)[0]["conditions"]} == {URL, OTHER}
    assert "#1" in send("Мои пинги", cmd("list"))["reply"]
    assert "#1" not in send("Мои пинги", cmd("list"), project="other")["reply"]
    with pytest.raises(ValueError):
        send("Отмени пинг №1", cmd("cancel", ident=1), project="other")
    assert "отменён" in send("Отмени пинг №1", cmd("cancel", ident=1))["reply"]
    assert not ping.active_watches(db)


def test_a_known_pr_does_not_expose_another_projects_watch(chat):
    db, send = chat
    task = db.create_task("Same PR", "", "", "other")
    db.upsert_pr(task, dict(repo="site", number=42, url=URL, state="OPEN", title="Demo"), "manual")

    send("Пингани когда смержат PR 42", cmd("watch", ("merged", "42")))

    assert "#1" in send("Мои пинги", cmd("list"))["reply"]
    assert "#1" not in send("Мои пинги", cmd("list"), project="other")["reply"]
    with pytest.raises(ValueError):
        send("Отмени пинг №1", cmd("cancel", ident=1), project="other")


def test_feedback_and_ci(chat, monkeypatch):
    db, send = chat
    monkeypatch.setattr(ping, "feedback_snapshot", AsyncMock(return_value=(True, {"old": "known"})))
    send("Следи за комментариями в PR 42", cmd("watch", ("feedback", "42")))
    assert json.loads(db.get_setting("ping.feedback.1")) == ["old"]
    monkeypatch.setattr(ping, "github", AsyncMock(return_value={"state": "active"}))
    send("Уведоми, когда пройдут CI, Full Tests и будет апрув по site#42",
         cmd("watch", ("full", "site#42"), ("ci", "42"), ("approved", URL)))
    assert len(ping.active_watches(db)[1]["conditions"]) == 3
    send("Сними пинг #1", cmd("cancel", ident=1))
    assert db.get_setting("ping.feedback.1") is None


def test_immediate_and_negative(chat):
    db, send = chat
    for text in ["Чтобы пингов сейчас ничего не было", "Не ставь пинги сейчас", "Пинг через час", "Отправь пинг сейчас, когда пройдёт CI"]:
        with pytest.raises(ValueError):
            send(text, cmd("now"))
    assert not ping.active_watches(db)
    send("Отправь пинг сейчас", cmd("now"))
    assert ping.active_watches(db)[0]["conditions"] == []


def test_unknown_and_ambiguous(chat):
    db, send = chat
    for target in ["task:1", "task:3", "99", "https://github.com/demo/not-requested/pull/45"]:
        with pytest.raises(ValueError):
            send("Пингани при мерже PR задачи №1", cmd("watch", ("merged", target)))
    with pytest.raises(ValueError):
        chat_pings.resolve("42", [URL, URL.replace("site", "lib")], "PR 42")
    assert not ping.active_watches(db)


def test_no_partial_changes(chat):
    db, send = chat
    with pytest.raises(ValueError):
        send("Пингани при мерже PR 42 и 99", cmd("watch", ("merged", "42")), cmd("watch", ("merged", "99")))
    assert not task_chat.history(db, "demo")
    assert not ping.active_watches(db)


def test_disabled_workflow(chat, monkeypatch):
    db, send = chat
    monkeypatch.setattr(ping, "github", AsyncMock(return_value={"state": "disabled_manually"}))
    with pytest.raises(ValueError, match="full-tests.yml"):
        send("Пингани про Full Tests PR 42", cmd("watch", ("full", "42")))
    assert not ping.active_watches(db)
