from contextlib import nullcontext
import sqlite3
import time
from pathlib import Path

from .config import DEFAULT_PROJECT, REPORT_PROJECT

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_turns (
  id INTEGER PRIMARY KEY,
  project TEXT NOT NULL,
  request_id TEXT NOT NULL,
  text TEXT NOT NULL,
  reply TEXT NOT NULL,
  tasks TEXT NOT NULL,
  UNIQUE(project, request_id)
);
CREATE INDEX IF NOT EXISTS chat_project_id ON chat_turns(project, id);
CREATE TABLE IF NOT EXISTS chat_images (
  id INTEGER PRIMARY KEY,
  turn_id INTEGER NOT NULL REFERENCES chat_turns(id),
  name TEXT NOT NULL UNIQUE,
  digest TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_images_turn ON chat_images(turn_id, id);
CREATE TABLE IF NOT EXISTS task_images (
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  image_id INTEGER NOT NULL REFERENCES chat_images(id),
  PRIMARY KEY(task_id, image_id)
);
CREATE TABLE IF NOT EXISTS messages (
  id         INTEGER PRIMARY KEY,
  author     TEXT NOT NULL,
  is_owner   INTEGER NOT NULL DEFAULT 0,  -- 1 = владелец написал боту сам (правка списка), 0 = пересылка
  text       TEXT NOT NULL,
  date       INTEGER NOT NULL,
  processed  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tasks (
  id         INTEGER PRIMARY KEY,
  title      TEXT NOT NULL,
  details    TEXT NOT NULL DEFAULT '',
  due        TEXT NOT NULL DEFAULT '',
  status     TEXT NOT NULL DEFAULT 'open',  -- open | done | dropped
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  closed_at  INTEGER
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
-- PR задачи, собранные из переписки, сессий агентов и GitHub
CREATE TABLE IF NOT EXISTS task_prs (
  task_id    INTEGER NOT NULL,
  repo       TEXT NOT NULL,
  number     INTEGER NOT NULL,
  url        TEXT NOT NULL,
  title      TEXT NOT NULL DEFAULT '',
  state      TEXT NOT NULL DEFAULT '',   -- OPEN | MERGED | CLOSED
  source     TEXT NOT NULL DEFAULT '',   -- chat | session | github
  card_key   TEXT,                       -- NULL до сбора, '' если связь неоднозначна или отсутствует
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (task_id, repo, number)
);
-- Локальные документы веб-панели, отдельно от карточек и ссылок в Telegram.
CREATE TABLE IF NOT EXISTS task_reports (
  task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
  html TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_artifacts (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  path TEXT NOT NULL,
  label TEXT NOT NULL,
  UNIQUE(task_id, path)
);
-- Адрес карточки по ключу
CREATE TABLE IF NOT EXISTS card_urls (key TEXT PRIMARY KEY, url TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ping_watches (
  id INTEGER PRIMARY KEY,
  message TEXT NOT NULL,
  conditions TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS chat_pings (
  turn_id INTEGER NOT NULL REFERENCES chat_turns(id),
  watch_id INTEGER NOT NULL REFERENCES ping_watches(id),
  action TEXT NOT NULL,
  PRIMARY KEY(turn_id, watch_id)
);
CREATE INDEX IF NOT EXISTS chat_pings_watch ON chat_pings(watch_id);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY,
  event_key TEXT NOT NULL,
  message TEXT NOT NULL,
  url TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  read_at INTEGER,
  retry_telegram INTEGER NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS notifications_event ON notifications(event_key);
-- Топик в личке с ботом ↔ проект
CREATE TABLE IF NOT EXISTS project_topics (thread_id INTEGER PRIMARY KEY, project TEXT NOT NULL UNIQUE);
"""


class DB:
    def __init__(self, path: Path | str):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        project_default = self.conn.execute("SELECT quote(?)", (DEFAULT_PROJECT,)).fetchone()[0]
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(tasks)")}
        if "agent" not in cols:
            # JSON привязки к вкладке Orca: {handle, tab_id, worktree_id, worktree_name}
            self.conn.execute("ALTER TABLE tasks ADD COLUMN agent TEXT")
        if "session_id" not in cols:
            # ID сохранённой сессии Codex или прежнего диалога Claude
            self.conn.execute("ALTER TABLE tasks ADD COLUMN session_id TEXT")
            self.conn.commit()
        if "card" not in cols:
            # Ключи и ссылки на карточки через пробел
            self.conn.execute("ALTER TABLE tasks ADD COLUMN card TEXT NOT NULL DEFAULT ''")
            self.conn.commit()
        if "project" not in cols:
            self.conn.execute(f"ALTER TABLE tasks ADD COLUMN project TEXT NOT NULL DEFAULT {project_default}")
            self.conn.commit()
        if "worktree" not in cols:
            # Рабочая копия задачи (путь git worktree); пусто — основная копия репозитория
            self.conn.execute("ALTER TABLE tasks ADD COLUMN worktree TEXT NOT NULL DEFAULT ''")
            self.conn.commit()
        if "project" not in {r["name"] for r in self.conn.execute("PRAGMA table_info(messages)")}:
            self.conn.execute(f"ALTER TABLE messages ADD COLUMN project TEXT NOT NULL DEFAULT {project_default}")
            self.conn.commit()
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if "card_key" not in {r["name"] for r in self.conn.execute("PRAGMA table_info(task_prs)")}:
                self.conn.execute("ALTER TABLE task_prs ADD COLUMN card_key TEXT")
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(tasks)")}
            # Старые задачи сохраняют прежнее поведение. Новые получают снимок настройки
            # при вставке, включая задачи от уже запущенного Telegram-процесса.
            for column in ("auto_enabled", "auto_pending"):
                if column not in cols:
                    self.conn.execute(f"ALTER TABLE tasks ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
            self.conn.execute("""
                CREATE TRIGGER IF NOT EXISTS task_auto_default AFTER INSERT ON tasks
                BEGIN
                    UPDATE tasks SET auto_enabled=COALESCE(
                        (SELECT json_extract(value, '$.auto_default') FROM settings WHERE key='onboarding'), 1
                    ) WHERE id=NEW.id;
                END
            """)
            for column in ("report_id", "target_id"):
                if column not in cols:
                    self.conn.execute(f"ALTER TABLE tasks ADD COLUMN {column} TEXT")
            self.conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS tasks_report_id ON tasks(report_id)")

    # --- сообщения ---
    def add_message(self, author: str, text: str, date: int, is_owner: bool, project: str = DEFAULT_PROJECT) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO messages(author, is_owner, text, date, project) VALUES (?, ?, ?, ?, ?)",
                (author, int(is_owner), text, date, project),
            )

    def pending_messages(self, project: str | None = None) -> list[sqlite3.Row]:
        """Неразобранные сообщения; без проекта — все."""
        return self.conn.execute(
            "SELECT * FROM messages WHERE processed = 0 AND (?1 IS NULL OR project = ?1) ORDER BY date, id", (project,)
        ).fetchall()

    def mark_processed(self, ids: list[int]) -> None:
        with self.conn:
            self.conn.executemany("UPDATE messages SET processed = 1 WHERE id = ?", [(i,) for i in ids])

    # --- задачи ---
    def open_tasks(self, project: str | None = None) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM tasks WHERE status = 'open' AND (?1 IS NULL OR project = ?1) ORDER BY id", (project,)
        ).fetchall()

    def closed_tasks(self, limit: int = 10, project: str | None = None) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM tasks WHERE status != 'open' AND (?2 IS NULL OR project = ?2) ORDER BY closed_at DESC LIMIT ?1",
            (limit, project),
        ).fetchall()

    def closed_since(self, ts: int, project: str | None = None) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM tasks WHERE status = 'done' AND closed_at >= ?1 AND (?2 IS NULL OR project = ?2) ORDER BY closed_at",
            (ts, project),
        ).fetchall()

    def all_tasks(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM tasks ORDER BY status = 'open' DESC, COALESCE(closed_at, updated_at) DESC"
        ).fetchall()

    def edit_task(self, task_id: int, title: str, details: str, due: str, project: str) -> None:
        """Ручная правка из веба: поля заменяются целиком."""
        with self.conn:
            self.conn.execute(
                "UPDATE tasks SET title = ?, details = ?, due = ?, project = ?, updated_at = ? WHERE id = ?",
                (title, details, due, project, int(time.time()), task_id),
            )

    def get_task(self, task_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()

    def current_project(self) -> str:
        return self.get_setting("current_project") or DEFAULT_PROJECT

    def _task_write(self):
        # В чате все изменения и ответ фиксируются одной транзакцией.
        return nullcontext() if self.conn.in_transaction else self.conn

    def create_task(self, title: str, details: str, due: str, project: str | None = None) -> int:
        """Без явного проекта задача попадает в проект, выбранный сейчас в панели; бот проект передаёт всегда."""
        now = int(time.time())
        with self._task_write():
            cur = self.conn.execute(
                "INSERT INTO tasks(title, details, due, project, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (title, details, due, project or self.current_project(), now, now),
            )
        return cur.lastrowid

    def get_or_create_report_task(self, project: str, report_id: str, target_id: str, title: str) -> sqlite3.Row:
        now = int(time.time())
        with self.conn:
            self.conn.execute(
                """INSERT INTO tasks(project, report_id, target_id, title, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(report_id) DO NOTHING""",
                (project, report_id, target_id, title, now, now),
            )
            return self.conn.execute("SELECT * FROM tasks WHERE report_id = ?", (report_id,)).fetchone()

    def update_task(self, task_id: int, title: str | None, add_details: str | None, due: str | None) -> None:
        task = self.get_task(task_id)
        if task is None:
            return
        details = task["details"]
        if add_details:
            details = f"{details}\n{add_details}".strip()
        with self._task_write():
            self.conn.execute(
                "UPDATE tasks SET title = ?, details = ?, due = ?, updated_at = ? WHERE id = ?",
                (title or task["title"], details, task["due"] if due is None else due, int(time.time()), task_id),
            )

    def set_status(self, task_id: int, status: str) -> None:
        closed_at = None if status == "open" else int(time.time())
        with self._task_write():
            self.conn.execute(
                "UPDATE tasks SET status = ?, closed_at = ?, updated_at = ? WHERE id = ?",
                (status, closed_at, int(time.time()), task_id),
            )

    def set_card(self, task_id: int, card: str) -> None:
        with self._task_write():
            self.conn.execute("UPDATE tasks SET card = ?, updated_at = ? WHERE id = ?", (card, int(time.time()), task_id))

    def bind_report(self, task_id: int, report_id: str, session_id: str, project: str = REPORT_PROJECT) -> bool:
        if not project:
            return False
        with self.conn:
            result = self.conn.execute(
                """UPDATE tasks SET session_id = ?
                   WHERE id = ? AND report_id = ? AND project = ? AND status = 'open'
                     AND (session_id IS NULL OR session_id = ?)
                     AND NOT EXISTS (SELECT 1 FROM tasks AS other
                         WHERE other.id != ? AND other.session_id = ? AND other.status = 'open')""",
                (session_id, task_id, report_id, project, session_id, task_id, session_id),
            )
            return result.rowcount == 1

    def set_session(self, task_id: int, session_id: str | None) -> None:
        with self.conn:
            self.conn.execute("UPDATE tasks SET session_id = ? WHERE id = ?", (session_id, task_id))

    def set_worktree(self, task_id: int, path: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE tasks SET worktree = ? WHERE id = ?", (path, task_id))

    def set_agent(self, task_id: int, agent: str | None) -> None:
        with self.conn:
            self.conn.execute("UPDATE tasks SET agent = ? WHERE id = ?", (agent, task_id))

    # --- ссылки задач ---
    def put_artifact(self, task_id: int, path: str, label: str | None) -> sqlite3.Row:
        with self.conn:
            return self.conn.execute(
                "INSERT INTO task_artifacts(task_id,path,label) VALUES (?,?,?) "
                "ON CONFLICT(task_id,path) DO UPDATE SET label=coalesce(?,task_artifacts.label) RETURNING *",
                (task_id, path, label or Path(path).stem, label),
            ).fetchone()

    def task_artifacts(self, task_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT id,task_id,label FROM task_artifacts WHERE task_id=? ORDER BY id", (task_id,),
        ).fetchall()

    def get_artifact(self, task_id: int, artifact_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM task_artifacts WHERE task_id=? AND id=?", (task_id, artifact_id),
        ).fetchone()

    def task_prs(self, task_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM task_prs WHERE task_id = ? ORDER BY state = 'OPEN' DESC, number DESC", (task_id,)
        ).fetchall()

    def upsert_pr(self, task_id: int, pr: dict, source: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO task_prs(task_id, repo, number, url, title, state, source, card_key, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(task_id, repo, number) DO UPDATE SET "
                "url = excluded.url, title = excluded.title, state = excluded.state, "
                "card_key = COALESCE(excluded.card_key, task_prs.card_key), updated_at = excluded.updated_at",
                (task_id, pr["repo"], pr["number"], pr["url"], pr["title"], pr["state"],
                 source, pr.get("card_key"), int(time.time())),
            )

    def card_urls(self) -> dict[str, str]:
        return {r["key"]: r["url"] for r in self.conn.execute("SELECT * FROM card_urls")}

    def set_card_url(self, key: str, url: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO card_urls(key, url) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET url = excluded.url",
                (key, url),
            )

    # --- топики ---
    def topics(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM project_topics ORDER BY project").fetchall()

    def set_topic(self, project: str, thread_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO project_topics(thread_id, project) VALUES (?, ?) "
                "ON CONFLICT(project) DO UPDATE SET thread_id = excluded.thread_id",
                (thread_id, project),
            )

    def topic_project(self, thread_id: int | None) -> str | None:
        row = self.conn.execute("SELECT project FROM project_topics WHERE thread_id = ?", (thread_id,)).fetchone()
        return row["project"] if row else None

    def project_topic(self, project: str) -> int | None:
        row = self.conn.execute("SELECT thread_id FROM project_topics WHERE project = ?", (project,)).fetchone()
        return row["thread_id"] if row else None

    # --- настройки ---
    def get_setting(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def hub_agents(self) -> dict[str, str]:
        """{проект: JSON вкладки его оркестратора}."""
        rows = self.conn.execute("SELECT key, value FROM settings WHERE key LIKE 'hub.%.agent'")
        return {r["key"][len("hub."):-len(".agent")]: r["value"] for r in rows}

    def set_setting(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
