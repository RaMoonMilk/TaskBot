"""Состояние дочерних сессий Codex в локальной истории."""

import sqlite3
from contextlib import closing

from . import sessions


def counts(session_id: str) -> dict | None:
    if not sessions.SESSION_RE.fullmatch(session_id):
        return None
    index = sessions.CODEX_HOME / "state_5.sqlite"
    history = sessions.CODEX_HOME / "thread_history_1.sqlite"
    if not index.is_file() or not history.is_file():
        return None
    try:
        with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=.2)) as conn:
            conn.execute("ATTACH DATABASE ? AS history", (history.as_uri() + "?mode=ro",))
            total, running = conn.execute("""
                SELECT count(*), count(*) FILTER (WHERE (
                    SELECT status FROM history.thread_turns
                     WHERE thread_id = child_thread_id ORDER BY rollout_ordinal DESC LIMIT 1
                ) = 'inProgress')
                FROM thread_spawn_edges WHERE parent_thread_id = ?
            """, (session_id,)).fetchone()
    except sqlite3.Error:
        return None
    return {"running": running, "total": total} if total else None
