"""Состояние и локальные ресурсы тура по панели TaskBot."""

import asyncio
import json
import os
import shutil
from pathlib import Path

from aiohttp import web

from .instance import INSTANCE

STATIC = Path(__file__).parent / "static"
SETTING = "onboarding"
DEFAULT = {"alias": "", "status": "new", "step": 0, "autonomy": "project", "auto_default": True}
STATUSES = {"new", "active", "skipped", "done"}


def state(panel, progress):
    app_dirs = (Path("/Applications"), Path.home() / "Applications")
    iterm = any(
        (directory / bundle / "Contents/MacOS/iTerm2").is_file()
        for directory in app_dirs
        for bundle in ("iTerm.app", "iTerm2.app")
    )
    return {
        **progress,
        "instance": INSTANCE,
        "tools": {
            "codex": bool(shutil.which(panel.cfg.codex_bin)),
            "iterm": iterm,
            "orca": bool(shutil.which(panel.orca.bin)),
        },
        "has_tasks": bool(panel.db.conn.execute("SELECT 1 FROM tasks LIMIT 1").fetchone()),
    }


def parse_progress(data):
    if not isinstance(data, dict) or data.keys() - DEFAULT.keys():
        raise ValueError("Ожидаются настройки тура.")
    if "auto_default" in data and type(data["auto_default"]) is not bool:
        raise ValueError("Выбери состояние Auto для новых задач.")
    if "autonomy" in data and data["autonomy"] not in ("project", "plan", "execute"):
        raise ValueError("Выбери режим работы агента.")
    if "alias" in data:
        alias = data["alias"]
        if not isinstance(alias, str) or len(alias) > 60 or (alias and not alias.isprintable()):
            raise ValueError("Имя должно содержать не более 60 печатных символов.")
        data["alias"] = alias.strip()
    if "status" in data:
        status = data["status"]
        if not isinstance(status, str) or status not in STATUSES:
            raise ValueError("Неизвестный статус тура.")
    if "step" in data:
        step = data["step"]
        if type(step) is not int or not 0 <= step <= 12:
            raise ValueError("Укажи номер шага от 0 до 12.")
    return data


def preferences(db):
    return {**DEFAULT, **json.loads(db.get_setting(SETTING) or "{}")}


def project_info(root):
    # Только имена навыков. Не читаем содержимое файлов или инструкции из запроса.
    skills = set()
    for folder in (root / ".agents/skills", root / ".codex/skills"):
        if folder.is_dir():
            skills.update(f.parent.name for f in folder.glob("*/SKILL.md") if f.is_file())
    return {"skills": sorted(skills), "rules": (root / "AGENTS.md").is_file()}


def folders(db):
    return json.loads(db.get_setting("project_folders") or "{}")


def with_folders(db, repos):
    for name, path in folders(db).items():
        trees = repos.get(name)
        if not trees or str(Path(trees[0]["path"]).resolve()) != path:
            repos[name] = [{"path": path, "name": name, "local": True, "is_main": True}]
    return repos


async def choose_folder():
    proc = await asyncio.create_subprocess_exec(
        "/usr/bin/osascript", "-e", 'activate', "-e",
        'POSIX path of (choose folder with prompt "Выбери папку проекта TaskBot")',
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 180)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        if b"-128" in err:
            return ""
        raise OSError()
    return out.decode().removesuffix("\n").removesuffix("/") or "/"


async def register_folder(panel, raw, raw_name=""):
    if not isinstance(raw, str) or not raw or not raw.isprintable():
        raise ValueError("Укажи путь до папки.")
    if not isinstance(raw_name, str) or (raw_name and not raw_name.isprintable()):
        raise ValueError("Имя проекта должно содержать только печатные символы.")
    requested = raw_name.strip()
    if len(requested) > 180:
        raise ValueError("Имя проекта должно содержать не более 180 символов.")
    if requested in {".", "..", "__proto__", "constructor", "prototype"} or "/" in requested or "\\" in requested:
        raise ValueError("Укажи имя проекта без слешей и служебных названий.")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError("Нужен полный путь, например ~/Documents/demo.")
    path = path.resolve(strict=True)
    if not path.is_dir() or not path.name or not os.access(path, os.R_OK | os.X_OK):
        raise ValueError("Выбери доступную папку проекта.")
    repos = await panel.repos()
    saved = folders(panel.db)
    path_value = str(path)
    name = next((key for key, value in saved.items() if value == path_value), None)
    if not name:
        name = next((key for key, trees in repos.items() if trees and Path(trees[0]["path"]).resolve() == path), None)
    if not name:
        taken = set(repos) | set(saved) | {t["project"] for t in panel.db.all_tasks()}
        taken.update({"__proto__", "constructor", "prototype"})
        if requested:
            if requested in taken:
                raise ValueError("Это имя проекта уже занято.")
            name = requested
        else:
            base = path.name.strip()[:180]
            if not base:
                raise ValueError("У папки нет имени проекта.")
            name = base
            suffix = 2
            while name in taken:
                name = f"{base} ({suffix})"
                suffix += 1
    if saved.get(name) != path_value:
        saved[name] = path_value
        panel.db.set_setting("project_folders", json.dumps(saved, ensure_ascii=False))
    return {"project": name, "path": path_value, "local": not repos.get(name) or bool(repos[name][0].get("local"))}


def install(app, panel):
    picker = asyncio.Lock()

    async def folder(request):
        try:
            body = await request.json()
            if body == {"choose": True}:
                if picker.locked():
                    raise ValueError("Окно выбора папки уже открыто.")
                async with picker:
                    return web.json_response({"path": await choose_folder()})
            if not isinstance(body, dict) or "path" not in body or body.keys() - {"path", "name"}:
                raise ValueError("Укажи путь до папки.")
            return web.json_response(await register_folder(panel, body["path"], body.get("name", "")))
        except (OSError, RuntimeError, TimeoutError):
            return web.json_response({"error": "Не удалось открыть папку. Проверь доступ и укажи путь вручную."}, status=400)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)

    app.router.add_post("/api/onboarding/folder", folder)

    async def workspace(request):
        project = request.query.get("project", "")
        trees = (await panel.repos()).get(project, [])
        if not trees:
            return web.json_response({"skills": [], "rules": False, "available": False})
        info = await asyncio.to_thread(project_info, Path(trees[0]["path"]))
        return web.json_response({**info, "available": True})

    app.router.add_get("/api/onboarding/workspace", workspace)

    async def progress(request):
        headers = {"Cache-Control": "no-store"}
        updates = {}
        if request.method == "POST":
            try:
                updates = parse_progress(await request.json())
            except ValueError as exc:
                message = "Проверь формат JSON." if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)) else str(exc)
                return web.json_response({"error": message}, status=400, headers=headers)
        settings = {**preferences(panel.db), **updates}
        if updates:
            panel.db.set_setting(SETTING, json.dumps(settings, ensure_ascii=False))
        return web.json_response(state(panel, settings), headers=headers)

    async def asset(request):
        path = STATIC / request.match_info["filename"]
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "no-cache"})

    app.router.add_get("/api/onboarding", progress)
    app.router.add_post("/api/onboarding", progress)
    app.router.add_get(r"/onboarding/{filename:tour\.js|tour\.css|tik\.png}", asset)
