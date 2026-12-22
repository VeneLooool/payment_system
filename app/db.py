import sqlite3
from datetime import datetime

from app import config


def get_conn():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS payments ("
        "id TEXT PRIMARY KEY, user_id TEXT NOT NULL, amount TEXT NOT NULL, "
        "description TEXT, status TEXT NOT NULL, cancel_reason TEXT, "
        "subscription_id TEXT, refunded_amount TEXT, created_at TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()


def insert_payment(payment_id, user_id, amount, description, status, subscription_id=None):
    conn = get_conn()
    conn.execute(
        "INSERT INTO payments (id, user_id, amount, description, status, subscription_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (payment_id, user_id, amount, description, status, subscription_id, datetime.now().isoformat()),
    )
    conn.commit()
    conn.close()


def get_payment(payment_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_pending_payments():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM payments WHERE status = 'pending'").fetchall()
    conn.close()
    return [dict(row) for row in rows]


def set_payment_status(payment_id, status, cancel_reason=None):
    conn = get_conn()
    conn.execute(
        "UPDATE payments SET status = ?, cancel_reason = ? WHERE id = ?",
        (status, cancel_reason, payment_id),
    )
    conn.commit()
    conn.close()


def set_refunded_amount(payment_id, refunded_amount):
    conn = get_conn()
    conn.execute(
        "UPDATE payments SET refunded_amount = ? WHERE id = ?",
        (refunded_amount, payment_id),
    )
    conn.commit()
    conn.close()
