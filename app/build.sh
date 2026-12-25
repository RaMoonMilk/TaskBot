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
import os
import plistlib
import sys
from pathlib import Path

from dotenv import load_dotenv

project = Path(sys.argv[1])
load_dotenv(project / ".env")
info = {
    "CFBundleIdentifier": "local.taskbot.menu",
    "CFBundleName": "TaskBot",
    "CFBundleExecutable": "TaskBot",
    "CFBundlePackageType": "APPL",
    "CFBundleShortVersionString": "1.0",
    "LSMinimumSystemVersion": "14.0",
    "LSUIElement": True,
    "TaskBotProjectPath": str(project),
}
if data_dir := os.environ.get("DATA_DIR"):
    info["TaskBotDataPath"] = str((project / Path(data_dir).expanduser()).resolve())
if username := os.environ.get("BOT_USERNAME", "").strip().lstrip("@"):
    info["TaskBotUsername"] = username
if card_url := os.environ.get("TASKBOT_CARD_URL"):
    info["TaskBotCardURL"] = card_url
with Path(sys.argv[2]).open("wb") as output:
    plistlib.dump(info, output)
PY

codesign --force --sign - "$APP"
print "Собрано. $APP"
