"""Local bookmarks shared by the web panel and TaskBot AI."""
import asyncio
import json
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

from aiogram.exceptions import TelegramAPIError
from dotenv import dotenv_values

KEY = "quick_links.custom"
LEGACY_KEY = "quick_links"
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
LIMIT = 100
USERNAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{4,31}")
LEGACY_DEFAULTS = {
    ("BotFather", "tg://resolve?domain=BotFather"),
    ("Мои PR", "https://github.com/pulls?q=is%3Apr+is%3Aopen+author%3A%40me"),
}
COMMAND = re.compile(
    r"(?:пожалуйста[, ]+)?(?P<action>закрепи(?:те|ть)?|открепи(?:те|ть)?|покажи(?:те|ть)?)"
    r"\s+(?:пожалуйста[, ]+)?(?:быстр(?:ую|ые)\s+)?ссыл(?:ку|ки)(?=$|[\s:.!?])",
    re.IGNORECASE,
)
URL = re.compile(r"(?:https?://|tg://)[^\s<>\"«»]+", re.IGNORECASE)


class Conflict(ValueError):
    pass


def clean_url(value):
    if (not value or len(value) > 2048 or "\\" in value
            or any(ch.isspace() or unicodedata.category(ch) == "Cc" for ch in value)):
        raise ValueError("Укажи корректный адрес ссылки.")
    try:
        parts = urlsplit(value)
        if parts.scheme == "tg" and parts.netloc == "resolve" and not parts.path and not parts.fragment:
            if re.fullmatch(r"domain=[A-Za-z][A-Za-z0-9_]{4,31}", parts.query, re.IGNORECASE):
                return value
        if parts.scheme in ("http", "https") and parts.hostname and parts.username is None:
            if "%" not in parts.netloc and parts.port != 0:
                return value
    except ValueError:
        pass
    raise ValueError("Используй ссылку http://, https:// или tg://resolve?domain=имя.")


def clean(items):
    if not isinstance(items, list) or len(items) > LIMIT:
        raise ValueError(f"Можно закрепить до {LIMIT} быстрых ссылок.")
    result = []
    urls = set()
    for row in items:
        if (not isinstance(row, dict) or not isinstance(row.get("label"), str)
                or not isinstance(row.get("url"), str)):
            raise ValueError("Укажи название и адрес ссылки.")
        label, url = row["label"].strip(), row["url"].strip()
        if not label and not url:
            continue
        if not label or len(label) > 60:
            raise ValueError("Укажи название длиной от 1 до 60 символов.")
        url = clean_url(url)
        if url in urls:
            raise ValueError("Такая ссылка уже закреплена.")
        urls.add(url)
        result.append({"label": label, "url": url})
    return result


def list_links(db):
    raw = db.get_setting(KEY)
    legacy = raw is None
    if legacy:
        raw = db.get_setting(LEGACY_KEY)
    try:
        entries = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(entries, list):
        return []
    if not legacy:
        return entries
    result = []
    urls = set()
    for row in entries:
        try:
            for item in clean([row]):
                if (item["label"], item["url"]) not in LEGACY_DEFAULTS and item["url"] not in urls:
                    result.append(item)
                    urls.add(item["url"])
        except ValueError:
            continue
    return result


def write_links(db, items):
    # The caller owns the surrounding transaction, including any chat history entry.
    db.conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (KEY, json.dumps(items, ensure_ascii=False)),
    )


def save_editor(db, previous, items):
    updated = clean(items)
    if not isinstance(previous, list):
        raise ValueError("Обнови панель и открой редактор ссылок заново.")
    with db.conn:
        db.conn.execute("BEGIN IMMEDIATE")
        if list_links(db) != previous:
            raise Conflict("Ссылки изменились. Закрой редактор и открой его заново.")
        write_links(db, updated)


def telegram_link(db):
    env = dotenv_values(ENV_PATH, interpolate=False)
    token = env.get("TELEGRAM_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", "")) or ""
    owner = env.get("OWNER_USER_ID", os.getenv("OWNER_USER_ID", "")) or ""
    bot_id, separator, secret = token.strip().partition(":")
    if not (separator and bot_id.isascii() and bot_id.isdigit() and secret and owner.isascii()
            and owner.isdigit() and int(owner) > 0):
        return None
    username = env.get("BOT_USERNAME", os.getenv("BOT_USERNAME", "")) or ""
    username = username.strip().removeprefix("@")
    if not USERNAME.fullmatch(username):
        username = db.get_setting("telegram.username." + bot_id) or ""
    if USERNAME.fullmatch(username):
        return {"label": "Бот в Telegram", "url": f"https://t.me/{username}"}
    return None


async def remember_telegram(db, bot, token):
    try:
        me = await asyncio.wait_for(bot.me(), timeout=5)
    except (TelegramAPIError, TimeoutError):
        return
    bot_id = token.partition(":")[0]
    if bot_id == str(me.id) and USERNAME.fullmatch(me.username or ""):
        db.set_setting("telegram.username." + bot_id, me.username)


def command(text):
    match = COMMAND.match(text.strip())
    if not match:
        return None
    rest = text.strip()[match.end():].strip(" :")
    action = match["action"].lower()
    if action.startswith("покажи") and rest.strip(" .!?"):
        return None
    return action[:5], rest


def apply(db, action, target):
    items = list_links(db)
    automatic = telegram_link(db)
    if action == "покаж":
        all_links = ([automatic] if automatic else []) + items
        return "\n".join(f'{link["label"]} — {link["url"]}' for link in all_links) or "Быстрых ссылок пока нет."
    if action == "закре":
        addresses = list(URL.finditer(target))
        if len(addresses) != 1:
            return "Укажи одну ссылку. Например, «закрепи ссылку Документация https://example.com»."
        address = addresses[0]
        try:
            url = clean_url(address.group())
            title = " ".join((target[:address.start()] + " " + target[address.end():]).split())
            label = re.sub(r"^(?:как|под названием)\s+", "", title, flags=re.I).strip(" —:-\"'«»")
            label = label or urlsplit(url).hostname
            link, = clean([{"label": label, "url": url}])
            if automatic and automatic["url"].casefold() == url.casefold():
                return "Ссылка на Telegram-бота уже добавлена автоматически."
            updated = [link if item["url"] == url else item for item in items]
            if not any(item["url"] == url for item in items):
                updated.append(link)
            write_links(db, clean(updated))
        except ValueError as error:
            return str(error)
        return f'Закрепил ссылку «{link["label"]}».'
    key = target.strip(" \"'«»")
    if not key:
        return "Укажи название или адрес ссылки, которую нужно открепить."
    matches = [item for item in items if item["url"] == key or item["label"].casefold() == key.casefold()]
    if len(matches) > 1:
        return "У нескольких ссылок одинаковое название. Укажи точный адрес."
    if not matches:
        return "Такой ручной ссылки нет."
    link = matches[0]
    write_links(db, [item for item in items if item != link])
    return f'Открепил ссылку «{link["label"]}».'
