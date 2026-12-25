#!/bin/zsh
set -euo pipefail

PROJECT=${0:A:h:h}
PYTHON=$PROJECT/.venv/bin/python
APP=$PROJECT/build/TaskBot.app
if [[ ! -x $PYTHON ]]; then
  print -u2 'Выполни uv sync в папке TaskBot.'
  exit 1
fi

mkdir -p "$APP/Contents/MacOS"
swiftc -O -parse-as-library "$PROJECT/app/TaskBot.swift" -o "$APP/Contents/MacOS/TaskBot"
"$PYTHON" - "$PROJECT" "$APP/Contents/Info.plist" <<'PY'
import plistlib
import sys
from pathlib import Path

from tg_inbox.config import read_local_env, telegram_credentials, telegram_username
from tg_inbox.instance import BOT, INSTANCE, LOG_DIR, SUFFIX, SUPPORT

project = Path(sys.argv[1])
settings = read_local_env(project / ".env")
info = {
    "CFBundleIdentifier": "local.taskbot.menu" + SUFFIX,
    "CFBundleName": "TaskBot",
    "CFBundleExecutable": "TaskBot",
    "CFBundlePackageType": "APPL",
    "CFBundleShortVersionString": "1.0",
    "LSMinimumSystemVersion": "14.0",
    "LSUIElement": True,
    "TaskBotProjectPath": str(project),
    "TaskBotLaunchdLabel": BOT,
    "TaskBotLogPath": str(LOG_DIR / "tg-inbox.log"),
}
if INSTANCE:
    info["TaskBotDataPath"] = str(SUPPORT)
elif data_dir := settings.get("DATA_DIR"):
    info["TaskBotDataPath"] = str((project / Path(data_dir).expanduser()).resolve())
token, _ = telegram_credentials(settings)
if token and (username := telegram_username(settings)):
    info["TaskBotUsername"] = username
if card_url := settings.get("TASKBOT_CARD_URL"):
    info["TaskBotCardURL"] = card_url
with Path(sys.argv[2]).open("wb") as output:
    plistlib.dump(info, output)
PY

codesign --force --sign - "$APP"
print "Собрано. $APP"
