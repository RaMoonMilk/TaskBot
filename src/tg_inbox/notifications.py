"""Persistent TaskBot inbox, independent of external notification channels."""
import asyncio
import json
import logging
from pathlib import Path
import shlex
import shutil
import time

from aiohttp import web

log = logging.getLogger(__name__)
TOPIC_KEY = "ping_thread"
CHANNELS = "ping.channels"


def channels(db):
    raw = db.get_setting(CHANNELS)
    if raw:
        return json.loads(raw)
    telegram = bool(db.get_setting(TOPIC_KEY))
    return {"macos": not telegram, "telegram": telegram}


def unread(db):
    return [dict(row) for row in db.conn.execute(
        "SELECT id,message,url,created_at,error FROM notifications WHERE read_at IS NULL ORDER BY id DESC"
    )]


def record(db, watch, key, message, url, *, feedback=False):
    """Consume one-shot watches and claim delivery before any external I/O."""
    now = int(time.time())
    with db.conn:
        db.conn.execute("BEGIN IMMEDIATE")
        if not db.conn.execute("SELECT 1 FROM ping_watches WHERE id=? AND status='pending'",
                               (watch["id"],)).fetchone():
            return None
        if not feedback:
            db.conn.execute("UPDATE ping_watches SET status='sent' WHERE id=?", (watch["id"],))
        # A repeated plain-text ping can be intentional later. PR events include the head SHA.
        if key.startswith("text:") and db.conn.execute(
            "SELECT 1 FROM notifications WHERE event_key=? AND (read_at IS NULL OR created_at>?)",
            (key, now - 3600),
        ).fetchone():
            return None
        if not key.startswith("text:") and db.conn.execute(
            "SELECT 1 FROM notifications WHERE event_key=?", (key,)
        ).fetchone():
            return None
        return db.conn.execute(
            "INSERT INTO notifications(event_key,message,url,created_at) VALUES(?,?,?,?)",
            (key, message, url, now),
        ).lastrowid


async def banner(message, group):
    binary = shutil.which("terminal-notifier", path="/opt/homebrew/bin:/usr/local/bin")
    if not binary:
        raise RuntimeError("Для баннеров macOS нужен terminal-notifier.")
    args = ["-activate", "com.googlecode.iterm2"]
    launcher = Path(__file__).resolve().parents[2] / "bin/taskbot-terminal"
    if launcher.is_file():
        args = ["-execute", shlex.quote(str(launcher)) + " --iterm"]
    proc = await asyncio.create_subprocess_exec(
        binary, "-title", "TaskBot", "-group", "taskbot-" + str(group),
        "-message", " ".join(message.split())[:240], *args,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        code = await asyncio.wait_for(proc.wait(), 10)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    if code:
        raise RuntimeError("macOS не приняла уведомление.")


def claim_retry(db, key):
    with db.conn:
        return db.conn.execute(
            "UPDATE notifications SET retry_telegram=0 WHERE event_key=? AND retry_telegram=1 "
            "AND read_at IS NULL RETURNING id,error", (key,)
        ).fetchone()


async def deliver(db, bot, cfg, ident, message, telegram_text, *, feedback=False, retry=None):
    selected = channels(db)
    errors = []
    if retry and "macOS" in retry["error"]:
        errors.append("Не удалось отправить баннер macOS")
    if selected["macos"] and not retry:
        try:
            await banner(message, ident)
        except Exception:
            log.exception("macOS notification #%s", ident)
            errors.append("Не удалось отправить баннер macOS")
    failure = None
    if selected["telegram"]:
        try:
            thread = db.get_setting(TOPIC_KEY)
            if not thread:
                raise RuntimeError("Не настроен топик Telegram")
            await bot.send_message(cfg.owner_id, telegram_text, message_thread_id=int(thread))
        except Exception as exc:
            failure = exc
            log.exception("Telegram notification #%s", ident)
            errors.append("Не удалось отправить в Telegram")
    with db.conn:
        db.conn.execute("UPDATE notifications SET error=?,retry_telegram=? WHERE id=?",
                        (" · ".join(errors), int(feedback and failure is not None), ident))
    if feedback and failure:
        raise failure


async def handle(db, request):
    try:
        data = await request.json()
        action = data.get("action")
        if action == "channels":
            options = {k: data[k] for k in ("macos", "telegram")}
            if not all(type(v) is bool for v in options.values()):
                raise ValueError
            if options["telegram"] and not db.get_setting(TOPIC_KEY):
                raise RuntimeError("Сначала настрой топик Telegram через taskbot ping topic.")
            db.set_setting(CHANNELS, json.dumps(options))
        elif action == "read":
            ids = data["ids"]
            if not isinstance(ids, list) or any(type(i) is not int for i in ids):
                raise ValueError
            with db.conn:
                db.conn.executemany("UPDATE notifications SET read_at=unixepoch() WHERE id=? AND read_at IS NULL",
                                    [(i,) for i in ids])
        elif action == "test":
            await banner("Уведомления TaskBot · нажми, чтобы открыть панель в iTerm2.", "test")
        elif action == "cancel" and type(data.get("id")) is int:
            with db.conn:
                if db.conn.execute("UPDATE ping_watches SET status='cancelled' WHERE id=? AND status='pending'",
                                   (data["id"],)).rowcount:
                    db.conn.execute("DELETE FROM settings WHERE key=?", (f"ping.feedback.{data['id']}",))
        else:
            raise ValueError
    except (ValueError, AttributeError, KeyError, TypeError, OverflowError):
        return web.json_response({"error": "Проверь параметры уведомлений."}, status=400)
    except (OSError, RuntimeError, TimeoutError) as exc:
        return web.json_response({"error": str(exc) or "Нет ответа от macOS."}, status=400)
    return web.json_response({"ok": True})
