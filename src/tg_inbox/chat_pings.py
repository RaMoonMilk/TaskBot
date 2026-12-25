"""Resolve chat requests against the current project's PRs before changing the queue."""
import re

from . import links, ping


def obj(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


SCHEMA = {"type": "array", "items": obj(
    action={"type": "string", "enum": ["watch", "now", "list", "cancel"]},
    message={"type": "string"},
    watch_id={"type": ["integer", "null"]},
    conditions={"type": "array", "items": obj(
        kind={"type": "string", "enum": list(ping.CONDITION_LABELS)},
        target={"type": "string"},
    )},
)}

INSTRUCTIONS = """
Для управления пингами используй pings, не создавай вместо пинга задачу. Обычно pings=[].
Только по явному поручению в последнем сообщении. Вопрос о возможностях, цитаты, скриншоты,
примеры, запрет уведомлений и обсуждение реализации не являются просьбой поставить пинг.
watch — ожидание PR. kind: merged (мерж), approved (апрув), ci (обычный CI), full (Full Tests),
feedback (новые комментарии и запросы правок, отдельно для каждого PR). В одном watch все условия
должны выполниться вместе. Разные этапы, например апрув и последующий мерж — разные watch.
target: для всех PR задачи ровно task:61 (подставь номер), для отдельного PR ссылка из сообщения,
repo#123 или номер цифрами. Если указали только номер PR, передай номер без имени репо.
При неоднозначности уточни, не выбирай первый. Для одной задачи с несколькими PR без указания
«все» уточни выбор. Для «когда смержат все PR задачи» нужен один watch с merged и task:номер.
now — только явно попросили отправить пинг прямо сейчас, без ожиданий. list — показать активные.
cancel — отменить по явно указанному номеру пинга в watch_id. Иначе watch_id=null.
conditions=[] для now, list, cancel. message — краткий текст уведомления или пустая строка.
Другие события и таймеры пока не поддерживаются, не заменяй их на now или задачу.
Не выдумывай результат операции или номер пинга. Даже если pings заполнен, reply не пустой.
"""

REQUEST = re.compile(r"пинг|уведом|сообщи|напомни|оповести|оповещ|отслеживай|следи|дай знать|маякни|"
                     r"скажи.{0,20}когда|ожидани|дождись|жди\b|мониторь|notify|watch\b|alert\b", re.I)
NEGATIVE = re.compile(r"без пинг|никаких пинг|пинг\w*.{0,32}не (?:было|надо|нужно|став|отправ)|"
                      r"\bне\s+(?:надо\s+|нужно\s+)?(?:\w+\s+){0,2}(?:пинг|уведом|сообщ|отправ|став|следи|отслеж|отмен)", re.I)


def catalog(db, project, prs):
    urls = {p["url"]: [] for p in prs}
    for task in db.all_tasks():
        if task["project"] != project:
            continue
        for item in links.build_links(task, db.task_prs(task["id"]), {}, "", prs):
            if item.get("state") == "OPEN" or item["url"] in urls:
                if ping.PR_URL.fullmatch(item["url"]):
                    urls.setdefault(item["url"], []).append(task["id"])
    return urls


def active(db, project, urls):
    projects = {}
    for row in db.conn.execute(
        "SELECT p.watch_id, t.project FROM chat_pings p JOIN chat_turns t ON t.id=p.turn_id"
    ):
        projects.setdefault(row["watch_id"], set()).add(row["project"])
    return [
        watch for watch in ping.active_watches(db)
        if project in projects.get(watch["id"], ()) or (
            watch["id"] not in projects and watch["conditions"]
            and all(condition["url"] in urls for condition in watch["conditions"])
        )
    ]


def label(url):
    return url.split("/")[-3] + "#" + url.split("/")[-1]


def resolve(target, urls, text):
    if target.startswith("task:") and target[5:].isdigit():
        ident = int(target[5:])
        matches = [url for url, ids in urls.items() if ident in ids]
        if not matches:
            raise ValueError(f"У задачи №{ident} нет известных открытых PR. Пришли ссылку.")
        if len(matches) > 1 and not re.search(r"\b(все|всех|всем|всеми|оба|обоих|обе|обеих|all)\b", text, re.I):
            raise ValueError("Какой PR отслеживать? " + ", ".join(map(label, matches)) + " или все?")
        return matches
    if ping.PR_URL.fullmatch(target) and (target in urls or target in ping.PR_URL.findall(text)):
        if set(target.split("/")[3:5]) & {".", ".."}:
            raise ValueError("Проверь ссылку на PR.")
        return [target]
    matches = [url for url in urls if target.casefold() == label(url).casefold()
               or target.lstrip("#") == url.split("/")[-1]]
    if len(matches) != 1:
        raise ValueError("Уточни репозиторий и номер PR или пришли полную ссылку.")
    return matches


async def check_workflow(cfg, url, workflow):
    repo = url.removeprefix("https://github.com/").split("/pull/")[0]
    try:
        result = await ping.github(cfg.gh_bin, "api",
                                   f"repos/{repo}/actions/workflows/{workflow}")
    except (RuntimeError, TimeoutError, OSError) as exc:
        raise ValueError(f"Не удалось проверить {workflow} в {repo}. Проверь доступ и название проверки.") from exc
    if result.get("state") != "active":
        raise ValueError(f"В {repo} проверка {workflow} выключена.")


async def prepare(cfg, commands, text, urls, watches):
    if not isinstance(commands, list) or len(commands) > 10:
        raise ValueError("Можно задать до 10 пингов за раз.")
    result = []
    checked = set()
    for command in commands:
        action = command["action"]
        ident = command["watch_id"]
        if action == "list":
            result.append(("list", None, None, None))
            continue
        if NEGATIVE.search(text):
            raise ValueError("Ожидания не изменены. Уточни, что нужно сделать.")
        if action == "cancel":
            if not (type(ident) is int and re.search(r"отмен|сними|убери|удали|отключ|cancel", text, re.I)
                    and re.search(rf"(?<!\d){ident}(?!\d)", text)
                    and any(w["id"] == ident for w in watches)):
                raise ValueError("Укажи номер активного пинга этого проекта для отмены.")
            result.append(("cancel", ident, None, None))
            continue
        if action not in ("now", "watch") or not REQUEST.search(text):
            raise ValueError("Уточни, какое уведомление нужно.")
        items = command["conditions"]
        message = command["message"].strip()
        if action == "now":
            if not message:
                raise ValueError("Укажи текст уведомления.")
            if items or not re.search(r"сейчас|немедленно|сразу|тестов|пробн|\bnow\b", text, re.I) or re.search(
                    r"когда|через|после|завтра|как только|если", text, re.I):
                raise ValueError("Для немедленного пинга напиши «отправь пинг сейчас».")
        elif not items:
            raise ValueError("Укажи PR и событие для ожидания.")
        pairs = {(item["kind"], url) for item in items for url in resolve(item["target"], urls, text)}
        for kind, url in pairs:
            if kind == "merged" and any(k != kind and target == url for k, target in pairs):
                raise ValueError("Мерж и проверки открытого PR нужно отслеживать отдельно.")
        if len(pairs) > 10:
            raise ValueError("Максимум 10 условий для одного пинга.")
        for kind, url in pairs:
            workflow = ping.WORKFLOWS.get(kind)
            key = (url.split("/pull/")[0], workflow)
            if workflow and key not in checked:
                await check_workflow(cfg, url, workflow)
                checked.add(key)
        if not message:
            message = ", ".join(
                f"{label(url)} · {ping.CONDITION_LABELS[kind]}" for kind, url in sorted(pairs))
        if len(message) > 500:
            raise ValueError("Сократи текст уведомления до 500 символов.")
        try:
            conditions, baseline = await ping.prepare(cfg, list(pairs))
        except (RuntimeError, OSError, TimeoutError) as exc:
            raise ValueError("Не удалось проверить обсуждение PR. Попробуй позже.") from exc
        result.append((action, message, conditions, baseline))
    return result


def apply(db, prepared, project, urls):
    lines, changes = [], {}
    for action, value, conditions, baseline in prepared:
        if action == "list":
            current = active(db, project, urls)
            lines.append("Активные пинги проекта" if current else "В этом проекте нет активных пингов.")
            for w in current:
                details = ", ".join(c["label"] + " " + label(c["url"]) for c in w["conditions"])
                lines.append(f"#{w['id']} · {w['message']}" + (f" · {details}" if details else ""))
            continue
        if action == "cancel":
            ident = value
            if not db.conn.execute("UPDATE ping_watches SET status='cancelled' WHERE id=? AND status='pending'",
                                   (ident,)).rowcount:
                raise ValueError(f"Пинг #{ident} уже не активен.")
            db.conn.execute("DELETE FROM settings WHERE key=?", (f"ping.feedback.{ident}",))
            lines.append(f"Пинг #{ident} отменён.")
        else:
            ident, new = ping.enqueue(db, value, conditions, baseline)
            details = ", ".join(f"{label(url)} · {ping.CONDITION_LABELS[k]}" for k, url in conditions)
            status = "поставлен" if new else "уже в очереди"
            lines.append(f"Пинг #{ident} {status}. " + (details or value))
        changes[ident] = action
    return "\n".join(lines), [{"id": k, "action": v} for k, v in changes.items()]
