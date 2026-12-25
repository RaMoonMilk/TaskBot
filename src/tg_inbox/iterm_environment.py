"""Switch TaskBot sessions without replacing the user's iTerm2 default profile."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

from aiohttp import web

from . import iterm_graphite as themes, setup_iterm as tabs

from .instance import SUPPORT, INSTANCE, SUFFIX

BACKUP = SUPPORT / "iterm-appearance.json"
ENABLED = "iterm.environment"
LAST = "iterm.environment.last"


def status(db, path, message=""):
    selected = themes.active_theme(db)
    active = db.get_setting(ENABLED) == "on" or path.exists() or selected["theme"] != "default"
    profile = themes.profile_name(**selected) if selected["theme"] not in ("default", "auto") else ""
    return {"isolated": bool(INSTANCE), "sizeBackup": path.exists(), "profile": profile, "enabled": active,
            "theme": selected, "message": message}


def remove_panel(support, default_guid):
    port = int(os.environ.get("WEB_PORT", "8765"))
    receipt = support / f"panel-{port}.json"
    if not receipt.is_file() or receipt.is_symlink():
        return
    path = themes.PROFILE.with_name(f"taskbot-panel-{port}{SUFFIX}.json")
    if path.is_file() and not path.is_symlink():
        stat = path.stat()
        if json.loads(receipt.read_text()) == [
            stat.st_dev, stat.st_ino, hashlib.sha256(path.read_bytes()).hexdigest()
        ]:
            profile = json.loads(path.read_text())["Profiles"][0]
            if profile["Guid"] != default_guid:
                path.unlink()
    receipt.unlink(missing_ok=True)


def change(db, enabled, path, *, installer=False, keep_size=False, vertical_tabs=False):
    current = themes.active_theme(db)
    if enabled:
        if installer and not (keep_size or vertical_tabs) and db.get_setting(ENABLED) == "on" and not INSTANCE:
            return status(db, path, "Настройки iTerm2 уже применены.")
        selected = current
        if selected["theme"] == "default":
            selected = json.loads(db.get_setting(LAST) or '{"theme":"graphite","size":15}')
        prefs = tabs.read_preferences()
        if not INSTANCE and prefs.get("LoadPrefsFromCustomFolder"):
            raise tabs.SetupError(tabs.MANUAL_TABS)
        themes.configure_theme(db, **selected)
        try:
            if not INSTANCE or keep_size or vertical_tabs:
                tabs.tab_preferences(path, False, size_only=keep_size and not vertical_tabs)
        except Exception:
            themes.configure_theme(db, **current)
            raise
        db.set_setting(ENABLED, "on")
        message = "Новые вкладки агентов используют профиль TaskBot."
    else:
        default_guid = tabs.read_preferences().get("Default Bookmark Guid")
        if current["theme"] != "default":
            db.set_setting(LAST, json.dumps(current))
        if not INSTANCE or path.exists():
            tabs.tab_preferences(path, True)
        themes.configure_theme(db, "default", None)
        themes.cleanup_profiles(db, keep_guid=default_guid)
        remove_panel(path.parent, default_guid)
        db.set_setting(ENABLED, "off")
        message = "Новые вкладки используют твой исходный профиль iTerm2."
    if INSTANCE:
        if enabled and vertical_tabs:
            message += " Вкладки слева и сохранение размера окна включены для всего iTerm2. Если нужно, перезапусти iTerm2 после завершения работы."
        elif enabled and keep_size:
            message += " Сохранение размера окна включено для всего iTerm2. Если нужно, перезапусти iTerm2 после завершения работы."
        return status(db, path, message)
    return status(db, path, message + " Если окно не обновилось, перезапусти iTerm2 после завершения работы.")


def install(app, db):
    async def environment(request):
        if request.method == "GET":
            return web.json_response(status(db, BACKUP), headers={"Cache-Control": "no-store"})
        if request.headers.get("Origin") != f"{request.scheme}://{request.host}":
            raise web.HTTPForbidden()
        try:
            data = await request.json()
            if not isinstance(data, dict) or set(data) != {"enabled"} or type(data["enabled"]) is not bool:
                raise ValueError("Передай состояние профиля.")
            return web.json_response(change(db, data["enabled"], BACKUP))
        except (ValueError, tabs.SetupError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except (OSError, subprocess.SubprocessError):
            return web.json_response({"error": "Проверь доступ к настройкам iTerm2 и повтори."}, status=500)

    app.router.add_get("/api/iterm/environment", environment)
    app.router.add_post("/api/iterm/environment", environment)
