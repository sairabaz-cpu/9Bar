import os
import sqlite3
import hashlib
import json

from pathlib import Path
from datetime import datetime, timezone


def _db_path() -> Path:
    return Path(
        os.getenv(
            "ADMIN_DB_PATH",
            "./data/9bar_admin.sqlite3"
        )
    )


def _connect():
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        str(path),
        timeout=15
    )
    connection.row_factory = sqlite3.Row

    return connection


def ensure_schema():
    """Создаёт таблицу для безопасного учёта заказов."""

    with _connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS order_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,

                request_key TEXT NOT NULL UNIQUE,
                order_uuid TEXT NOT NULL UNIQUE,

                payload_hash TEXT NOT NULL,

                status TEXT NOT NULL DEFAULT 'sending',

                external_uuid TEXT,
                external_number TEXT,

                error_message TEXT,

                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        db.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_order_attempts_status
            ON order_attempts(status)
        """)

        db.commit()


def payload_hash(payload: dict) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")

    return hashlib.sha256(encoded).hexdigest()


def create_attempt(
    request_key: str,
    order_uuid: str,
    order_payload: dict
):
    """
    Регистрирует попытку отправки.
    Повторный request_key не создаёт новую запись.
    """

    ensure_schema()

    now = datetime.now(timezone.utc).isoformat()
    digest = payload_hash(order_payload)

    with _connect() as db:
        existing = db.execute(
            """
            SELECT * FROM order_attempts
            WHERE request_key = ?
            """,
            (request_key,)
        ).fetchone()

        if existing:
            if existing["payload_hash"] != digest:
                raise ValueError(
                    "Этот ключ уже использован для другого заказа"
                )

            return dict(existing), False

        db.execute(
            """
            INSERT INTO order_attempts (
                request_key,
                order_uuid,
                payload_hash,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, 'sending', ?, ?)
            """,
            (
                request_key,
                order_uuid,
                digest,
                now,
                now
            )
        )

        db.commit()

        row = db.execute(
            """
            SELECT * FROM order_attempts
            WHERE request_key = ?
            """,
            (request_key,)
        ).fetchone()

        return dict(row), True


def update_attempt(
    order_uuid: str,
    status: str,
    external_uuid=None,
    external_number=None,
    error_message=None
):
    allowed = {
        "sending",
        "sent",
        "failed",
        "unknown"
    }

    if status not in allowed:
        raise ValueError("Недопустимый статус заказа")

    now = datetime.now(timezone.utc).isoformat()

    with _connect() as db:
        db.execute(
            """
            UPDATE order_attempts
            SET
                status = ?,
                external_uuid = ?,
                external_number = ?,
                error_message = ?,
                updated_at = ?
            WHERE order_uuid = ?
            """,
            (
                status,
                external_uuid,
                external_number,
                error_message,
                now,
                order_uuid
            )
        )

        db.commit()


def get_attempt(order_uuid: str):
    ensure_schema()

    with _connect() as db:
        row = db.execute(
            """
            SELECT * FROM order_attempts
            WHERE order_uuid = ?
            """,
            (order_uuid,)
        ).fetchone()

        return dict(row) if row else None