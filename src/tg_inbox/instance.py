"""An installation ID belongs to one folder. Never infer it from shell variables."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
MARKER = ROOT / ".taskbot-instance"


def read_instance(path):
    if path.is_symlink():
        raise ValueError("Недопустимая ссылка на профиль TaskBot.")
    if not path.exists():
        return ""
    if not path.is_file():
        raise ValueError("Проверь файл профиля TaskBot.")
    value = path.read_text().strip()
    if not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("Повреждён идентификатор установки TaskBot.")
    return value


INSTANCE = read_instance(MARKER)
SUFFIX = "-" + INSTANCE if INSTANCE else ""
SUPPORT = Path.home() / "Library/Application Support" / ("TaskBot" + SUFFIX)
LOG_DIR = Path.home() / "Library/Logs" / ("TaskBot" + SUFFIX)
WEB = "local.taskbot.web" + SUFFIX
BOT = "local.taskbot.bot" + SUFFIX
