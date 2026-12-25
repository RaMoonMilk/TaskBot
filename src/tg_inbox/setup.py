"""Local macOS installer. Never print environment values or chat contents."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler

from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[2]
ENV = ROOT / ".env"
CLI = ROOT / "bin/taskbot"
DOMAIN = f"gui/{os.getuid()}"


def run(*args, **kwargs):
    return subprocess.run(args, cwd=ROOT, check=True, **kwargs)


def loaded(label):
    return subprocess.run(["launchctl", "print", DOMAIN + "/" + label],
                          capture_output=True).returncode == 0


def own_service(label):
    plist = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    active = loaded(label)
    if plist.is_symlink() or (active and not plist.exists()):
        raise SystemExit(f"{label} уже используется. Проверь исходную установку TaskBot.")
    if plist.exists():
        info = plistlib.loads(plist.read_bytes())
        if info.get("WorkingDirectory") != str(ROOT) or info.get("Label") != label:
            raise SystemExit(f"{label} принадлежит другой установке. Используй её папку.")
    return active


def available(port):
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def choose_port(values, running):
    port = int(values.get("WEB_PORT") or "8765")
    if not 1024 <= port <= 65535:
        raise SystemExit("Проверь WEB_PORT. Допустимы порты от 1024 до 65535.")
    if running or available(port):
        return port
    if values.get("WEB_PORT"):
        raise SystemExit("Указанный WEB_PORT занят. Выбери свободный порт для этой установки.")
    for candidate in range(8766, 8866):
        if available(candidate):
            return candidate
    raise SystemExit("Нет свободного порта. Укажи WEB_PORT в локальной конфигурации.")


def link_commands():
    folder = Path.home() / ".local/bin"
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("taskbot", "taskbot-terminal"):
        path = folder / name
        target = ROOT / "bin" / name
        try:
            path.symlink_to(target)
        except FileExistsError:
            if path.resolve() != target:
                print(f"Команда {name} уже занята. Сохранил её. Для этой установки используй {target}.")


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def ready(url):
    client = build_opener(ProxyHandler({}), LocalOnly())
    for _ in range(100):
        try:
            with client.open(url + "/api/onboarding", timeout=1) as response:
                state = json.load(response)
            if isinstance(state, dict) and "tools" in state and "auto_default" in state:
                return
        except (OSError, ValueError):
            pass
        time.sleep(.4)
    raise SystemExit("Панель не ответила. Проверь ~/Library/Logs/TaskBot/tg-inbox-web.err.log.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--telegram", action="store_true")
    parser.add_argument("--iterm", action="store_true")
    parser.add_argument("--restore-iterm", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--effort", choices=("low", "medium"))
    args = parser.parse_args()
    if args.restore_iterm:
        run(sys.executable, "-m", "tg_inbox.setup_iterm", "--restore")
        return
    if ENV.is_symlink():
        raise SystemExit("Проверь .env, это ссылка.")
    values = dotenv_values(ENV, interpolate=False)
    # launchd reads this installation's file, not credentials inherited from another shell.
    for key in ("TELEGRAM_BOT_TOKEN", "OWNER_USER_ID", "BOT_USERNAME", "WEB_PORT",
                "TASKBOT_SESSION_MODEL", "TASKBOT_SESSION_EFFORT", "TASKBOT_PROJECT_MODELS"):
        os.environ.pop(key, None)
    paired = bool(values.get("TELEGRAM_BOT_TOKEN") and values.get("OWNER_USER_ID"))
    if args.check:
        print("Telegram настроен" if paired else "Telegram не подключён")
        print("Панель запущена" if loaded("local.taskbot.web") else "Панель остановлена")
        return
    if args.model is not None:
        from .session_model import validate_session_model
        try:
            validate_session_model(args.model, args.effort or "medium")
        except ValueError as exc:
            parser.error(str(exc))
    active = own_service("local.taskbot.web")
    if args.telegram:
        bot_active = own_service("local.taskbot.bot")
        if bot_active and not paired:
            raise SystemExit("Сначала проверь работающий Telegram-процесс. Подключение второго бота отменено.")
    port = choose_port(values, active)
    codex = shutil.which(values.get("CODEX_BIN") or "codex")
    if not codex and not values.get("CODEX_BIN") and shutil.which("brew"):
        run("brew", "install", "--cask", "codex")
        codex = shutil.which("codex")
    if not codex:
        raise SystemExit("Codex CLI не найден. Проверь PATH или задай CODEX_BIN и повтори установку.")
    if not ENV.exists():
        with ENV.open("xb") as f:
            f.write((ROOT / ".env.example").read_bytes())
    ENV.chmod(0o600)
    changes = {"WEB_PORT": str(port), "TASKBOT_SESSION_MODEL": args.model,
               "TASKBOT_SESSION_EFFORT": args.effort}
    changed = False
    for key, value in changes.items():
        if value and values.get(key) != value:
            set_key(str(ENV), key, value)
            changed = True
    run(sys.executable, "-c", "from tg_inbox.config import load; load(False)")
    link_commands()
    if active and changed:
        run("launchctl", "kickstart", "-k", DOMAIN + "/local.taskbot.web")
    run(CLI, "web-on")
    url = f"http://127.0.0.1:{port}"
    ready(url)
    print(f"Панель проверена — {url}", flush=True)
    pending = []
    if subprocess.run([codex, "login", "status"], capture_output=True).returncode:
        pending.append("Войди в Codex через codex login и повтори проверку.")
    if args.iterm:
        result = subprocess.run([sys.executable, "-m", "tg_inbox.setup_iterm"], cwd=ROOT)
        if result.returncode:
            pending.append("Заверши настройку iTerm2 по подсказке выше и повтори ./install --iterm.")
    if not args.no_open:
        opened = False
        if args.iterm and not result.returncode:
            opened = subprocess.run([sys.executable, ROOT / "bin/taskbot-terminal", "--iterm"]).returncode == 0
            if not opened:
                pending.append("Проверь разрешение macOS на управление iTerm2. Панель открыта в браузере.")
        if not opened:
            run("open", url)
    if args.telegram:
        run(sys.executable, "-m", "tg_inbox.setup_telegram")
        run(CLI, "bot-on")
        time.sleep(2)
        status = subprocess.run(["launchctl", "print", DOMAIN + "/local.taskbot.bot"],
                                capture_output=True, text=True)
        if status.returncode or "state = running" not in status.stdout:
            pending.append("Бот не запустился. Проверь журнал Telegram локально, не публикуй токен.")
        else:
            print("Процесс Telegram запущен. Проверь /tasks в личном чате с ботом.")
    if pending:
        raise SystemExit("\n".join(pending))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except (ValueError, OSError, plistlib.InvalidFileException):
        sys.exit("Проверь локальные настройки, доступ к папке и наличие системных команд.")
