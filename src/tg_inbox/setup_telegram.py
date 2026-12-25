"""Connect a fresh Telegram bot from a local macOS session."""

import fcntl
import getpass
import io
import json
import os
import secrets
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import warnings
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

import certifi
from dotenv import dotenv_values, set_key

from .config import ENV_PATH, TELEGRAM_KEYS, TOKEN_PATTERN, USERNAME_PATTERN, read_env_bytes, telegram_credentials

TOKEN_DIALOG = '''
try
    set answer to display dialog "Создай отдельного бота в @BotFather командой /newbot. Вставь токен сюда." with title "TaskBot · Telegram" default answer "" with hidden answer buttons {"Отмена", "Подключить"} default button "Подключить" cancel button "Отмена"
    return text returned of answer
on error number -128
    return ""
end try
'''


class SetupError(Exception):
    """A setup error safe to show to the user."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api(token, method, **params):
    request = Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(params).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = build_opener(
        ProxyHandler({}),
        HTTPSHandler(context=ssl.create_default_context(cafile=certifi.where())),
        NoRedirect(),
    )
    try:
        with opener.open(request, timeout=7 + params.get("timeout", 0)) as response:
            data = json.loads(response.read())
    except HTTPError as exc:
        if exc.code in (401, 404):
            raise SetupError("Telegram не принял токен. Проверь токен нового бота в @BotFather.") from None
        if exc.code == 409:
            raise SetupError("Бот уже подключён к другой программе. Создай отдельного бота в @BotFather.") from None
        raise SetupError("Telegram временно отклонил запрос. Повтори подключение позже.") from None
    except (URLError, OSError, ValueError):
        raise SetupError("Telegram не ответил. Проверь интернет и повтори подключение.") from None
    if not isinstance(data, dict) or data.get("ok") is not True or "result" not in data:
        raise SetupError("Telegram не подтвердил запрос. Проверь токен и повтори подключение.")
    return data["result"]


def read_token():
    if sys.platform == "darwin":
        try:
            dialog = subprocess.run(
                ["/usr/bin/osascript", "-e", TOKEN_DIALOG],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True,
            )
            return dialog.stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            pass
    if not sys.stdin.isatty():
        raise SetupError("Открой локальный терминал и повтори подключение для скрытого ввода токена.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass("Вставь токен нового бота из @BotFather и нажми Enter. ").strip()
    except (EOFError, getpass.GetPassWarning):
        raise SetupError("Не удалось включить скрытый ввод. Повтори подключение в локальном терминале.") from None


def open_chat(url):
    try:
        subprocess.run(["/usr/bin/open", url], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        raise SetupError("Не удалось открыть Telegram. Проверь, что браузер и Telegram доступны, и повтори подключение.") from None


def owner_from_update(update, expected):
    message = update.get("message") if isinstance(update, dict) else None
    if not isinstance(message, dict) or "forward_origin" in message or "via_bot" in message:
        return None
    sender = message.get("from")
    chat = message.get("chat")
    if not isinstance(sender, dict) or not isinstance(chat, dict):
        return None
    user_id = sender.get("id")
    chat_id = chat.get("id")
    if (
        message.get("text") == expected
        and chat.get("type") == "private"
        and type(user_id) is int and user_id > 0
        and type(chat_id) is int and chat_id == user_id
        and sender.get("is_bot") is False
    ):
        return user_id
    return None


def pair_owner(token, username, *, wait_seconds=180):
    nonce = secrets.token_urlsafe(24)
    open_chat(f"https://t.me/{username}?start={nonce}")
    print("В открывшемся личном чате нажми Start (Запустить).", flush=True)
    deadline = time.monotonic() + wait_seconds
    params = {"allowed_updates": ["message"]}
    while (remaining := int(deadline - time.monotonic())) > 0:
        updates = api(token, "getUpdates", timeout=min(8, remaining), **params)
        if not isinstance(updates, list) or any(
            not isinstance(update, dict) or type(update.get("update_id")) is not int for update in updates
        ):
            raise SetupError("Telegram не вернул список сообщений. Повтори подключение.")
        owners = {owner_from_update(update, f"/start {nonce}") for update in updates} - {None}
        if len(owners) > 1:
            raise SetupError("Подтверждение пришло от нескольких аккаунтов. Повтори подключение по новой ссылке.")
        if owners:
            return owners.pop()
        if updates:
            params["offset"] = max(update["update_id"] for update in updates) + 1
    raise SetupError("Подтверждение не пришло. Повтори подключение и нажми Start по новой ссылке.")


def env_content(path):
    if path.is_symlink():
        raise SetupError("Файл .env является ссылкой. Настрой Telegram в исходном файле вручную.")
    return read_env_bytes(path)


def save_config(path, original, token, owner_id, username):
    fd, temp_path = tempfile.mkstemp(prefix=".env.telegram-", dir=path.parent)
    staging = Path(temp_path)
    try:
        with os.fdopen(fd, "wb") as temporary:
            temporary.write(original)
        for name, value in (
            ("TELEGRAM_BOT_TOKEN", token), ("OWNER_USER_ID", str(owner_id)), ("BOT_USERNAME", username),
        ):
            set_key(staging, name, value)
        staging.chmod(0o600)
        if env_content(path) != original:
            raise SetupError("Настройки .env изменились во время подключения. Повтори команду.")
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def setup(path):
    lock = path.with_name(".env.telegram.lock")
    fd = os.open(lock, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "w") as lock_file:
        if not stat.S_ISREG(os.fstat(lock_file.fileno()).st_mode):
            raise SetupError("Проверь файл блокировки подключения Telegram в папке TaskBot.")
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SetupError("Подключение Telegram уже запущено в другом окне.") from None
        original = env_content(path)
        values = dotenv_values(stream=io.StringIO(original.decode()), interpolate=False)
        token, _ = telegram_credentials(values)
        if token:
            print("Telegram уже настроен.")
            return
        if any((values.get(key) or "").strip() for key in TELEGRAM_KEYS):
            raise SetupError("В .env уже есть параметры Telegram. Проверь их перед повторным подключением.")
        open_chat("https://t.me/BotFather")
        print("В @BotFather отправь /newbot и скопируй токен нового бота.", flush=True)
        token = read_token()
        if not token:
            raise SetupError("Подключение отменено.")
        if not TOKEN_PATTERN.fullmatch(token):
            raise SetupError("Формат токена не подходит. Скопируй токен нового бота из @BotFather целиком.")
        bot = api(token, "getMe")
        username = bot.get("username") if isinstance(bot, dict) and bot.get("is_bot") is True else None
        if not isinstance(username, str) or not USERNAME_PATTERN.fullmatch(username):
            raise SetupError("У бота нет доступного имени. Заверши создание бота в @BotFather и повтори подключение.")
        if type(bot.get("id")) is not int or str(bot["id"]) != token.partition(":")[0]:
            raise SetupError("Telegram вернул данные другого бота. Проверь токен и повтори подключение.")
        webhook = api(token, "getWebhookInfo")
        if not isinstance(webhook, dict) or webhook.get("url") != "":
            raise SetupError("У этого бота настроен webhook. Создай отдельного бота для TaskBot.")
        owner_id = pair_owner(token, username)
        save_config(path, original, token, owner_id, username)
        print("Telegram подключён. Теперь можно запустить службу Telegram в TaskBot.")


def main():
    try:
        setup(ENV_PATH)
    except SetupError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print("Не удалось сохранить подключение. Проверь доступ к папке TaskBot и формат .env.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Подключение отменено.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
