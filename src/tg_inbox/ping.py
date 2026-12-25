"""Persistent PR watches delivered to the owner's dedicated Telegram thread."""

import argparse
import asyncio
import html
import json
import logging
import re

from aiogram import Bot

from . import notifications
from .config import Config, load
from .db import DB

TOPIC = "Пинги"
TOPIC_KEY = notifications.TOPIC_KEY
PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/[1-9][0-9]*", re.ASCII)
WORKFLOWS = {"ci": "ci.yml", "full": "full-tests.yml"}
log = logging.getLogger(__name__)
CONDITION_LABELS = {
    "approved": "Апрув", "ci": "Обычный CI", "full": "Полный CI", "merged": "Мерж",
    "feedback": "Комментарии и запросы правок",
}


def active_watches(db: DB) -> list[dict]:
    rows = db.conn.execute(
        "SELECT id, message, conditions FROM ping_watches WHERE status = 'pending' ORDER BY id"
    )
    return [
        {
            "id": row["id"],
            "message": row["message"],
            "conditions": [
                {"label": CONDITION_LABELS[kind], "url": url, "pr": url.removeprefix("https://github.com/")}
                for kind, url in json.loads(row["conditions"])
            ],
        }
        for row in rows
    ]


def watch_text(watch: dict) -> str:
    title = f"<b>#{watch['id']}</b> {html.escape(watch['message'])}"
    conditions = [
        f'<a href="{html.escape(item["url"])}">{html.escape(item["label"] + " · " + item["pr"])}</a>'
        for item in watch["conditions"]
    ]
    return "\n".join([title, *(conditions or ["В очереди на отправку"])])


async def github(binary: str, *args: str):
    proc = await asyncio.create_subprocess_exec(
        binary, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=45)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.communicate()
        raise
    if proc.returncode:
        raise RuntimeError(err.decode(errors="replace").strip())
    return json.loads(out)


async def pr_state(binary: str, url: str) -> dict:
    return await github(binary, "pr", "view", url, "--json", "state,reviewDecision,headRefOid,isDraft")


async def feedback_snapshot(binary: str, url: str) -> tuple[bool, dict[str, str]]:
    """Идентификаторы комментариев привязаны к типу события, а не к SHA ветки."""
    repo, number = url.removeprefix("https://github.com/").split("/pull/")
    pr = f"repos/{repo}/pulls/{number}"
    info = await github(binary, "api", pr)
    sources = {
        "issuecomment-": f"repos/{repo}/issues/{number}/comments",
        "discussion_r": f"{pr}/comments",
        "pullrequestreview-": f"{pr}/reviews",
    }
    pages = await asyncio.gather(*(
        github(binary, "api", "--paginate", "--slurp", f"{path}?per_page=100")
        for path in sources.values()
    ))
    events = {}
    for anchor, groups in zip(sources, pages):
        for page in groups:
            for item in page:
                author = item.get("user") or {}
                if author.get("type") != "User" or author["login"] == info["user"]["login"]:
                    continue
                action = "оставил комментарий"
                if anchor == "pullrequestreview-":
                    if item["state"] == "CHANGES_REQUESTED":
                        action = "запросил правки"
                    elif item["state"] == "PENDING" or not (item.get("body") or "").strip():
                        continue
                events[f"{anchor}{int(item['id'])}"] = f"{author['login']} {action}"
    return info["state"] == "open", events


async def poll_feedback(bot: Bot, cfg: Config, db: DB, watch, url: str) -> None:
    key = f"ping.feedback.{watch['id']}"
    seen = set(json.loads(db.get_setting(key)))
    is_open, events = await feedback_snapshot(cfg.gh_bin, url)
    for anchor, description in events.items():
        if anchor in seen:
            continue
        if not db.conn.execute(
            "SELECT 1 FROM ping_watches WHERE id = ? AND status = 'pending'", (watch["id"],)
        ).fetchone():
            return
        link = f"{url}#{anchor}"
        message = f"{watch['message']}\n{description}"
        ident = notifications.record(db, watch, "feedback:" + link, message, link, feedback=True)
        retry = notifications.claim_retry(db, "feedback:" + link) if ident is None else None
        if retry:
            ident = retry["id"]
        if ident is not None:
            text = f"🔔 {html.escape(message)}\n{link}"
            await notifications.deliver(db, bot, cfg, ident, message, text, feedback=not retry, retry=retry)
        seen.add(anchor)
        db.set_setting(key, json.dumps(sorted(seen)))
    if not is_open:
        with db.conn:
            db.conn.execute("UPDATE ping_watches SET status='sent' WHERE id=? AND status='pending'", (watch["id"],))
            db.conn.execute("DELETE FROM settings WHERE key=?", (key,))


