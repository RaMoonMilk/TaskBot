"""Разделение по проектам: топики Telegram, PR проекта, проект = репозиторий, рабочая копия у задачи."""

import asyncio
import json
import sqlite3
from types import SimpleNamespace

from tg_inbox import bot as bot_mod
from tg_inbox import brain, links, orca, web
from tg_inbox.config import DEFAULT_PROJECT
from tg_inbox.db import DB

SITE = DEFAULT_PROJECT
TOOLS = "tools"


def wt(name, repo, path, main):
    return {"id": f"{repo}::{path}", "name": name, "path": path, "repo_id": repo, "is_main": main}


WORKTREES = [
    wt("hub-probe", "r2", "/o/hub-probe", False),
    wt(SITE, "r1", "/p/inbox", True),
    wt(TOOLS, "r2", "/p/tools", True),
]


# --- проект = репозиторий ---
def test_repos_group_worktrees_under_main_one():
    repos = orca.group_repos(WORKTREES)
    assert list(repos) == [SITE, TOOLS]
    assert [w["name"] for w in repos[TOOLS]] == [TOOLS, "hub-probe"]


def test_repo_without_main_in_list_named_by_first_worktree():
    assert list(orca.group_repos([wt("hub-probe", "r2", "/o/hub-probe", False)])) == ["hub-probe"]


# --- PR и ссылки по проекту ---
def test_open_prs_are_per_project_and_unknown_project_has_none():
    prs = links.OpenPRs("gh", {SITE: "q-inbox", TOOLS: "q-tools"})
    asked = []

    async def fetch(search, binary):
        assert binary == "gh"
        asked.append(search)
        return [{"number": len(asked)}]

    prs._fetch = fetch

    async def go():
        assert await prs.get(TOOLS) == [{"number": 1}]
        assert await prs.get(SITE) == [{"number": 2}]
        assert await prs.get(TOOLS) == [{"number": 1}]  # из кеша
        assert await prs.get("unconfigured") == []

    asyncio.run(go())
    assert asked == ["q-tools", "q-inbox"]


def test_card_template_uses_explicit_key_in_any_project():
    task = {"title": "Поправить DOC-1 и UTF-8", "details": "", "card": "", "project": TOOLS}
    template = "https://issues.example.test/record/{key}"
    assert links.build_links(task, [], {}, template, []) == []
    assert links.build_links({**task, "card": "DOC-1"}, [], {}, template, [])[0]["url"] == (
        "https://issues.example.test/record/DOC-1"
    )


def test_state_gives_prs_with_project_and_links_only_from_own_project():
    panel = web.Panel.__new__(web.Panel)
    panel.db = DB(":memory:")
    panel.cfg = SimpleNamespace(card_url="https://issues.example.test/{key}")
    panel.prs = links.OpenPRs("gh", {SITE: "k", TOOLS: "u"})
    panel.prs._cache = {
        SITE: [{"number": 77, "url": "https://demo.example.test/77", "title": "inbox", "headRefName": "", "repository": {"name": "inbox"}}],
        TOOLS: [],
    }
    panel.prs._at = {SITE: 1e12, TOOLS: 1e12}
    panel.prs.ttl = 1e13
    panel._wt, panel._wt_at = WORKTREES, 1e12

    async def no_agent(task):
        return None

    panel.agent_state = no_agent
    panel.db.create_task("Про PR 77", "", "", TOOLS)

    async def no_launchctl(*a, **k):
        return 1, ""

    real_run, web.run = web.run, no_launchctl
    try:
        data = json.loads(asyncio.run(panel.state(SimpleNamespace(query={}))).text)
        only = json.loads(asyncio.run(panel.state(SimpleNamespace(query={"project": SITE}))).text)
    finally:
        web.run = real_run
    assert only["tasks"] == [] and only["projects"] == data["projects"]
    assert data["prs"] == [{"label": "inbox#77", "title": "inbox", "url": "https://demo.example.test/77", "project": SITE}]
    assert data["tasks"][0]["links"] == []  # чужой PR с тем же номером к задаче не цепляется
    assert data["projects"] == [SITE, TOOLS]
    assert [w["name"] for w in data["worktrees"][TOOLS]] == [TOOLS, "hub-probe"]


# --- разбор по проектам ---
def test_apply_ops_creates_in_project_and_leaves_other_projects_alone():
    db = DB(":memory:")
    db.set_setting("current_project", "unconfigured")  # выбор в панели на бота больше не влияет
    other = db.create_task("Чужая", "", "", SITE)
    report = brain.apply_ops(db, [
        {"action": "create", "title": "Новая"},
        {"action": "close", "task_id": other},
        {"action": "update", "task_id": other, "details": "мусор"},
    ], TOOLS)
    assert [t for _, t in report] == [other + 1]
    assert db.get_task(other + 1)["project"] == TOOLS
    assert db.get_task(other)["status"] == "open" and db.get_task(other)["details"] == ""


