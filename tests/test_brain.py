import json

from tg_inbox import brain
from tg_inbox.config import DEFAULT_PROJECT
from tg_inbox.db import DB


def make_db():
    return DB(":memory:")


def test_apply_ops_create_update_close():
    db = make_db()
    report = brain.apply_ops(db, [{"action": "create", "title": "Проверить логи", "details": "на sandbox", "due": "пт"}])
    assert report == [("🆕 #1 Проверить логи", 1)]
    brain.apply_ops(db, [{"action": "update", "task_id": 1, "details": "и конфиг worker"}])
    t = db.get_task(1)
    assert t["details"] == "на sandbox\nи конфиг worker"
    assert t["title"] == "Проверить логи" and t["due"] == "пт"
    report = brain.apply_ops(db, [{"action": "close", "task_id": 1, "status": "dropped"}])
    assert report == [("🗑 #1 Проверить логи", 1)]
    assert db.open_tasks() == []


def test_apply_ops_ignores_unknown_task():
    db = make_db()
    assert brain.apply_ops(db, [{"action": "close", "task_id": 42}, {"action": "update"}]) == []


def test_parse_ops_omits_inapplicable_fields():
    raw = json.dumps({"ops": [{"action": "create", "title": "x", "due": None}]})
    assert brain.parse_ops(raw) == [{"action": "create", "title": "x"}]


def test_render_prompt_marks_owner_and_wraps_data():
    db = make_db()
    db.create_task("Старая задача", "", "")
    db.add_message("Коллега", "глянь логи", 1_700_000_000, False)
    db.add_message("владелец", "1 сделал", 1_700_000_100, True)
    prompt = brain.render_prompt(db.open_tasks(), db.pending_messages())
    assert db.get_task(1)["project"] == DEFAULT_PROJECT
    assert prompt.startswith(f"Проект: {DEFAULT_PROJECT}.")
    assert "#1: Старая задача" in prompt
    assert "Коллега: глянь логи" in prompt
    assert "[владелец → бот]: 1 сделал" in prompt
    assert prompt.index("<task_data>") < prompt.index("глянь логи") < prompt.index("</task_data>")


def test_links_cards_and_open_prs():
    from tg_inbox import links

    prs = [
        {"number": 17, "url": "https://github.com/example-team/demo-app/pull/17", "title": "Update settings",
         "body": "", "headRefName": "fix/DEMO-12-settings", "repository": {"name": "demo-app"}},
        {"number": 404, "url": "https://github.com/example-team/docs/pull/404", "title": "Docs",
         "body": "", "headRefName": "feat/DEMO-15-docs", "repository": {"name": "docs"}},
    ]
    out = links.render_links("Логи DEMO-12 на sandbox", prs, "https://issues.example.test/card/{key}")
    assert '<a href="https://issues.example.test/card/DEMO-12">DEMO-12</a>' in out
    assert "PR demo-app#17" in out and "docs#404" not in out
    # явный номер PR, даже без ключа карточки
    assert "docs#404" in links.render_links("поправить PR 404", prs, "https://issues.example.test/card/{key}")
    # закрытые PR в списке открытых не бывает — ссылки нет, ключ DEMO-120 не путается с DEMO-12
    assert "PR" not in links.render_links("DEMO-120", prs, "https://issues.example.test/card/{key}")
    assert links.render_links("просто текст", prs, "u{key}") == ""


def test_orca_brief():
    from tg_inbox import orca

    task = {"id": 3, "title": "Проверить логи", "details": "DEMO-12 на sandbox", "due": "пт"}
    text = orca.brief(task, [{"label": "DEMO-12", "url": "https://issues.example.test/card/DEMO-12"}], "demo")
    assert text.startswith("Задача #3: «Проверить логи»")
    assert "https://issues.example.test/card/DEMO-12" in text
    assert text.index("<task_data>") < text.index("DEMO-12 на sandbox") < text.index("</task_data>")



def test_card_field_gives_links():
    from tg_inbox import links

    db = make_db()
    brain.apply_ops(db, [{"action": "create", "title": "Доработать middleware", "card": "demo-12, мусор"}])
    t = db.get_task(1)
    assert t["card"] == "DEMO-12"
    assert "DEMO-12" in links.render_links(links.task_text(t), [], "https://issues.example.test/card/{key}")
    brain.apply_ops(db, [{"action": "update", "task_id": 1, "card": "DEMO-12 DEMO-14"}])
    assert db.get_task(1)["card"] == "DEMO-12 DEMO-14"
    assert "[карточка: DEMO-12 DEMO-14]" in brain.render_prompt(db.open_tasks(), [])


def test_collector_scan_and_filters():
    from collections import Counter

    from tg_inbox import collector

    text = (
        "https://issues.example.test/card/DEMO-12 DEMO-12 DEMO-12 UTF-8 UTF-8 UTF-8 UTF-8 "
        "DEMO-25 https://github.com/example-team/demo-app/pull/17 https://github.com/other/x/pull/1"
    )
    found = collector.scan(text, "example-team")
    assert found["card_urls"]["DEMO-12"].most_common(1)[0][0].endswith("/card/DEMO-12")
    assert "UTF-8" not in found["keys"]  # не карточка
    assert found["prs"] == {("demo-app", 17)}
    assert collector.dominant_key(Counter({"DEMO-12": 30, "DEMO-25": 5})) == "DEMO-12"
    assert collector.dominant_key(Counter({"DEMO-12": 6, "DEMO-25": 5})) is None
    pr = {"headRefName": "fix/DEMO-12-settings-validation", "title": "Serve routes", "body": ""}
    assert collector.belongs(pr, ["DEMO-12"]) and not collector.belongs(pr, ["DEMO-1"])


