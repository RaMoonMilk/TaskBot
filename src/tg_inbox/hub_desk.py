"""Optional local integration. Only Hub Desk owns session preferences."""
import hmac
import os
import secrets
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout

from .orca import CODEX_COORDINATOR_MODELS
from .instance import INSTANCE

ROOT = Path.home() / "Library/Application Support/AgentHub"
URL = "http://127.0.0.1:4186"
APPLICATIONS = (Path.home() / "Applications", Path("/Applications"))


def installed():
    for directory in APPLICATIONS:
        app = directory / "Hub Desk.app"
        executable = app / "Contents/MacOS/HubDesk"
        if executable.is_file() and os.access(executable, os.X_OK):
            return app
    return None


async def connected(cards=None):
    if INSTANCE:
        return None
    try:
        app = installed()
        if not app or (ROOT / "taskbot.enabled").read_text().strip() != "1":
            return None
        token = (ROOT / "token").read_bytes().strip()
        if not token:
            return None
        nonce = secrets.token_hex(16)
        async with ClientSession(timeout=ClientTimeout(total=0.6)) as client:
            async with client.get(URL + "/api/taskbot-capability", params={"nonce": nonce},
                                  allow_redirects=False) as response:
                if response.status != 200:
                    return None
                data = await response.json()
        expected = hmac.digest(token, f"taskbot:{nonce}:1".encode(), "sha256").hex()
        if (isinstance(data, dict) and data.get("hubDesk") is True and data.get("enabled") is True
                and isinstance(data.get("proof"), str)
                and hmac.compare_digest(expected.encode(), data["proof"].encode())):
            if cards is not None and isinstance(data.get("cards"), list):
                cards.extend(row for row in data["cards"] if isinstance(row, dict)
                             and type(row.get("id")) is int and type(row.get("enabled")) is bool)
            return app
    except (ClientError, OSError, TimeoutError, ValueError):
        pass
    return None


async def access(tasks):
    cards = []
    online = bool(await connected(cards))
    choices = {}
    if online:
        by_id = {card["id"]: card for card in cards}
        for task in tasks:
            card = by_id.get(task["id"])
            if (card and task["status"] == "open" and task["project"] == card.get("project")
                    and task["session_id"] == card.get("session_id")):
                choices[str(task["id"])] = card["enabled"]
    return {"hub_desk": online, "hub_choices": choices}


async def set_enabled(task, enabled):
    access_info = await access([task])
    if str(task["id"]) not in access_info["hub_choices"]:
        return False
    payload = {"action": "taskPreference", "taskId": task["id"], "project": task["project"],
               "session_id": task["session_id"], "enabled": enabled}
    try:
        token = (ROOT / "token").read_text().strip()
        async with ClientSession(timeout=ClientTimeout(total=10)) as client:
            async with client.post(URL + "/api/control", json=payload, allow_redirects=False,
                                   headers={"X-Hub-Token": token}) as response:
                if response.status != 200:
                    return False
                result = await response.json()
                return isinstance(result, dict) and result.get("ok") is True
    except (ClientError, OSError, TimeoutError, ValueError):
        return False


async def profile(project, sid, task_id):
    if not await connected():
        return None
    try:
        async with ClientSession(timeout=ClientTimeout(total=2)) as client:
            async with client.get(URL + "/api/hub?brief=1", allow_redirects=False) as response:
                if response.status != 200:
                    return None
                state = await response.json()
    except (ClientError, OSError, TimeoutError, ValueError):
        return None
    if not isinstance(state, dict):
        return None

    def find(key, **fields):
        rows = state.get(key)
        if not isinstance(rows, list):
            return {}
        return next((row for row in rows if isinstance(row, dict)
                     and all(row.get(k) == v for k, v in fields.items())), {})

    base = find("projects", name=project)
    choice = {}
    if sid:
        choice = find("sessions", id=sid, project=project)
    elif task_id is not None and isinstance(state.get("pending"), dict):
        pending = state["pending"].get(str(task_id))
        if isinstance(pending, dict) and pending.get("project") == project:
            choice = pending
    enabled = choice.get("enabled")
    if (base.get("enabled") if enabled is None else enabled) is not True:
        return None
    tuning = choice.get("effectiveTuning") or base.get("effectiveTuning")
    return tuning if isinstance(tuning, dict) else None


async def settings(project, sid, task_id, default):
    tuning = await profile(project, sid, task_id)
    if tuning is None:
        return default
    model, effort = default
    coordinator = tuning.get("coordinator")
    if isinstance(coordinator, str):
        model = CODEX_COORDINATOR_MODELS.get(coordinator, model)
    if tuning.get("effort") in ("low", "medium"):
        effort = tuning["effort"]
    return model, effort


async def guidance(project, task_id):
    if await profile(project, None, task_id) is None:
        return ""
    return (f"\nПеред разработкой проверь hub_status для своего CODEX_THREAD_ID и taskId={task_id}, "
            "если доступен agent_hub. При bindingPending дождись привязки и повтори проверку. "
            f"Если enabled=true, используй $agent-hub с существующей карточкой taskId={task_id}.")
