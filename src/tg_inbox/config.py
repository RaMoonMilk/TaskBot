import json
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from .session_model import validate_session_model

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
DEFAULT_PROJECT = os.getenv("TASKBOT_PROJECT", "").strip() or "inbox"
REPORT_PROJECT = os.getenv("TASKBOT_REPORT_PROJECT", "").strip()
ADOPT_PROJECTS = tuple(x.strip() for x in os.getenv("TASKBOT_ADOPT_PROJECTS", "").split(",") if x.strip())


@dataclass(frozen=True)
class Config:
    token: str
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
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    owner = os.environ.get("OWNER_USER_ID", "").strip()
    if require_telegram and (not token or not owner.isdigit() or int(owner) <= 0):
        raise SystemExit("Заполни TELEGRAM_BOT_TOKEN и OWNER_USER_ID в .env")
    session_default, session_projects = _load_session_models()
    data_dir = Path(
        os.path.expanduser(os.environ.get("DATA_DIR", "~/Library/Application Support/TaskBot"))
    )
    data_dir.mkdir(parents=True, exist_ok=True)
    searches = json.loads(os.getenv("TASKBOT_PR_SEARCH") or "{}")
    if not isinstance(searches, dict) or not all(isinstance(v, str) for v in searches.values()):
        raise ValueError("TASKBOT_PR_SEARCH must map project names to search strings")
    return Config(
        token=token,
        owner_id=int(owner) if owner.isdigit() else 0,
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
