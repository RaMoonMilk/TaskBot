"""Five shared methods, with opt-in, per-installation project notes."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from time import time_ns

from aiohttp import web

from . import task_sources

SKILLS = ("root-first", "full-loop", "finish-task", "review", "taskbot-ping")
TEMPLATES = Path(__file__).resolve().with_name("auto_skills")


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def templates():
    return {key: (TEMPLATES / (key + ".md")).read_text() for key in SKILLS}


async def project_scope(panel, project):
    if not isinstance(project, str) or not project:
        raise ValueError("Выбери один проект в панели TaskBot.")
    trees = (await panel.repos()).get(project)
    if not trees or not Path(trees[0]["path"]).is_dir():
        raise ValueError("Папка проекта недоступна. Проверь её в панели.")
    root = Path(trees[0]["path"]).resolve()
    key = digest([project, str(root)])
    return root, key


def bindings(panel, key):
    # Only the installation owner can designate an external skill, never a draft.
    path = panel.cfg.data_dir / "auto-sources" / (key + ".json")
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
            return {}
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def usable(path, root):
    try:
        return (path.resolve().is_relative_to(root) and path.is_file()
                and 0 < path.stat().st_size <= 1048576 and bool(path.read_text().strip()))
    except (OSError, ValueError, RuntimeError):
        return False


DESCRIPTIONS = {
    "root-first": "Диагностика ошибок и сложных изменений до правки кода с проверкой первопричины.",
    "full-loop": "Выполнение задачи от разбора требований до проверки результата в проекте.",
    "finish-task": "Завершение многошаговых задач, проверка результата и фиксация препятствий.",
    "review": "Ревью изменений, проверка контрактов и поиск регрессий перед сдачей.",
    "taskbot-ping": "Ожидание событий и уведомления через TaskBot только по явной просьбе.",
}


def skill_document(name, note, template):
    return (f"---\nname: {name}\ndescription: {DESCRIPTIONS[name]}\n---\n\n"
            f"## Правила выбранного проекта\n\n{note.strip()}\n\n"
            "Сверь указания с текущей рабочей копией. При расхождении соблюдай правила проекта.\n\n"
            + template.strip() + "\n")


def generated_directory(panel, key):
    return panel.cfg.data_dir.resolve() / "auto-skills" / key


def generated_files(panel, key, records=None):
    folder = generated_directory(panel, key)
    result = {}
    if records is None:
        records = history(panel, key).get("generated", {})
    for name, record in records.items():
        if name not in SKILLS or not re.fullmatch(r"v-[a-z0-9_]+", record["folder"]):
            continue
        path = folder / record["folder"] / name / "SKILL.md"
        if usable(path, folder) and path.resolve() == path:
            result[name] = path
    return result


def latest_mtime_ms(files):
    latest = None
    for path in files.values():
        try:
            timestamp = path.stat().st_mtime_ns // 1_000_000
        except OSError:
            continue
        latest = timestamp if latest is None else max(latest, timestamp)
    return latest


def write_version(panel, key, chosen, data):
    # Publish the new paths in SQLite only after the entire selection was written.
    folder = generated_directory(panel, key)
    if folder.resolve() != folder:
        raise ValueError("Проверь путь хранения скиллов Auto.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    version = Path(tempfile.mkdtemp(prefix="v-", dir=folder))
    try:
        for name in chosen:
            skill = version / name
            skill.mkdir(mode=0o700)
            with (skill / "SKILL.md").open("x", encoding="utf-8") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(data["preview"][name])
        return version
    except OSError:
        shutil.rmtree(version, ignore_errors=True)
        raise


def sources(panel, root, key, cwd=None):
    folders = (".agents/skills", ".codex/skills", ".claude/skills", "skills")
    overrides = bindings(panel, key)
    generated = generated_files(panel, key)
    result = {}
    for name in SKILLS:
        paths = [Path(folder) / name / "SKILL.md" for folder in folders]
        alias = overrides.get(name)
        personal = None
        if isinstance(alias, str) and alias.endswith("/SKILL.md") and alias.isprintable():
            if alias.startswith("~/"):
                personal = Path.home() / alias[2:]
            elif not Path(alias).is_absolute() and ".." not in Path(alias).parts:
                paths.append(Path(alias))
        for folder in dict.fromkeys((cwd or root, root)):
            found = next((path for path in paths if usable(folder / path, folder)), None)
            if found:
                result[name] = dict(kind="project", path=str(found), file=folder / found)
                break
        else:
            if personal and usable(personal, Path.home().resolve()):
                result[name] = dict(kind="personal", path=alias, file=personal)
            elif name in generated:
                relative = generated[name].relative_to(panel.cfg.data_dir.resolve())
                result[name] = dict(kind="generated", path=str(relative), file=generated[name])
            else:
                result[name] = dict(kind="builtin", path=f"auto_skills/{name}.md",
                                    file=TEMPLATES / (name + ".md"))
    return result


def describe(panel, root, key):
    return {name: {"kind": item["kind"], "path": item["path"]}
            for name, item in sources(panel, root, key).items()}


def directory(panel, key):
    return panel.cfg.data_dir / "setup-sessions" / "automation" / key


def history(panel, key):
    return json.loads(panel.db.get_setting("auto-profile." + key) or '{"version":0,"current":null}')


def prepare(panel, project, root, key):
    cwd = directory(panel, key)
    if cwd.resolve() != panel.cfg.data_dir.resolve() / "setup-sessions" / "automation" / key:
        raise ValueError("Проверь папку настройки Auto.")
    cwd.mkdir(parents=True, exist_ok=True, mode=0o700)
    saved = history(panel, key)
    selected = describe(panel, root, key)
    if all(item["kind"] in ("project", "personal") for item in selected.values()):
        raise ValueError("Все пять скиллов уже назначены проектом или пользователем.")
    current = dict(saved["current"] or {})
    for name, record in saved.get("generated", {}).items():
        if selected[name]["kind"] == "generated":
            current[name] = record["note"]
    tracker = task_sources.history(panel, key)
    context = dict(linksBase=tracker["version"], taskLinks=tracker["current"], project=project, root=str(root), templates=str(TEMPLATES),
                   base=saved["version"], current=current or None, sources=selected)
    with tempfile.NamedTemporaryFile("w", dir=cwd, delete=False) as out:
        json.dump(context, out, ensure_ascii=False, indent=2)
    os.replace(out.name, cwd / "context.json")
    return cwd


def draft_at(panel, key, saved):
    cwd = directory(panel, key)
    path = cwd / "draft.json"
    if cwd.resolve() != panel.cfg.data_dir.resolve() / "setup-sessions" / "automation" / key:
        return None, "Проверь папку настройки Auto."
    if not path.exists():
        return None, ""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError
        draft = json.loads(path.read_text())
        if not isinstance(draft, dict) or set(draft) != {"base", "skills"} or type(draft["base"]) != int:
            raise ValueError
        if draft["base"] != saved["version"]:
            return None, ""
        skills = draft["skills"]
        if not isinstance(skills, dict) or set(skills) != set(SKILLS):
            raise ValueError
        for value in skills.values():
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= 2400 or len(value) > 2400:
                raise ValueError
            value.encode()
            if re.search(r"[\x00-\x08\x0b-\x1f]|-----BEGIN .*PRIVATE KEY|gh[pousr]_|github_pat_|"
                         r"\d{6,}:\w{24,}|sk-[\w-]{24,}|(?i:bearer\s+\S+)", value):
                raise ValueError
        return skills, ""
    except (ValueError, OSError, RecursionError):
        return None, "Проверь draft.json в сессии настройки. Нужны пять непустых инструкций до 2400 знаков каждая, без секретов."


def snapshot(panel, root, key):
    saved = history(panel, key)
    draft, warning = draft_at(panel, key, saved)
    base = templates()
    selected = describe(panel, root, key)
    generated = generated_files(panel, key, saved.get("generated", {}))
    files = {name: path.read_text() for name, path in generated.items()
             if selected[name]["kind"] == "generated"}
    updated_at = saved["updated_at"] if "updated_at" in saved else latest_mtime_ms(generated)
    preview = {name: skill_document(name, text, base[name]) for name, text in (draft or {}).items()
               if selected[name]["kind"] in ("builtin", "generated")}
    tracker = None if all(x["kind"] in ("project", "personal") for x in selected.values()) else (
        task_sources.proposal(panel, key, directory(panel, key)))
    return dict(taskLinks=tracker, templates=base, current=saved["current"], draft=draft, sources=selected,
                preview=preview, files=files, updatedAt=updated_at,
                revision=digest([key, saved["version"], draft, selected, files, preview, tracker]),
                rollback="previous" in saved, warning=warning)


def change_profile(panel, root, key, project, body, data):
    action = body["action"]
    if body.get("revision") != data["revision"]:
        raise ValueError("Источники изменились. Перечитай черновик и проверь выбор.")
    if action in ("apply-links", "rollback-links"):
        return task_sources.change(panel, key, action, data["taskLinks"])
    saved = history(panel, key)
    generated = dict(saved.get("generated", {}))
    new = dict(version=saved["version"] + 1, current=saved["current"], generated=generated)
    version = None
    if action == "rollback":
        if not data["rollback"]:
            raise ValueError("Нет предыдущей версии.")
        new.update(current=saved["previous"], generated=saved.get("previous_generated", {}))
        if "previous_updated_at" in saved:
            new["updated_at"] = saved["previous_updated_at"]
        else:
            new["updated_at"] = latest_mtime_ms(generated_files(panel, key, new["generated"]))
    else:
        new.update(previous=saved["current"], previous_generated=saved.get("generated", {}),
                   previous_updated_at=data["updatedAt"])
        if action == "generate":
            chosen = body.get("skills")
            if (not isinstance(chosen, list) or not 1 <= len(chosen) <= len(SKILLS)
                    or any(not isinstance(name, str) or name not in data["preview"] for name in chosen)
                    or len(set(chosen)) != len(chosen)):
                raise ValueError("Выбери доступные скиллы. Проектные и личные файлы защищены.")
            version = write_version(panel, key, chosen, data)
            for name in chosen:
                generated[name] = dict(folder=version.name, note=data["draft"][name])
        else:
            allowed = [name for name in data["preview"] if data["sources"][name]["kind"] == "builtin"]
            if not allowed:
                raise ValueError("Нет доступных дополнений к встроенным скиллам.")
            new["current"] = dict(saved["current"] or {})
            new["current"].update({name: data["draft"][name] for name in allowed})
        new["updated_at"] = time_ns() // 1_000_000
    try:
        with panel.db.conn as conn:
            conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
                         ("auto-profile." + key, json.dumps(new, ensure_ascii=False)))
            conn.execute("UPDATE tasks SET auto_pending=1 WHERE project=? AND auto_enabled=1", (project,))
    except Exception:
        if version:
            shutil.rmtree(version, ignore_errors=True)
        raise


def notes(panel, key, selected):
    current = history(panel, key)["current"]
    if not current:
        return ""
    lines = [f"{name} — {current[name]}" for name in SKILLS if name in current and selected[name]["kind"] == "builtin"]
    if not lines:
        return ""
    return ("\nДополнения выбранного проекта. Сверь их с текущей рабочей копией. "
            "При расхождении соблюдай действующие правила проекта.\n" + "\n".join(lines))


def install(app, panel):
    async def handler(request):
        if request.method == "POST":
            if request.headers.get("Origin") != f"{request.scheme}://{request.host}":
                raise web.HTTPForbidden()
            try:
                body = await request.json()
            except ValueError:
                body = None
            if not isinstance(body, dict) or body.get("action") not in ("apply", "generate", "rollback", "apply-links", "rollback-links"):
                return web.json_response({"error": "Выбери действие Auto."}, status=400)
            project = body.get("project")
        else:
            project = request.query.get("project")
            if not project:
                return web.json_response(dict(templates=templates(), current=None, draft=None,
                                              revision="", rollback=False, warning="", updatedAt=None))
        try:
            root, key = await project_scope(panel, project)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        data = snapshot(panel, root, key)
        if request.method == "POST":
            try:
                change_profile(panel, root, key, project, body, data)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=409)
            except OSError:
                return web.json_response({"error": "Не удалось записать скиллы. Проверь доступ к папке данных."}, status=500)
            data = snapshot(panel, root, key)
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    app.router.add_get("/api/auto-profile", handler, allow_head=False)
    app.router.add_post("/api/auto-profile", handler)
