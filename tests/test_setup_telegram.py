import json
import stat
from io import BytesIO
from urllib.error import HTTPError

import pytest
from dotenv import dotenv_values

from tg_inbox import setup_telegram as telegram

TOKEN = "123456:test-_token_" + "x" * 24
USERNAME = "sample_task_bot"
NONCE = "random-code"
real_api = telegram.api


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for name in ("TELEGRAM_BOT_TOKEN", "OWNER_USER_ID"):
        monkeypatch.delenv(name, raising=False)

    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected network or UI call")

    monkeypatch.setattr(telegram, "api", unexpected)
    monkeypatch.setattr(telegram, "read_token", unexpected)
    monkeypatch.setattr(telegram, "open_chat", lambda url: None)


def update(text, ident=345, chat_type="private", *, chat_id=None, is_bot=False, update_id=12):
    return {
        "update_id": update_id,
        "message": {
            "text": text,
            "from": {"id": ident, "is_bot": is_bot},
            "chat": {"id": ident if chat_id is None else chat_id, "type": chat_type},
        },
    }


def test_connect_only_matching_owner_then_repeat(tmp_path, monkeypatch, capsys):
    env = tmp_path / ".env"
    env.write_text("# Preserve this comment\nWEB_PORT=9551\nTELEGRAM_BOT_TOKEN=\nOWNER_USER_ID=\n")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999999:" + "x" * 32)
    monkeypatch.setenv("OWNER_USER_ID", "999")
    monkeypatch.setenv("BOT_USERNAME", "other_bot")
    seen = []
    monkeypatch.setattr(telegram, "read_token", lambda: TOKEN)
    monkeypatch.setattr(telegram.secrets, "token_urlsafe", lambda n: NONCE)
    monkeypatch.setattr(telegram, "open_chat", lambda url: seen.append(("open", url)))
    polls = iter([
        [
            update("/start wrong", update_id=21),
            update(f"/start {NONCE}", chat_type="group", update_id=23),
            update(f"/start {NONCE}", ident=678, chat_id=345, update_id=27),
            update(f"/start {NONCE}", is_bot=True, update_id=32),
        ],
        [update(f"/start {NONCE}", update_id=33)],
    ])

    def api(token, method, **params):
        assert token == TOKEN
        seen.append((method, params))
        if method == "getMe":
            return {"id": 123456, "is_bot": True, "username": USERNAME}
        if method == "getWebhookInfo":
            return {"url": ""}
        assert method == "getUpdates"
        return next(polls)

    monkeypatch.setattr(telegram, "api", api)
    monkeypatch.setattr(telegram, "ENV_PATH", env)
    assert telegram.main() == 0
    assert [action for action, _ in seen] == ["open", "getMe", "getWebhookInfo", "open", "getUpdates", "getUpdates"]
    assert seen[0][1] == "https://t.me/BotFather"
    assert seen[3][1] == f"https://t.me/{USERNAME}?start={NONCE}"
    assert seen[-1][1]["offset"] == 33
    assert dotenv_values(env) == dict(WEB_PORT="9551", TELEGRAM_BOT_TOKEN=TOKEN, OWNER_USER_ID="345", BOT_USERNAME=USERNAME)
    assert env.read_text().startswith("# Preserve this comment")
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert telegram.main() == 0
    assert len(seen) == 6
    out = capsys.readouterr().out
    assert TOKEN not in out and NONCE not in out


@pytest.mark.parametrize("method,expected", [("getMe", "нет доступного имени"), ("getWebhookInfo", "настроен webhook")])
def test_existing_webhook_or_missing_username_stops(tmp_path, monkeypatch, method, expected):
    env = tmp_path / ".env"
    env.write_text("WEB_PORT=9551\n")
    monkeypatch.setattr(telegram, "read_token", lambda: TOKEN)
    seen = []

    def api(token, command, **params):
        seen.append(command)
        if command == method:
            return {"url": "https://example.org"} if method == "getWebhookInfo" else {"is_bot": True}
        assert command == "getMe"
        return {"id": 123456, "is_bot": True, "username": USERNAME}

    monkeypatch.setattr(telegram, "api", api)
    with pytest.raises(telegram.SetupError, match=expected):
        telegram.setup(env)
    assert seen[-1] == method
    assert env.read_text() == "WEB_PORT=9551\n"


def test_partial_settings_refuse_overwrite(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OWNER_USER_ID=123")
    with pytest.raises(telegram.SetupError, match="уже есть"):
        telegram.setup(env)
    assert env.read_text() == "OWNER_USER_ID=123"


def test_pair_rejects_an_ambiguous_start_update(monkeypatch):
    monkeypatch.setattr(telegram.secrets, "token_urlsafe", lambda n: NONCE)
    monkeypatch.setattr(telegram, "api", lambda *a, **k: [
        update(f"/start {NONCE}", ident=345), update(f"/start {NONCE}", ident=678, update_id=13),
    ])
    with pytest.raises(telegram.SetupError, match="нескольких аккаунтов"):
        telegram.pair_owner(TOKEN, USERNAME)


def test_mismatching_bot_id_refuses_pairing(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    monkeypatch.setattr(telegram, "read_token", lambda: TOKEN)

    def api(token, command):
        assert command == "getMe"
        return {"id": 999999, "is_bot": True, "username": USERNAME}

    monkeypatch.setattr(telegram, "api", api)
    with pytest.raises(telegram.SetupError, match="другого бота"):
        telegram.setup(env)
    assert not env.exists()


def test_write_detects_concurrent_changes(tmp_path):
    env = tmp_path / ".env"
    env.write_text("WEB_PORT=2\n")
    with pytest.raises(telegram.SetupError, match="изменились"):
        telegram.save_config(env, b"WEB_PORT=1\n", TOKEN, 123, USERNAME)
    assert env.read_text() == "WEB_PORT=2\n"
    assert list(tmp_path.iterdir()) == [env]


def test_http_conflict_error_suppresses_secret(monkeypatch):
    class MockOpener:
        def open(self, request, **kwargs):
            assert request.get_method() == "POST"
            assert json.loads(request.data) == {"timeout": 5}
            raise HTTPError(request.full_url, 409, TOKEN, {}, BytesIO())

    monkeypatch.setattr(telegram, "build_opener", lambda *args: MockOpener())
    with pytest.raises(telegram.SetupError, match="другой программе") as exc:
        real_api(TOKEN, "getUpdates", timeout=5)
    assert TOKEN not in str(exc.value)
