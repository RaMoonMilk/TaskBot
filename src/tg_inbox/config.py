import io
import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

from .instance import INSTANCE, SUPPORT
from .session_model import validate_session_model

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
TOKEN_PATTERN = re.compile(r"[0-9]{5,}:[A-Za-z0-9_-]{24,}")
USERNAME_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_]{4,31}")
TELEGRAM_KEYS = {"TELEGRAM_BOT_TOKEN", "OWNER_USER_ID", "BOT_USERNAME"}


def read_env_bytes(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return b""
    with os.fdopen(fd, "rb") as settings:
        if not stat.S_ISREG(os.fstat(settings.fileno()).st_mode):
            raise ValueError(".env должен быть обычным файлом.")
        return settings.read()


def read_local_env(path: Path, *, interpolate: bool = False) -> dict[str, str | None]:
    return dotenv_values(stream=io.StringIO(read_env_bytes(path).decode()), interpolate=interpolate)


def telegram_credentials(values: dict[str, str | None]) -> tuple[str, int]:
    token = (values.get("TELEGRAM_BOT_TOKEN") or "").strip()
    owner = (values.get("OWNER_USER_ID") or "").strip()
    if not (TOKEN_PATTERN.fullmatch(token) and owner.isascii() and owner.isdecimal()):
        return "", 0
    try:
        owner_id = int(owner)
    except ValueError:
        return "", 0
    return (token, owner_id) if owner_id > 0 else ("", 0)


def telegram_username(values: dict[str, str | None]) -> str:
    username = (values.get("BOT_USERNAME") or "").strip().removeprefix("@")
    return username if USERNAME_PATTERN.fullmatch(username) else ""


def _configure_environment() -> None:
    if INSTANCE:
        local_settings = TELEGRAM_KEYS | {"DATA_DIR", "WEB_PORT", "GH_OWNER"}
        for key in tuple(os.environ):
            if key.startswith("TASKBOT_") or key in local_settings:
                del os.environ[key]
    try:
        settings = read_local_env(ENV_PATH, interpolate=not INSTANCE)
    except (OSError, ValueError):
        raise SystemExit("Проверь локальный файл .env в папке TaskBot.") from None
    for key, value in settings.items():
        if value is not None and key not in TELEGRAM_KEYS:
            os.environ.setdefault(key, value)


_configure_environment()
DEFAULT_PROJECT = os.getenv("TASKBOT_PROJECT", "").strip() or "inbox"
REPORT_PROJECT = os.getenv("TASKBOT_REPORT_PROJECT", "").strip()
ADOPT_PROJECTS = tuple(x.strip() for x in os.getenv("TASKBOT_ADOPT_PROJECTS", "").split(",") if x.strip())


@dataclass(frozen=True)
class Config:
    token: str = field(repr=False)
    owner_id: int
    data_dir: Path
    codex_bin: str
    codex_model: str
    digest_hour: int
    batch_delay_sec: float
    card_url: str
    gh_bin: str
    gh_owner: str
    pr_search: dict[str, str]  # проект → запрос открытых PR; проекта нет — PR у него не показываем
    session_default: tuple[str, str]
    session_projects: dict[str, tuple[str, str]]


def _load_session_models() -> tuple[tuple[str, str], dict[str, tuple[str, str]]]:
    from .orca import CODEX_SESSION_EFFORT, CODEX_SESSION_MODEL

    default = validate_session_model(
        os.getenv("TASKBOT_SESSION_MODEL", "").strip() or CODEX_SESSION_MODEL,
        os.getenv("TASKBOT_SESSION_EFFORT", "").strip() or CODEX_SESSION_EFFORT,
    )
    setting = "TASKBOT_PROJECT_MODELS"
    try:
        raw = json.loads(os.getenv(setting) or "{}")
    except ValueError:
        raise ValueError(f"{setting}: укажи JSON-объект с настройками проектов.") from None
    if not isinstance(raw, dict):
        raise ValueError(f"{setting}: укажи JSON-объект с настройками проектов.")
    projects = {}
    for project, profile in raw.items():
        if not project.strip() or not isinstance(profile, dict) or profile.keys() - {"model", "effort"}:
            raise ValueError(f"{setting}: укажи имя проекта и поля model или effort.")
        projects[project] = validate_session_model(
            profile.get("model", default[0]), profile.get("effort", default[1]), setting,
        )
    return default, projects


def personal_binary() -> str:
    return os.environ.get("GH_BIN", "gh")


def load(require_telegram=True) -> Config:
    token, owner_id = telegram_credentials(read_local_env(ENV_PATH))
    if require_telegram and not token:
        raise SystemExit("Подключи Telegram через ./install --telegram в папке TaskBot.")
    session_default, session_projects = _load_session_models()
    data_dir = SUPPORT if INSTANCE else Path(
        os.path.expanduser(os.environ.get("DATA_DIR", "~/Library/Application Support/TaskBot"))
    )
    data_dir.mkdir(parents=True, exist_ok=True)
    searches = json.loads(os.getenv("TASKBOT_PR_SEARCH") or "{}")
    if not isinstance(searches, dict) or not all(isinstance(v, str) for v in searches.values()):
        raise ValueError("TASKBOT_PR_SEARCH must map project names to search strings")
    return Config(
        token=token,
        owner_id=owner_id,
        data_dir=data_dir,
        codex_bin=os.environ.get("CODEX_BIN", "codex"),
        codex_model=os.environ.get("CODEX_MODEL", ""),
        digest_hour=int(os.environ.get("DIGEST_HOUR", "9")),
        batch_delay_sec=float(os.environ.get("BATCH_DELAY_SEC", "3")),
        card_url=os.getenv("TASKBOT_CARD_URL", ""),
        gh_bin=os.path.expanduser(personal_binary()),
        gh_owner=os.getenv("GH_OWNER", "").strip(),
        pr_search=searches,
        session_default=session_default,
        session_projects=session_projects,
    )