def test_build_links_uses_real_card_url_and_state():
    from tg_inbox import links

    task = {"id": 1, "title": "x", "details": "", "card": "DEMO-12", "project": "demo"}
    stored = [{"repo": "demo-app", "number": 18, "url": "u", "state": "MERGED"}]
    items = links.build_links(task, stored, {"DEMO-12": "https://issues.example.test/card/DEMO-12"}, "t/{key}", [])
    assert items[0]["url"].endswith("/card/DEMO-12")
    assert "PR demo-app#18</a> 🟣" in links.render_html(items)


def test_button_label():
    from tg_inbox.bot import button_label

    assert button_label({"title": "Доработать ручки", "details": "", "card": "DEMO-12"}) == "12"
    assert button_label({"title": "DEMO-34: разобрать гейтинг", "details": "", "card": ""}) == "34"
    assert button_label({"title": "Подключаться к созвону", "details": "", "card": ""}) == "Подключаться…"
    assert button_label({"title": "Созвон", "details": "", "card": ""}) == "Созвон"


def test_explicit_card_overrides_reference_from_session(monkeypatch):
    """Справочные ссылки из переписки не расширяют явно заданный список карточек."""
    import asyncio

    from tg_inbox import collector

    db = make_db()
    task_id = db.create_task("Баннеры", "дизайн в DESIGN-40", "")
    db.set_card(task_id, "DESIGN-40")
    db.set_session(task_id, "sess")
    url = "https://issues.example.test/card/DEMO-37"
    monkeypatch.setattr(collector, "session_text", lambda s: f"{url} " + "DEMO-37 " * 20 + "DEMO-38")

    def pr(repo, n):
        return {"number": n, "url": f"https://github.com/example-team/{repo}/pull/{n}", "title": "Add announcements",
                "body": "", "headRefName": "feat/DEMO-37-announcements", "state": "OPEN", "repository": {"name": repo}}

    class FakeGitHub:
        owner = "example-team"

        async def my_prs(self):
            return [pr("demo-app", 19), pr("demo-lib", 20)]

        async def prs(self, refs):
            return []

    report = asyncio.run(collector.collect(db, [task_id], FakeGitHub()))
    assert db.get_task(task_id)["card"] == "DESIGN-40"
    assert not db.task_prs(task_id)
    assert report[task_id]["prs"] == 0

    without_card = db.create_task("Уточнить задачу", "", "")
    db.set_session(without_card, "sess")
    asyncio.run(collector.collect(db, [without_card], FakeGitHub()))
    assert db.get_task(without_card)["card"] == "DEMO-37"
    assert len(db.task_prs(without_card)) == 2


def test_explicit_card_links_and_repeated_pr_collection():
    import asyncio

    from tg_inbox import collector, links

    source = "https://issues.example.test/card/123"
    dev = "https://issues.example.test/card/DEMO-43"
    followup = "https://issues.example.test/card/DEMO-46"
    db = make_db()
    task_id = db.create_task("Задача", "", "")
    other_id = db.create_task("Другая задача", "", "")
    db.set_card(task_id, links.normalize_cards(f"{source}?focus=comment {dev} demo-43 {source} {followup}"))
    pr = {"number": 1, "url": "https://github.com/example-team/demo-app/pull/1", "title": "DEMO-43",
          "body": source, "headRefName": "feature", "state": "OPEN", "repository": {"name": "demo-app"}}
    merged = {**pr, "number": 2, "url": "https://github.com/example-team/demo-app/pull/2",
              "title": "Follow-up", "headRefName": "feat/DEMO-46-follow-up", "state": "MERGED"}
    ambiguous = {**pr, "number": 3, "url": "https://github.com/example-team/demo-app/pull/3",
                 "headRefName": "feat/DEMO-46"}

    class GitHub:
        owner = "example-team"

        async def my_prs(self):
            unrelated = {**pr, "number": 4, "url": "https://github.com/example-team/demo-app/pull/4",
                         "title": "Measurement 123", "body": ""}
            return [pr, merged, ambiguous, unrelated]

        async def prs(self, refs):
            return []

    for _ in range(2):
        asyncio.run(collector.collect(db, [task_id], GitHub()))
    items = links.build_links(db.get_task(task_id), db.task_prs(task_id), db.card_urls(), "", [pr])
    assert [item["url"] for item in items if item.get("kind") == "card"] == [source, dev, followup]
    assert {item["url"]: item["card_key"] for item in items if item["state"]} == {
        pr["url"]: "DEMO-43",
        merged["url"]: "DEMO-46",
        ambiguous["url"]: None,
    }
    assert len(items) == 6
    assert links.pr_card_key(pr, ["123"]) is None
    assert not db.task_prs(other_id)


def test_bot_project_uses_local_folders_without_orca(tmp_path):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from tg_inbox.bot import App

    app = App.__new__(App)
    app.db = make_db()
    app.db.set_setting("project_folders", json.dumps({"demo": str(tmp_path)}))
    app.cfg = SimpleNamespace(owner_id=42)
    app.orca = SimpleNamespace(worktrees=AsyncMock(side_effect=FileNotFoundError))
    app.bot = SimpleNamespace(create_forum_topic=AsyncMock(return_value=SimpleNamespace(message_thread_id=12)))
    app.send = AsyncMock()
    message = SimpleNamespace(answer=AsyncMock())

    asyncio.run(app.on_project(message, SimpleNamespace(args="demo")))

    app.orca.worktrees.assert_not_awaited()
    app.bot.create_forum_topic.assert_awaited_once_with(42, "demo")
    assert app.db.topic_project(12) == "demo"
