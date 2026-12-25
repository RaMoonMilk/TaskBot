import asyncio
from contextlib import closing
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp.test_utils import TestClient, TestServer
import pytest

from tg_inbox import quick_links, task_chat, web
from tg_inbox.db import DB


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(quick_links, "ENV_PATH", tmp_path / ".env")
    for name in ("TELEGRAM_BOT_TOKEN", "OWNER_USER_ID", "BOT_USERNAME"):
        monkeypatch.delenv(name, raising=False)
    db = DB(tmp_path / "tasks.db")
    with closing(db.conn):
        yield db


def test_chat_commands_are_local_and_retryable(db, monkeypatch):
    ask = AsyncMock(side_effect=AssertionError("Fell through to Codex"))
    monkeypatch.setattr(task_chat.brain, "ask_structured", ask)

    async def command(text, rid):
        result, _ = await task_chat.answer(db, SimpleNamespace(), "demo", text, rid)
        assert result["tasks"] == result["pings"] == []
        return result["reply"]

    async def scenario():
        text = "Пожалуйста, закрепи ссылку https://example.com как Документация"
        first = await command(text, "request-1")
        assert first == "Закрепил ссылку «Документация»."
        assert await command("Покажи быстрые ссылки", "request-2") == "Документация — https://example.com"
        assert await command("Открепи ссылку Документация", "request-3") == "Открепил ссылку «Документация»."
        assert await command(text, "request-1") == first
        assert await command("Покажи быстрые ссылки", "request-4") == "Быстрых ссылок пока нет."
        assert len(task_chat.history(db, "demo")) == 4
        assert not quick_links.list_links(db)
        assert "Укажи одну ссылку" in await command("Закрепи ссылку javascript:alert(1)", "request-5")
        assert "Используй ссылку" in await command("Закрепи ссылку https://user:pass@example.com", "request-6")
        assert not quick_links.list_links(db)

    asyncio.run(scenario())
    ask.assert_not_awaited()


def test_legacy_filters_templates_but_keeps_custom_links(db):
    preset = [{"label": label, "url": url} for label, url in sorted(quick_links.LEGACY_DEFAULTS)]
    custom = {"label": "Документация", "url": "https://example.com"}
    db.set_setting("quick_links", json.dumps([*preset, custom]))
    assert quick_links.list_links(db) == [custom]
    quick_links.save_editor(db, [custom], [*preset, custom])
    assert quick_links.list_links(db) == [*preset, custom]


def test_telegram_link_tracks_live_configuration_and_old_username_cache(db, monkeypatch):
    env = quick_links.ENV_PATH
    token = "123456:" + "s" * 32
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    monkeypatch.setenv("OWNER_USER_ID", "999")
    monkeypatch.setenv("BOT_USERNAME", "inherited_bot")
    assert quick_links.telegram_link(db) is None
    env.write_text(f"TELEGRAM_BOT_TOKEN={token}\nOWNER_USER_ID=123\nBOT_USERNAME=Example_bot\n")
    assert quick_links.telegram_link(db) == {"label": "Бот в Telegram", "url": "https://t.me/Example_bot"}
    env.write_text(f"TELEGRAM_BOT_TOKEN={token}\nOWNER_USER_ID=123\n")
    assert quick_links.telegram_link(db) is None
    bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(id=123456, username="other_bot")))
    asyncio.run(quick_links.remember_telegram(db, bot, token))
    assert quick_links.telegram_link(db)["url"] == "https://t.me/other_bot"
    env.write_text(f"TELEGRAM_BOT_TOKEN=2{token[1:]}\nOWNER_USER_ID=123\n")
    assert quick_links.telegram_link(db) is None


def test_editor_rejects_stale_state_and_invalid_urls(db):
    panel = SimpleNamespace(db=db)
    safe_link = {"label": "Wiki", "url": "https://example.com/wiki"}
    changed = {"label": "Доска", "url": "https://example.com/board"}

    async def scenario():
        from aiohttp import web as aio
        app = aio.Application()
        app.router.add_post("/api/links", web.Panel.save_links.__get__(panel))
        async with TestClient(TestServer(app)) as client:
            async def save(previous, items):
                return await client.post("/api/links", json={"previous": previous, "links": items})
            assert (await save([], [safe_link])).status == 200
            assert (await save([], [changed])).status == 409
            assert (await save([safe_link], [{"label": "Bad", "url": "https://site.test\\@other.test"}])).status == 400
            assert (await save([safe_link], [changed, changed])).status == 400
            assert quick_links.list_links(db) == [safe_link]

    asyncio.run(scenario())


def test_direct_message_is_handled_without_creating_task(db):
    from tg_inbox.bot import App
    msg = SimpleNamespace(message_thread_id=None, forward_origin=None,
                          text="Закрепи ссылку Справка https://example.org", answer=AsyncMock())
    asyncio.run(App.on_message(SimpleNamespace(db=db), msg))
    msg.answer.assert_awaited_once_with("Закрепил ссылку «Справка».", parse_mode=None)
    assert quick_links.list_links(db) == [{"label": "Справка", "url": "https://example.org"}]
