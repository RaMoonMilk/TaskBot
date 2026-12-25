"""Task-local instructions. Never install skills into the user's Codex home."""
import shlex

from .instance import INSTANCE, ROOT

from aiohttp import web

from . import auto_profile
from .auto_profile import SKILLS, TEMPLATES

ROUTES = {
    "root-first": "ошибка, непонятная причина или сложное изменение",
    "full-loop": "реализация от требований до повторной проверки",
    "finish-task": "многошаговая работа и подтверждение результата",
    "review": "ревью или проверка итоговых правок",
    "taskbot-ping": "только явная просьба об ожидании или уведомлении",
}
HEADER = (
    "\n\nTaskBot Auto включён для этой задачи. Эта редакция заменяет прежние инструкции Auto. "
    "Сначала прочитай применимые AGENTS.md и указанные там правила и навыки проекта. "
    "Для каждого нужного этапа прочитай выбранный ниже файл и следуй ему в пределах его назначения. "
    "Учитывай специальные навыки, назначенные правилами проекта, без дублирования. "
    "Для вопроса достаточно проверенного ответа. "
    "Соблюдай запрос пользователя, правила согласования, ограничения режима и проекта. "
    "Auto не разрешает мерж PR, релиз, публикацию, деплой, отправку сообщений или расширение доступа.\n"
)


def render(paths):
    return HEADER + "\n".join(f"- {key} ({ROUTES[key]}) — {paths[key]}" for key in SKILLS) + PING


PING = ""
if INSTANCE:
    PING = "\nДля taskbot ping используй только бинарник этой установки " + shlex.quote(str(ROOT / "bin/taskbot"))


PROMPT = render({name: TEMPLATES / (name + ".md") for name in SKILLS})


def instructions(panel, task, cwd, root):
    if not task["auto_enabled"]:
        return ""
    key = auto_profile.digest([task["project"], str(root)])
    selected = auto_profile.sources(panel, root, key, cwd)
    return render({name: item["file"] for name, item in selected.items()}) + auto_profile.notes(panel, key, selected)


def resume_prompt(task, rules=PROMPT, *, changed=False):
    if not task["auto_pending"] and not changed:
        return ""
    mode = rules if task["auto_enabled"] else (
        "TaskBot Auto выключен. Больше не применяй дополнительные этапы TaskBot Auto из истории. "
        "Сохрани инструкции проекта и пользователя."
    )
    return ("Обновление настроек сессии. Только подтверди смену режима. Не запускай задачу повторно, "
            "ничего не меняй и жди следующего запроса.\n" + mode)


def source_changed(db, task, rules, terminal):
    if not rules:
        return False
    previous = db.get_setting(f"auto-rules.{terminal}.{task['id']}")
    if previous is None:
        return rules != PROMPT
    return previous != auto_profile.digest(rules)


def applied(db, task, rules=None, terminal=None):
    if rules is not None and (rules or task["auto_pending"]):
        db.set_setting(f"auto-rules.{terminal}.{task['id']}", auto_profile.digest(rules))
    if task["auto_pending"]:
        with db.conn:
            db.conn.execute("UPDATE tasks SET auto_pending=0 WHERE id=? AND auto_enabled=?",
                            (task["id"], task["auto_enabled"]))


def install(app, panel):
    async def update(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or set(body) != {"enabled"} or type(body["enabled"]) is not bool:
            return web.json_response({"error": "Передай состояние Auto."}, status=400)
        enabled = body["enabled"]
        with panel.db.conn as conn:
            row = conn.execute(
                "UPDATE tasks SET auto_pending=CASE WHEN auto_enabled=? THEN auto_pending ELSE 1 END, "
                "auto_enabled=? WHERE id=?", (enabled, enabled, int(request.match_info["id"])),
            )
            if not row.rowcount:
                return web.json_response({"error": "Задача не найдена."}, status=404)
        return web.json_response({"auto": enabled})

    app.router.add_post(r"/api/tasks/{id:\d+}/auto", update)
