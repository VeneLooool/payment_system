import sqlite3
from datetime import datetime, timezone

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
    conn.execute(
        "CREATE TABLE IF NOT EXISTS subscriptions ("
        "id TEXT PRIMARY KEY, user_id TEXT NOT NULL, amount TEXT NOT NULL, "
        "description TEXT, status TEXT NOT NULL, payment_method_id TEXT, "
        "next_charge_at TEXT, failed_attempts INTEGER NOT NULL DEFAULT 0, "
        "created_at TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()


def insert_payment(payment_id, user_id, amount, description, status, subscription_id=None):
    conn = get_conn()
    conn.execute(
        "INSERT INTO payments (id, user_id, amount, description, status, subscription_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (payment_id, user_id, amount, description, status, subscription_id, datetime.now(timezone.utc).isoformat()),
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


def insert_subscription(subscription_id, user_id, amount, description):
    conn = get_conn()
    conn.execute(
        "INSERT INTO subscriptions (id, user_id, amount, description, status, failed_attempts, created_at) "
        "VALUES (?, ?, ?, ?, 'pending', 0, ?)",
        (subscription_id, user_id, amount, description, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()


def get_subscription(subscription_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (subscription_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_payments_for_subscription(subscription_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM payments WHERE subscription_id = ? ORDER BY created_at",
        (subscription_id,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def list_due_subscriptions():
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM subscriptions WHERE status = 'active' AND next_charge_at IS NOT NULL"
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def activate_subscription(subscription_id, payment_method_id, next_charge_at):
    conn = get_conn()
    conn.execute(
        "UPDATE subscriptions SET status = 'active', payment_method_id = ?, "
        "next_charge_at = ?, failed_attempts = 0 WHERE id = ?",
        (payment_method_id, next_charge_at, subscription_id),
    )
    conn.commit()
    conn.close()


def schedule_next_charge(subscription_id, next_charge_at, failed_attempts):
    conn = get_conn()
    conn.execute(
        "UPDATE subscriptions SET next_charge_at = ?, failed_attempts = ? WHERE id = ?",
        (next_charge_at, failed_attempts, subscription_id),
    )
    conn.commit()
    conn.close()


def clear_next_charge(subscription_id):
    conn = get_conn()
    conn.execute("UPDATE subscriptions SET next_charge_at = NULL WHERE id = ?", (subscription_id,))
    conn.commit()
    conn.close()


def stop_subscription(subscription_id, failed_attempts=None):
    conn = get_conn()
    conn.execute(
        "UPDATE subscriptions SET status = 'stopped', next_charge_at = NULL, "
        "failed_attempts = COALESCE(?, failed_attempts) WHERE id = ?",
        (failed_attempts, subscription_id),
    )
    conn.commit()
    conn.close()
