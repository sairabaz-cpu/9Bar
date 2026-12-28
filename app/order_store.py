import os
import sqlite3
import hashlib
import json

from pathlib import Path
from datetime import datetime, timezone


ALLOWED_STATUSES = ("sending", "sent", "failed", "unknown")
ALLOWED_ORDER_TYPES = ("resto", "delivery")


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
                telegram_user_id INTEGER,
                order_type TEXT NOT NULL DEFAULT 'resto',

                status TEXT NOT NULL DEFAULT 'sending',

                external_uuid TEXT,
                external_number TEXT,

                error_message TEXT,

                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        columns = {
            row["name"]
            for row in db.execute("PRAGMA table_info(order_attempts)")
        }
        if "telegram_user_id" not in columns:
            db.execute(
                "ALTER TABLE order_attempts ADD COLUMN telegram_user_id INTEGER"
            )
        if "order_type" not in columns:
            db.execute(
                "ALTER TABLE order_attempts "
                "ADD COLUMN order_type TEXT NOT NULL DEFAULT 'resto'"
            )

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


def _check_existing(
    existing,
    digest: str,
    telegram_user_id: int,
    order_type: str,
) -> None:
    if existing["telegram_user_id"] != telegram_user_id:
        raise ValueError("Этот ключ уже использован для другого заказа")
    if existing["payload_hash"] != digest:
        raise ValueError("Этот ключ уже использован для другого заказа")
    if existing["order_type"] != order_type:
        raise ValueError("Этот ключ уже использован для другого заказа")


def create_attempt(
    request_key: str,
    order_uuid: str,
    order_payload: dict,
    telegram_user_id: int,
    order_type: str = "resto",
):
    """
    Регистрирует попытку отправки.
    Повторный request_key не создаёт новую запись.
    """

    if order_type not in ALLOWED_ORDER_TYPES:
        raise ValueError("Недопустимый тип заказа")

    ensure_schema()

    now = datetime.now(timezone.utc).isoformat()
    digest = payload_hash(order_payload)

    with _connect() as db:
        # BEGIN IMMEDIATE сериализует одновременные попытки с одним ключом:
        # вторая дождётся коммита первой и вернёт существующую запись.
        db.execute("BEGIN IMMEDIATE")

        existing = db.execute(
            """
            SELECT * FROM order_attempts
            WHERE request_key = ?
            """,
            (request_key,)
        ).fetchone()

        if existing:
            _check_existing(existing, digest, telegram_user_id, order_type)
            return dict(existing), False

        try:
            db.execute(
                """
                INSERT INTO order_attempts (
                    request_key,
                    order_uuid,
                    payload_hash,
                    telegram_user_id,
                    order_type,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, 'sending', ?, ?)
                """,
                (
                    request_key,
                    order_uuid,
                    digest,
                    telegram_user_id,
                    order_type,
                    now,
                    now
                )
            )
        except sqlite3.IntegrityError:
            existing = db.execute(
                """
                SELECT * FROM order_attempts
                WHERE request_key = ?
                """,
                (request_key,)
            ).fetchone()
            if existing is None:
                raise
            _check_existing(existing, digest, telegram_user_id, order_type)
            return dict(existing), False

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
    if status not in ALLOWED_STATUSES:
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


def list_attempts(
    status: str | None = None,
    limit: int = 100,
    order_type: str | None = None,
) -> list[dict]:
    ensure_schema()

    if status is not None and status not in ALLOWED_STATUSES:
        raise ValueError("Недопустимый статус заказа")
    if order_type is not None and order_type not in ALLOWED_ORDER_TYPES:
        raise ValueError("Недопустимый тип заказа")

    limit = max(1, min(int(limit), 500))

    conditions = []
    params: list = []
    if status is not None:
        conditions.append("status = ?")
        params.append(status)
    if order_type is not None:
        conditions.append("order_type = ?")
        params.append(order_type)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    with _connect() as db:
        rows = db.execute(
            f"""
            SELECT * FROM order_attempts
            {where}
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (*params, limit)
        ).fetchall()

        return [dict(row) for row in rows]
