"""Task-local instructions. Never install skills into the user's Codex home."""
from pathlib import Path

from aiohttp import web

SKILLS = ("root-first", "full-loop", "review", "finish-task", "taskbot-ping")
RULES = "\n".join(
    f"- {name} — {(Path(__file__).with_name('auto_skills') / (name + '.md')).read_text().strip()}"
    for name in SKILLS
)
PROMPT = (
    "\n\nTaskBot Auto включён для этой задачи. Применяй только нужные этапы по смыслу запроса. "
    "Сохрани инструкции пользователя, AGENTS.md, правила проекта и ограничения выбранного режима. "
    "Если есть подходящий навык проекта, следуй ему без дублирования этапов. "
    "При конфликте уступи правилам проекта. Auto не даёт разрешения на публикацию, деплой или внешние действия.\n"
    + RULES
)


def resume_prompt(task):
    if not task["auto_pending"]:
        return ""
    mode = PROMPT if task["auto_enabled"] else (
        "TaskBot Auto выключен. Больше не применяй дополнительные этапы TaskBot Auto из истории. "
        "Сохрани инструкции проекта и пользователя."
    )
    return ("Обновление настроек сессии. Только подтверди смену режима. Не запускай задачу повторно, "
            "ничего не меняй и жди следующего запроса.\n" + mode)


def applied(db, task):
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
