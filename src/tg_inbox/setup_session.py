"""Start an explicit per-topic Codex setup chat outside project sessions."""
import asyncio
import os
from pathlib import Path
import shlex
import shutil
import tempfile

from aiohttp import web
from .config import read_local_env, telegram_credentials
from .instance import INSTANCE, codex_options

from . import auto_models, auto_profile, iterm, iterm_graphite

ROOT = Path(__file__).resolve().parents[2]
SKILLS = Path(__file__).with_name("setup_skills")
TOPICS = {"telegram", "iterm", "github", "project", "automation", "diagnostics", "uninstall"}
TERMINAL = """
on run argv
    set action to item 1 of argv
    set target to item 2 of argv
    if action is "focus" and application "Terminal" is not running then return ""
    tell application "Terminal"
        if action is "open" then
            set t to do script target
            activate
            return tty of t
        end if
        repeat with w in windows
            repeat with t in tabs of w
                if tty of t is target and busy of t then
                    set selected of t to true
                    set index of w to 1
                    activate
                    return target
                end if
            end repeat
        end repeat
    end tell
    return ""
end run
"""


def paired():
    return bool(telegram_credentials(read_local_env(ROOT / ".env"))[0])


def prompt(topic):
    skill = (SKILLS / f"setup-{topic}" / "SKILL.md").read_text()
    if INSTANCE:
        skill += "\nЭто отдельная установка. Работай только с ней. Не импортируй данные или токены из других установок. Общие настройки окон iTerm2 не меняй."
    prefix = "cd -- " + shlex.quote(str(ROOT)) + " && "
    commands = {"Состояние": "bin/taskbot status"}
    standalone = (ROOT / "install").is_file()
    commands["Проверка установки"] = "/bin/zsh install --check" if standalone else "bin/taskbot status"
    if topic == "telegram":
        if paired():
            commands["Запуск после согласия"] = "bin/taskbot bot-on"
        elif standalone:
            commands["Подключение"] = ".venv/bin/python -m tg_inbox.setup --telegram --no-open"
        else:
            raise ValueError("Для этой установки сначала требуется настроить локального бота.")
    if standalone and topic in ("iterm", "uninstall"):
        commands["Восстановление"] = "/bin/zsh install --restore-iterm"
        if topic == "iterm":
            commands["Настройка"] = "/bin/zsh install --iterm --no-open"
    hints = "\n".join(f"{name} — {prefix}{cmd}" for name, cmd in commands.items())
    return (f"TaskBot Setup · {topic}. Проведи меня через выбранную настройку по шагам на русском. "
            "Выполни доступные действия сам. Команды запускай отдельно в локальном окружении. "
            "Не читай .env и не выводи секреты, переменные окружения или токены. "
            "Не меняй код и глобальные инструкции. Не отправляй тестовых сообщений. "
            "Если нужна ручная операция, дай одну короткую инструкцию и дождись результата. "
            "Для локальной версии без установщика используй меню темы TaskBot для настройки iTerm2.\n"
            + hints + "\n\n" + skill)


async def terminal(action, target):
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/osascript", "-e", TERMINAL, action, target,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), 20)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    if process.returncode:
        raise RuntimeError("Проверь разрешение управления Терминалом в macOS.")
    return output.decode().strip()


async def launch(panel, topic, mode, active, project=None):
    cwd = panel.cfg.data_dir / "setup-sessions" / topic
    key = topic
    if topic == "automation":
        root, identity = await auto_profile.project_scope(panel, project)
        cwd = auto_profile.prepare(panel, project, root, identity)
        key = (topic, identity, auto_profile.history(panel, identity)["version"])
        for old in list(active):
            if isinstance(old, tuple) and old[:2] == key[:2] and old != key:
                active.pop(old)
    previous = active.get(key)
    if previous:
        old_mode, tab, script = previous
        if script.exists():
            focus = iterm.control if old_mode == "iterm" else terminal
            if await focus("focus", tab):
                return {"action": "focused", "terminal": old_mode}
        active.pop(key, None)
    binary = shutil.which(panel.cfg.codex_bin, path=os.pathsep.join([
        os.environ.get("PATH", ""), str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]))
    if not binary:
        raise ValueError("Codex CLI не найден. Проверь установку Codex и CODEX_BIN.")
    if mode == "iterm" and not any((base / name).is_dir() for base in
            (Path("/Applications"), Path.home() / "Applications") for name in ("iTerm.app", "iTerm2.app")):
        mode = "terminal"
    cwd.mkdir(parents=True, exist_ok=True, mode=0o700)
    model, effort = auto_models.session(panel, project)
    args = [binary, *codex_options(), "--model", model, "-c", f'model_reasoning_effort="{effort}"', prompt(topic) + "\n" + auto_models.guidance(panel, project)]
    with tempfile.NamedTemporaryFile("w", prefix="taskbot-setup-", dir="/tmp", delete=False) as f:
        script = Path(f.name)
        f.write('set -e\ntrap \'/bin/rm -f -- "$0"\' EXIT\n')
        f.write('unset TELEGRAM_BOT_TOKEN OWNER_USER_ID BOT_USERNAME\n')
        f.write('export PATH=/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH\n')
        f.write('cd -- ' + shlex.quote(str(cwd)) + '\n')
        f.write(f"printf '\\033]1;TaskBot Setup · {topic}\\007'\n")
        f.write(shlex.join(args) + "\n")
    try:
        command = "/bin/zsh -f " + str(script)
        if mode == "iterm":
            profile = await iterm_graphite.launch_profile(panel.db)
            tab = await iterm.control("open", command, profile)
        else:
            tab = await terminal("open", command)
        if not tab:
            raise RuntimeError("Терминал не вернул вкладку.")
    except BaseException:
        script.unlink(missing_ok=True)
        raise
    active[key] = mode, tab, script
    return {"action": "opened", "terminal": mode}


def install(app, panel):
    active = {}
    locks = {topic: asyncio.Lock() for topic in TOPICS}

    async def status(request):
        return web.json_response({"telegram": paired()}, headers={"Cache-Control": "no-store"})

    async def start(request):
        if (request.headers.get("Origin") != f"{request.scheme}://{request.host}"
                or request.url.host not in ("localhost", "127.0.0.1")):
            raise web.HTTPForbidden()
        topic = request.match_info["topic"]
        if topic not in TOPICS:
            raise web.HTTPNotFound()
        try:
            data = await request.json()
        except ValueError:
            data = None
        fields = {"terminal", "project"} if topic == "automation" else {"terminal"}
        if (not isinstance(data, dict) or set(data) != fields
                or data["terminal"] not in ("terminal", "iterm")):
            return web.json_response({"error": "Выбери терминал."}, status=400)
        try:
            async with locks[topic]:
                return web.json_response(await launch(panel, topic, data["terminal"], active, data.get("project")))
        except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
            reason = str(exc) if type(exc) is ValueError else "Проверь доступ к терминалу в настройках автоматизации macOS."
            return web.json_response({"error": reason}, status=502)

    app.router.add_get("/api/setup", status)
    app.router.add_post("/api/setup/{topic}", start)
