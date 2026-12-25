"""Persistent personal checklists, stored independently from work tasks."""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class PersonalLists:
    def __init__(self, path: str | Path):
        self.path = path
        # Личное храним отдельно от рабочих задач, файл создаётся только для владельца.
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS personal_lists (
                    id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL,
                    position INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS personal_list_items (
                    id INTEGER PRIMARY KEY,
                    list_id INTEGER NOT NULL REFERENCES personal_lists(id) ON DELETE CASCADE,
                    text TEXT NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
                    position INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS personal_items_order
                    ON personal_list_items(list_id, position, id);
            """)

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _text(value, name):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a non-empty string")
        value = value.strip()
        if len(value) > 1000:
            raise ValueError(f"{name} must be at most 1000 characters")
        return value

    @staticmethod
    def _id(value):
        if type(value) is not int or value <= 0:
            raise ValueError("id must be a positive integer")
        return value

    @staticmethod
    def _item(row):
        item = dict(row)
        item["done"] = bool(item["done"])
        return item

    def create_list(self, title):
        title = self._text(title, "title")
        with self._connect() as conn:
            row = conn.execute("""
                INSERT INTO personal_lists(title, position)
                SELECT ?, COALESCE(MAX(position), -1) + 1 FROM personal_lists
                RETURNING id, title, position
            """, (title,)).fetchone()
            return dict(row)

    def get_lists(self):
        with self._connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT id, title, position FROM personal_lists ORDER BY position, id"
            )]

    def get_list(self, list_id):
        list_id = self._id(list_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, title, position FROM personal_lists WHERE id = ?", (list_id,)
            ).fetchone()
            if row is None:
                return None
            result = dict(row)
            result["items"] = [self._item(item) for item in conn.execute(
                "SELECT id, list_id, text, done, position FROM personal_list_items "
                "WHERE list_id = ? ORDER BY position, id", (list_id,)
            )]
            return result

    def add_item(self, list_id, text):
        list_id = self._id(list_id)
        text = self._text(text, "text")
        with self._connect() as conn:
            if conn.execute("SELECT 1 FROM personal_lists WHERE id = ?", (list_id,)).fetchone() is None:
                raise LookupError("list not found")
            row = conn.execute("""
                INSERT INTO personal_list_items(list_id, text, position)
                SELECT ?, ?, COALESCE(MAX(position), -1) + 1
                FROM personal_list_items WHERE list_id = ?
                RETURNING id, list_id, text, done, position
            """, (list_id, text, list_id)).fetchone()
            return self._item(row)

    def set_item_done(self, item_id, done):
        item_id = self._id(item_id)
        if type(done) is not bool:
            raise ValueError("done must be a boolean")
        with self._connect() as conn:
            row = conn.execute("""
                UPDATE personal_list_items SET done = ? WHERE id = ?
                RETURNING id, list_id, text, done, position
            """, (int(done), item_id)).fetchone()
            if row is None:
                raise LookupError("item not found")
            return self._item(row)