async def workflow_passed(binary: str, url: str, sha: str, condition: str) -> bool:
    repo, number = url.removeprefix("https://github.com/").split("/pull/")
    data = await github(
        binary, "api", "--method", "GET", f"repos/{repo}/actions/workflows/{WORKFLOWS[condition]}/runs",
        "-f", f"head_sha={sha}", "-f", "event=pull_request", "-F", "per_page=100",
    )
    runs = data["workflow_runs"]
    if data["total_count"] > len(runs):
        return False
    for run in sorted(runs, key=lambda item: (item["created_at"], item["id"]), reverse=True):
        if run["head_sha"] != sha or not any(str(pr["number"]) == number for pr in run["pull_requests"]):
            continue
        if run["status"] != "completed":
            return False
        if condition == "full" and run["conclusion"] == "skipped":
            continue
        return run["conclusion"] == "success"
    return False


async def watch_status(binary: str, conditions: list[list[str]], states=None) -> str:
    if states is None:
        states = {}
    for condition, url in conditions:
        if url not in states:
            states[url] = await pr_state(binary, url)
        # Даже если первая проверка ещё ждёт, другой PR может уже закрыть всё ожидание.
        status = states[url]["state"]
        if status == "CLOSED" or (status == "MERGED" and condition != "merged"):
            return "cancelled"

    for condition, url in conditions:
        state = states[url]
        if condition == "merged":
            if state["state"] != "MERGED":
                return "pending"
            continue
        if state["state"] != "OPEN" or state["isDraft"]:
            return "pending"
        if condition == "approved":
            if state["reviewDecision"] != "APPROVED":
                return "pending"
        elif not await workflow_passed(binary, url, state["headRefOid"], condition):
            return "pending"
    # Проверки могут выполняться параллельно с пушем или изменением ревью.
    for url, state in states.items():
        if await pr_state(binary, url) != state:
            return "pending"
    return "ready"


async def ready(binary: str, conditions: list[list[str]]) -> bool:
    return await watch_status(binary, conditions) == "ready"


async def ensure_topic(bot: Bot, cfg: Config, db: DB) -> int:
    existing = db.get_setting(TOPIC_KEY)
    if existing is not None:
        return int(existing)
    topic = await bot.create_forum_topic(cfg.owner_id, TOPIC)
    db.set_setting(TOPIC_KEY, str(topic.message_thread_id))
    return topic.message_thread_id


async def poll(bot: Bot, cfg: Config, db: DB) -> None:
    pending = db.conn.execute(
        "SELECT id, message, conditions FROM ping_watches WHERE status = 'pending' ORDER BY id"
    ).fetchall()
    for watch in pending:
        try:
            conditions = json.loads(watch["conditions"])
            if conditions and conditions[0][0] == "feedback":
                await poll_feedback(bot, cfg, db, watch, conditions[0][1])
                continue
            states = {}
            status = await watch_status(cfg.gh_bin, conditions, states)
            if status == "cancelled":
                with db.conn:
                    db.conn.execute(
                        "UPDATE ping_watches SET status='cancelled' WHERE id=? AND status='pending'",
                        (watch["id"],),
                    )
                log.info("Ожидание #%s снято после закрытия PR", watch["id"])
                continue
            if status == "pending":
                continue
            message = watch["message"]
            urls = list(states)
            if conditions:
                key = "pr:" + json.dumps(sorted(set(
                    (kind, url, states[url]["headRefOid"]) for kind, url in conditions
                )))
            else:
                key = "text:" + " ".join(message.split())
            ident = notifications.record(db, watch, key, message, urls[0] if urls else "")
            if ident is not None:
                missing = [url for url in urls if url not in message]
                text = "🔔 " + html.escape(message)
                if missing:
                    text += "\n\n" + "\n".join(missing)
                await notifications.deliver(db, bot, cfg, ident, message, text)
        except Exception:
            log.exception("Не удалось обработать ожидание #%s", watch["id"])