def test_prompt_names_project():
    assert "Проект: tools" in brain.render_prompt([], [], TOOLS)
    assert f"Проект: {DEFAULT_PROJECT}" in brain.render_prompt([], [], SITE)


# --- база ---
def test_old_db_migrates_messages_and_tasks(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE messages (id INTEGER PRIMARY KEY, author TEXT NOT NULL, is_owner INTEGER NOT NULL DEFAULT 0,"
        " text TEXT NOT NULL, date INTEGER NOT NULL, processed INTEGER NOT NULL DEFAULT 0);"
        "INSERT INTO messages(author, text, date) VALUES ('Пользователь', 'глянь', 1);"
        "CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL, details TEXT NOT NULL DEFAULT '',"
        " due TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', created_at INTEGER NOT NULL,"
        " updated_at INTEGER NOT NULL, closed_at INTEGER);"
        "INSERT INTO tasks(title, created_at, updated_at) VALUES ('старая', 1, 1);"
    )
    conn.commit()
    conn.close()
    db = DB(path)
    assert db.pending_messages(SITE)[0]["text"] == "глянь"
    assert db.pending_messages(TOOLS) == []
    assert db.get_task(1)["project"] == SITE and db.get_task(1)["worktree"] == ""


def test_tasks_filter_by_project():
    db = DB(":memory:")
    a = db.create_task("a", "", "", SITE)
    b = db.create_task("b", "", "", TOOLS)
    assert [t["id"] for t in db.open_tasks(TOOLS)] == [b]
    assert {t["id"] for t in db.open_tasks()} == {a, b}
    db.set_status(a, "done")
    db.set_status(b, "done")
    assert [t["id"] for t in db.closed_tasks(project=TOOLS)] == [b]
    assert [t["id"] for t in db.closed_since(0, SITE)] == [a]


# --- Telegram ---
class FakeBot:
    def __init__(self):
        self.sent = []
        self.actions = []

    async def send_message(self, chat, text, message_thread_id=None, reply_markup=None):
        self.sent.append((message_thread_id, text))

    async def send_chat_action(self, chat, action, message_thread_id=None):
        self.actions.append(message_thread_id)


class FakePRs:
    async def get(self, project):
        return []


def make_app(topics=True):
    app = bot_mod.App.__new__(bot_mod.App)
    app.cfg = SimpleNamespace(owner_id=1, codex_bin="", codex_model="", data_dir=".", card_url="https://demo.example.test/{key}",
                              batch_delay_sec=0)
    app.db = DB(":memory:")
    if topics:
        app.db.set_topic(SITE, 10)
        app.db.set_topic(TOOLS, 20)
    app.bot, app.prs, app.gh = FakeBot(), FakePRs(), None
    app._lock, app._timers, app._nudged_at = asyncio.Lock(), {}, 0.0
    return app


class FakeMessage:
    forward_origin = None
    text = "сделать"
    caption = None
    photo = document = video = voice = video_note = audio = sticker = None

    def __init__(self, thread=None):
        self.message_thread_id = thread
        self.date = SimpleNamespace(timestamp=lambda: 1)
        self.answers = []

    async def answer(self, text, reply_markup=None):
        self.answers.append(text)


def test_message_goes_to_project_of_its_topic():
    app = make_app()

    async def go():
        await app.on_message(FakeMessage(20))
        for timer in app._timers.values():
            timer.cancel()

    asyncio.run(go())
    assert [m["project"] for m in app.db.pending_messages()] == [TOOLS]


def test_message_outside_topic_is_not_saved_and_nudges_once():
    app = make_app()
    first, second = FakeMessage(None), FakeMessage(None)
    asyncio.run(app.on_message(first))
    asyncio.run(app.on_message(second))  # пачка пересылок — одно напоминание, а не десять
    assert app.db.pending_messages() == []
    assert "топик" in first.answers[0] and second.answers == []


def test_without_topics_uses_default_project():
    """Пока топики не заведены, бот работает как раньше: включение Threaded mode ничего не ломает."""
    app = make_app(topics=False)

    async def go():
        await app.on_message(FakeMessage(None))
        for timer in app._timers.values():
            timer.cancel()

    asyncio.run(go())
    assert [m["project"] for m in app.db.pending_messages()] == [SITE]


def test_process_splits_projects_and_answers_in_their_topics(monkeypatch):
    app = make_app()
    k = app.db.create_task("Задача Inbox", "", "", SITE)
    u = app.db.create_task("Задача Tools", "", "", TOOLS)
    app.db.add_message("Пользователь", "про inbox", 1, False, SITE)
    app.db.add_message("я", "про tools", 2, True, TOOLS)
    prompts = []

    async def ask(prompt, *a):
        prompts.append(prompt)
        return [{"action": "create", "title": "Новая в inbox" if "про inbox" in prompt else "Новая в tools"}]

    async def no_collect(*a):
        return {}

    monkeypatch.setattr(bot_mod.brain, "ask_codex", ask)
    monkeypatch.setattr(bot_mod.collector, "collect", no_collect)
    asyncio.run(app.process())

    inbox_prompt = next(p for p in prompts if "про inbox" in p)
    tools_prompt = next(p for p in prompts if "про tools" in p)
    assert "Задача Tools" not in inbox_prompt and "Задача Inbox" not in tools_prompt
    assert {t["title"]: t["project"] for t in app.db.open_tasks() if t["id"] not in (k, u)} == {
        "Новая в inbox": SITE, "Новая в tools": TOOLS}
    by_thread = dict(app.bot.sent)
    assert "Новая в inbox" in by_thread[10] and "Новая в tools" in by_thread[20]
    assert sorted(app.bot.actions) == [10, 20]
    assert app.db.pending_messages() == []


def test_tasks_command_shows_only_topic_project():
    app = make_app()
    app.db.create_task("Задача Inbox", "", "", SITE)
    app.db.create_task("Задача Tools", "", "", TOOLS)
    msg = FakeMessage(20)
    asyncio.run(app.on_tasks(msg))
    assert "Задача Tools" in msg.answers[0] and "Задача Inbox" not in msg.answers[0]
    outside = FakeMessage(None)
    asyncio.run(app.on_tasks(outside))
    assert "топик" in outside.answers[0]


def test_digest_goes_to_each_topic_and_survives_deleted_topic():
    app = make_app()
    app.db.create_task("Задача Inbox", "", "", SITE)
    app.db.create_task("Задача Tools", "", "", TOOLS)
    real = app.bot.send_message

    async def send(chat, text, message_thread_id=None, reply_markup=None):
        if message_thread_id == 10:
            raise RuntimeError("message thread not found")
        await real(chat, text, message_thread_id, reply_markup)

    app.bot.send_message = send
    asyncio.run(app.send_digest())
    assert [t for t, _ in app.bot.sent] == [20]
    assert "Задача Tools" in app.bot.sent[0][1]


# --- панель: рабочая копия задачи ---
def make_panel():
    panel = web.Panel.__new__(web.Panel)
    panel.db = DB(":memory:")
    panel._wt, panel._wt_at = WORKTREES, 1e12
    return panel


def test_task_tree_follows_card_and_defaults_to_main():
    panel = make_panel()
    task = panel.db.create_task("т", "", "", TOOLS)
    assert asyncio.run(panel.task_tree(panel.db.get_task(task)))[0]["name"] == TOOLS
    panel.db.set_worktree(task, "/o/hub-probe")
    tree, main = asyncio.run(panel.task_tree(panel.db.get_task(task)))
    assert tree["name"] == "hub-probe" and main["name"] == TOOLS


def test_task_tree_is_none_when_tree_deleted():
    panel = make_panel()
    task = panel.db.create_task("т", "", "", TOOLS)
    panel.db.set_worktree(task, "/o/gone")
    assert asyncio.run(panel.task_tree(panel.db.get_task(task)))[0] is None


def test_remember_agent_stores_tree_only_from_own_project():
    panel = make_panel()
    task = panel.db.create_task("т", "", "", TOOLS)
    term = {"handle": "h", "tabId": "t", "worktreeId": "w"}
    panel.remember_agent(task, {**term, "worktreePath": "/o/hub-probe"})
    assert panel.db.get_task(task)["worktree"] == "/o/hub-probe"
    panel.remember_agent(task, {**term, "worktreePath": "/p/inbox"})  # вкладка чужого проекта
    assert panel.db.get_task(task)["worktree"] == "/o/hub-probe"
    panel.remember_agent(task, {**term, "worktreePath": "/p/tools"})  # основная копия — поле пустое
    assert panel.db.get_task(task)["worktree"] == ""


def test_changing_tree_forgets_session_tied_to_old_folder():
    panel = make_panel()
    task = panel.db.create_task("т", "", "", TOOLS)
    panel.db.set_session(task, "a9a3cab5-d624-4d0e-9a3b-000000000000")
    panel.db.set_agent(task, "{}")

    class Req:
        match_info = {"id": str(task)}

        def __init__(self, body):
            self.body = body

        async def json(self):
            return self.body

    asyncio.run(panel.update_task(Req({"worktree": ""})))  # то же значение — сессия на месте
    assert panel.db.get_task(task)["session_id"]
    asyncio.run(panel.update_task(Req({"worktree": "/o/hub-probe"})))
    row = panel.db.get_task(task)
    assert row["worktree"] == "/o/hub-probe" and row["session_id"] is None and row["agent"] is None
