"""Хранилище настроек и получателей на sqlite3 (без внешних зависимостей)."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from config import DEFAULT_SETTINGS

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    user_id    INTEGER PRIMARY KEY,
    username   TEXT,
    full_name  TEXT,
    is_active  INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS admins (
    user_id    INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)

            # Мягкая миграция с версии с одним общим временем.
            has_morning_time = conn.execute(
                "SELECT 1 FROM settings WHERE key = 'morning_time'"
            ).fetchone()
            if not has_morning_time:
                old_send = conn.execute(
                    "SELECT value FROM settings WHERE key = 'send_time'"
                ).fetchone()
                if old_send:
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES ('morning_time', ?)",
                        (old_send["value"],),
                    )
                old_last = conn.execute(
                    "SELECT value FROM settings WHERE key = 'last_sent'"
                ).fetchone()
                if old_last and old_last["value"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO settings (key, value) "
                        "VALUES ('last_morning', ?)",
                        (old_last["value"],),
                    )

            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (key, str(value)),
                )

    # ---------- настройки ----------

    def get_settings(self) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        data = {key: str(value) for key, value in DEFAULT_SETTINGS.items()}
        data.update({row["key"]: row["value"] for row in rows})
        return data

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )

    # ---------- получатели ----------

    def add_user(
        self, user_id: int, username: str | None = None, full_name: str | None = None
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO users (user_id, username, full_name, is_active) "
                "VALUES (?, ?, ?, 1) "
                "ON CONFLICT(user_id) DO UPDATE SET "
                "username = COALESCE(excluded.username, users.username), "
                "full_name = COALESCE(excluded.full_name, users.full_name), "
                "is_active = 1",
                (user_id, username, full_name),
            )

    def add_user_manual(self, user_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO users (user_id, full_name, is_active) "
                "VALUES (?, 'добавлен вручную', 1) "
                "ON CONFLICT(user_id) DO UPDATE SET is_active = 1",
                (user_id,),
            )

    def remove_user(self, user_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        return cursor.rowcount > 0

    def deactivate_user(self, user_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE users SET is_active = 0 WHERE user_id = ?", (user_id,))

    def list_users(self, active_only: bool = True) -> list[sqlite3.Row]:
        query = "SELECT user_id, username, full_name FROM users"
        if active_only:
            query += " WHERE is_active = 1"
        query += " ORDER BY created_at, user_id"
        with self._connect() as conn:
            return conn.execute(query).fetchall()

    def count_users(self, active_only: bool = True) -> int:
        query = "SELECT COUNT(*) AS n FROM users"
        if active_only:
            query += " WHERE is_active = 1"
        with self._connect() as conn:
            row = conn.execute(query).fetchone()
        return int(row["n"]) if row else 0

    # ---------- администраторы ----------

    def has_admins(self) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM admins").fetchone()
        return bool(row and row["n"])

    def is_admin(self, user_id: int) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM admins WHERE user_id = ?", (user_id,)
            ).fetchone()
        return row is not None

    def add_admin(self, user_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (user_id,)
            )

    def claim_admin_if_empty(self, user_id: int) -> bool:
        """Атомарно назначить админа, если админов ещё нет."""
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO admins (user_id) "
                "SELECT ? WHERE NOT EXISTS (SELECT 1 FROM admins)",
                (user_id,),
            )
        return cursor.rowcount > 0

    def ensure_admins(self, user_ids: set[int]) -> None:
        for user_id in user_ids:
            self.add_admin(user_id)

    def list_admins(self) -> list[int]:
        with self._connect() as conn:
            rows = conn.execute("SELECT user_id FROM admins").fetchall()
        return [int(row["user_id"]) for row in rows]
