"""Installation-local defaults for interactive Codex sessions."""
import json
import re
from functools import lru_cache

from aiohttp import web

from . import sessions
from .orca import CODEX_SESSION_MODEL, CODEX_SESSION_EFFORT

SETTING = "auto.models"
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
FALLBACK = {
    CODEX_SESSION_MODEL: EFFORTS,
    **{name: EFFORTS[:6] for name in ("gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-terra",
                                       "gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol")},
    "gpt-6-luna": EFFORTS[:5], "gpt-5.6-luna": EFFORTS[:5],
}


@lru_cache(maxsize=2)
def read_catalog(path, modified, size):
    models = {}
    for item in json.loads(path.read_bytes())["models"]:
        slug = item.get("slug")
        if item.get("visibility") != "list" or not isinstance(slug, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", slug):
            continue
        levels = [row.get("effort") for row in item.get("supported_reasoning_levels", [])]
        levels = [x for x in levels if isinstance(x, str) and re.fullmatch("[a-z0-9_-]{1,32}", x)]
        if levels:
            models[slug] = tuple(dict.fromkeys(levels))
    return models or FALLBACK


def catalog():
    path = sessions.CODEX_HOME / "models_cache.json"
    try:
        info = path.stat()
        return read_catalog(path, info.st_mtime_ns, info.st_size)
    except (OSError, ValueError, AttributeError, TypeError, KeyError, RecursionError):
        return FALLBACK


def setting(project):
    return SETTING + "." + project if project else SETTING


def profile(panel, project):
    cfg = getattr(panel, "cfg", None)
    db = getattr(panel, "db", None)
    defaults = getattr(cfg, "session_default", (CODEX_SESSION_MODEL, CODEX_SESSION_EFFORT))
    override = getattr(cfg, "session_projects", {}).get(project)
    values = dict(session=defaults[0], sessionEffort=defaults[1], agent=CODEX_SESSION_MODEL, agentEffort="medium")
    if db:
        values.update(json.loads(db.get_setting(SETTING) or "{}"))
    if override:
        values.update(session=override[0], sessionEffort=override[1])
    if override and db:
        values.update(json.loads(db.get_setting(setting(project)) or "{}"))
    options = dict(catalog())
    for role in ("session", "agent"):
        name = values[role]
        if name not in options:
            options[name] = FALLBACK.get(name, (values[role + "Effort"],))
    return dict(**values, projectProfile=bool(override), models=list(options), levels=options)


def session(panel, project):
    data = profile(panel, project)
    return data["session"], data["sessionEffort"]


def guidance(panel, project):
    data = profile(panel, project)
    return (f"При делегировании используй для сабагентов модель {data['agent']} "
            f"с усилием {data['agentEffort']}. Указывай их явно при запуске. "
            "Соблюдай приоритет правил проекта и явного выбора пользователя. "
            "Если выбранная модель недоступна, сообщи об этом и продолжи самостоятельно.\n"
            "В рамках поручения выполняй разрешённые обратимые шаги без повторных вопросов. "
            "При делегировании укажи сабагенту границы поручения и уже согласованные действия. "
            "Работу в браузере веди в основной сессии через одно подключение. "
            "Если пользователь не поручил иное, попроси сабагентов передавать тебе адреса, "
            "сценарии и ожидаемые результаты без самостоятельного запуска браузера. "
            "Для нового разрешения собери связанные шаги в один понятный запрос, когда это возможно. "
            "Соблюдай обязательные подтверждения и ограничения инструментов.\n"
            "Даже в автономном режиме остановись перед каждым мержем PR, релизом, публикацией пакета "
            "или тега и деплоем. Покажи человеку действие, PR, точный SHA, целевую ветку или версию "
            "и последствия, включая автоматический выпуск через CI. Жди отдельного явного подтверждения "
            "человека для каждого действия. При смене коммита или базы запроси его заново. "
            "План, Auto, апрув ревью и успешный CI согласия не дают. Не включай auto-merge, не ставь PR "
            "в очередь и не запускай выпуск косвенно через push. Не подтверждай за человека в TaskBot "
            "через интерфейс, CLI или API. Передай эти ограничения всем сабагентам.\n")


def resume(db, sid, note, rule):
    if db.get_setting("agent-model." + sid) == rule:
        return note
    return (note or "Обновление настроек. Только подтверди, не запускай задачу и жди запроса.") + "\n" + rule


def install(app, panel):
    async def handler(request):
        if request.method == "GET":
            project = request.query.get("project", "")
        else:
            if request.headers.get("Origin") != f"{request.scheme}://{request.host}":
                raise web.HTTPForbidden()
            try:
                body = await request.json()
            except ValueError:
                body = None
            if not isinstance(body, dict) or not isinstance(body.get("project"), str):
                return web.json_response({"error": "Неверные параметры."}, status=400)
            project = body.pop("project")
            current = profile(panel, project)
            if body == {"reset": True} and body["reset"] is True:
                body = {}
            elif (set(body) != {"session", "sessionEffort", "agent", "agentEffort"}
                  or any(not isinstance(body[k], str) or body[k] not in current["levels"]
                         or body[k + "Effort"] not in current["levels"][body[k]]
                         for k in ("session", "agent"))):
                return web.json_response({"error": "Проверь модель и доступный для неё уровень мышления."}, status=400)
            scope = project if current["projectProfile"] else ""
            panel.db.set_setting(setting(scope), json.dumps(body))
        return web.json_response(profile(panel, project), headers={"Cache-Control": "no-store"})

    app.router.add_get("/api/auto-models", handler, allow_head=False)
    app.router.add_post("/api/auto-models", handler)