async def ping_loop(bot: Bot, cfg: Config, db: DB) -> None:
    while True:
        await poll(bot, cfg, db)
        await asyncio.sleep(60)


async def prepare(cfg, conditions):
    if len(conditions) > 10:
        raise ValueError("Максимум 10 условий для одного пинга.")
    for kind, url in conditions:
        if kind not in CONDITION_LABELS or not PR_URL.fullmatch(url) or len(url) > 250:
            raise ValueError("Проверь тип ожидания и ссылку на PR.")
    conditions = [list(pair) for pair in sorted(set(map(tuple, conditions)))]
    baseline = None
    if any(kind == "feedback" for kind, _ in conditions):
        if len(conditions) != 1:
            raise ValueError("Для комментариев укажи один PR без других условий.")
        is_open, baseline = await feedback_snapshot(cfg.gh_bin, conditions[0][1])
        if not is_open:
            raise ValueError("PR уже закрыт.")
    return conditions, baseline


def enqueue(db, message, conditions, baseline):
    """Caller owns the write transaction, including any chat history changes."""
    for row in db.conn.execute("SELECT * FROM ping_watches WHERE status='pending'"):
        if sorted(json.loads(row["conditions"])) == conditions and (
            conditions or row["message"].strip() == message.strip()
        ):
            return row["id"], False
    ident = db.conn.execute(
        "INSERT INTO ping_watches(message, conditions) VALUES (?, ?)", (message, json.dumps(conditions))
    ).lastrowid
    if baseline is not None:
        db.conn.execute("INSERT INTO settings(key, value) VALUES (?, ?)",
                        (f"ping.feedback.{ident}", json.dumps(sorted(baseline))))
    return ident, True


def main() -> None:
    parser = argparse.ArgumentParser(prog="taskbot ping")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("topic", help="Создать отдельный тред «Пинги»")
    add = commands.add_parser("add", help="Добавить ожидание или отправить пинг без условий")
    add.add_argument("message")
    add.add_argument(
        "conditions", nargs="*", metavar="УСЛОВИЕ=URL",
        help="approved, ci, full, merged проверяются вместе. Отдельно feedback=URL следит за обсуждением до закрытия PR.",
    )
    commands.add_parser("list", help="Открытые ожидания")
    cancel = commands.add_parser("cancel", help="Отменить ожидание")
    cancel.add_argument("id", type=int)
    args = parser.parse_args()
    cfg = load()
    db = DB(cfg.data_dir / "tg-inbox.db")
    if args.command == "topic":
        async def create() -> int:
            async with Bot(cfg.token) as bot:
                return await ensure_topic(bot, cfg, db)

        print(f"{TOPIC} · {asyncio.run(create())}")
    elif args.command == "add":
        if not args.message.strip() or len(args.message) > 500 or len(args.conditions) > 10:
            parser.error("Укажи текст до 500 символов и до 10 условий.")
        conditions = []
        for item in args.conditions:
            condition, _, url = item.partition("=")
            if condition not in CONDITION_LABELS or not PR_URL.fullmatch(url) or len(url) > 250:
                parser.error(f"Неверное условие: {item}")
            conditions.append([condition, url])
        try:
            conditions, baseline = asyncio.run(prepare(cfg, conditions))
        except ValueError as exc:
            parser.error(str(exc))
        with db.conn:
            db.conn.execute("BEGIN IMMEDIATE")
            ident, new = enqueue(db, args.message, conditions, baseline)
        print(f"Пинг #{ident} " + ("поставлен в очередь." if new else "уже в очереди."))
    elif args.command == "list":
        for row in db.conn.execute("SELECT * FROM ping_watches WHERE status = 'pending' ORDER BY id"):
            print(f"#{row['id']} {row['message']} {row['conditions']}")
    else:
        with db.conn:
            cursor = db.conn.execute(
                "UPDATE ping_watches SET status = 'cancelled' WHERE id = ? AND status = 'pending'", (args.id,)
            )
            if cursor.rowcount:
                db.conn.execute("DELETE FROM settings WHERE key=?", (f"ping.feedback.{args.id}",))
        print(f"Пинг #{args.id} отменён." if cursor.rowcount else f"Нет открытого пинга #{args.id}.")


if __name__ == "__main__":
    main()
