"""Managed, separately persisted Codex voice orchestration requests."""

import json
import os
import sqlite3
import stat
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .instance import codex_options

INSTRUCTIONS = (
    "Ты голосовой оркестратор TaskBot. Отвечай кратко по-русски. "
    "Рабочие задачи и их сессии ищи через TaskBot и Orca; "
    "используй orca agent list и orca agent read. Передавай сообщения в другие чаты "
    "только по конкретному поручению пользователя, через orca orchestration send. "
    "Принятие сообщения не означает, что агент прочитал или выполнил его. "
    "Если задача неоднозначна, уточни. Не заявляй, что действие завершено, пока это не подтверждено. "
    "Для личных списков используй локальный API TaskBot; не смешивай их с рабочими карточками.\n\n"
)
MAX_INPUT = 8000


def subprocess_runner(argv, input_text, timeout, cancel_event, cwd):
    """Run without a shell; terminate the child on timeout or cancellation."""
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, cwd=cwd, shell=False,
                            start_new_session=True)
    started = time.monotonic()
    pending = input_text
    try:
        while True:
            if cancel_event.is_set():
                raise InterruptedError("cancelled")
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                raise TimeoutError("timed out")
            try:
                stdout, stderr = proc.communicate(input=pending, timeout=min(0.1, remaining))
                return proc.returncode, stdout, stderr
            except subprocess.TimeoutExpired:
                pending = None
    finally:
        if proc.poll() is None:
            import signal
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()


class VoiceNode:
    def __init__(self, path, cwd, runner=subprocess_runner, timeout=180, codex_bin='codex'):
        self.path = Path(path)
        self.cwd = str(Path(cwd).resolve())
        self.runner = runner
        self.codex_bin = codex_bin
        self.timeout = timeout
        self._serial = threading.Lock()
        self._state_lock = threading.Lock()
        self._cancel = threading.Event()
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.path, flags, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("database must be a regular file")
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS voice_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS voice_requests (
                    id TEXT PRIMARY KEY, input TEXT NOT NULL, persistent INTEGER NOT NULL,
                    status TEXT NOT NULL, stage TEXT NOT NULL, response TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL
                );
                INSERT OR IGNORE INTO voice_settings VALUES ('enabled', '0');
                UPDATE voice_requests SET status='interrupted', stage='Прервано', updated_at=strftime('%s','now')
                    WHERE status IN ('accepted', 'running');
            """)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def set_enabled(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        with self._state_lock:
            with self._db() as db:
                db.execute("UPDATE voice_settings SET value=? WHERE key='enabled'", ('1' if enabled else '0',))
            if not enabled:
                self._cancel.set()
        return self.get_status()

    def get_status(self):
        with self._db() as db:
            rows = dict(db.execute("SELECT key, value FROM voice_settings"))
        return {"enabled": rows.get("enabled") == '1', "has_session": bool(rows.get("session_id"))}

    def history(self):
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM voice_requests ORDER BY created_at, rowid")]

    def get_request(self, request_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM voice_requests WHERE id=?", (request_id,)).fetchone()
        return dict(row) if row else None

    def cancel(self):
        self._cancel.set()

    def _update(self, request_id, status, stage, response='', error=''):
        with self._db() as db:
            db.execute("UPDATE voice_requests SET status=?, stage=?, response=?, error=?, updated_at=? WHERE id=?",
                       (status, stage, response, error, time.time(), request_id))

    def submit(self, text, persistent=False):
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_INPUT:
            raise ValueError("input must contain 1 to 8000 characters")
        if type(persistent) is not bool:
            raise ValueError("persistent must be a boolean")
        request_id = str(uuid.uuid4())
        with self._state_lock:
            if not self.get_status()['enabled']:
                raise RuntimeError("voice node disabled")
            now = time.time()
            with self._db() as db:
                db.execute("INSERT INTO voice_requests VALUES (?, ?, ?, 'accepted', 'Принято', '', '', ?, ?)",
                           (request_id, text.strip(), int(persistent), now, now))
        thread = threading.Thread(target=self._execute, args=(request_id, text.strip(), persistent), daemon=True)
        thread.start()
        return request_id

    def _execute(self, request_id, text, persistent):
        with self._serial:
            with self._state_lock:
                if not self.get_status()['enabled']:
                    self._update(request_id, 'cancelled', 'Отменено', error='disabled')
                    return
                self._cancel.clear()
                self._update(request_id, 'running', 'Выполняется')
            try:
                with self._db() as db:
                    row = db.execute("SELECT value FROM voice_settings WHERE key='session_id'").fetchone()
                session_id = row['value'] if persistent and row else None
                argv = [self.codex_bin, 'exec', '--json', '--model', 'gpt-6.2-sol', '-c', 'model_reasoning_effort="medium"']
                if not persistent:
                    argv.append('--ephemeral')
                if session_id:
                    # The only source is a thread.started from this database's own successful run.
                    session_id = str(uuid.UUID(session_id))
                    argv = [self.codex_bin, 'exec', 'resume', '--json', '--model', 'gpt-6.2-sol', '-c', 'model_reasoning_effort="medium"', session_id]
                argv[1:1] = codex_options()
                code, output, _ = self.runner(argv, INSTRUCTIONS + text.strip(), self.timeout, self._cancel, self.cwd)
                if self._cancel.is_set():
                    raise InterruptedError('cancelled')
                if code != 0:
                    raise RuntimeError('Codex завершился с ошибкой')
                thread_id = None
                messages = []
                completed = False
                for line in output.splitlines():
                    try:
                        event = json.loads(line)
                    except (ValueError, TypeError):
                        continue
                    if not isinstance(event, dict):
                        continue
                    if event.get('type') == 'thread.started':
                        try:
                            thread_id = str(uuid.UUID(event.get('thread_id', '')))
                        except (ValueError, TypeError, AttributeError):
                            raise RuntimeError('Некорректный идентификатор сессии')
                    elif event.get('type') == 'item.completed':
                        item = event.get('item') or {}
                        if isinstance(item, dict) and item.get('type') == 'agent_message' and isinstance(item.get('text'), str):
                            messages.append(item['text'])
                    elif event.get('type') == 'turn.completed':
                        completed = True
                if not completed or not messages:
                    raise RuntimeError('Codex не вернул завершённый ответ')
                if persistent and not session_id and not thread_id:
                    raise RuntimeError('Codex не вернул идентификатор сессии')
                if persistent and not session_id:
                    with self._db() as db:
                        db.execute("INSERT OR REPLACE INTO voice_settings VALUES ('session_id', ?)", (thread_id,))
                self._update(request_id, 'completed', 'Готово', response='\n'.join(messages))
            except InterruptedError:
                self._update(request_id, 'cancelled', 'Отменено', error='cancelled')
            except TimeoutError:
                self._update(request_id, 'timeout', 'Время ожидания истекло', error='timeout')
            except Exception:
                self._update(request_id, 'failed', 'Ошибка', error='Codex не выполнил запрос')
