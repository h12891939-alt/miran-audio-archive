
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager

DB_PATH = os.getenv("DATABASE_PATH", "/app/data/miran.db")

PLANS = {
    "daily": {
        "title": "اشتراک روزانه",
        "price": 65000,
        "quota": 2 * 1024**3,
        "duration": 24 * 60 * 60,
    },
    "weekly": {
        "title": "اشتراک هفتگی",
        "price": 150000,
        "quota": 6 * 1024**3,
        "duration": 7 * 24 * 60 * 60,
    },
    "monthly": {
        "title": "اشتراک ماهانه",
        "price": 300000,
        "quota": 50 * 1024**3,
        "duration": 30 * 24 * 60 * 60,
    },
}

SINGLE_PRICE = 50000
SINGLE_MAX_BYTES = 1024**3


@contextmanager
def connection():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with connection() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS orders (
            order_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            plan_key TEXT,
            amount INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            receipt_file_id TEXT,
            created_at INTEGER NOT NULL,
            approved_at INTEGER,
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            plan_key TEXT NOT NULL,
            starts_at INTEGER NOT NULL,
            ends_at INTEGER NOT NULL,
            quota_bytes INTEGER NOT NULL,
            used_bytes INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'queued',
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE INDEX IF NOT EXISTS idx_sub_user
        ON subscriptions(user_id, status, starts_at);
        """)


def save_user(user_id, username=None):
    now = int(time.time())
    with connection() as db:
        db.execute("""
            INSERT INTO users(user_id, username, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET username=excluded.username
        """, (user_id, username, now))


def create_order(user_id, kind, amount, plan_key=None):
    order_id = uuid.uuid4().hex[:12].upper()
    with connection() as db:
        db.execute("""
            INSERT INTO orders
            (order_id, user_id, kind, plan_key, amount, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (order_id, user_id, kind, plan_key, amount, int(time.time())))
    return order_id


def attach_receipt(order_id, file_id):
    with connection() as db:
        cur = db.execute("""
            UPDATE orders
            SET receipt_file_id=?
            WHERE order_id=? AND status='pending'
        """, (file_id, order_id))
        return cur.rowcount == 1


def get_order(order_id):
    with connection() as db:
        row = db.execute(
            "SELECT * FROM orders WHERE order_id=?", (order_id,)
        ).fetchone()
        return dict(row) if row else None


def activate_next_subscription(db, user_id, now):
    row = db.execute("""
        SELECT * FROM subscriptions
        WHERE user_id=? AND status='queued'
        ORDER BY starts_at, id
        LIMIT 1
    """, (user_id,)).fetchone()

    if not row:
        return

    plan = PLANS[row["plan_key"]]
    db.execute("""
        UPDATE subscriptions
        SET status='active', starts_at=?, ends_at=?
        WHERE id=?
    """, (now, now + plan["duration"], row["id"]))


def approve_order(order_id):
    now = int(time.time())

    with connection() as db:
        order = db.execute(
            "SELECT * FROM orders WHERE order_id=?", (order_id,)
        ).fetchone()

        if not order or order["status"] != "pending":
            return False

        db.execute("""
            UPDATE orders
            SET status='approved', approved_at=?
            WHERE order_id=? AND status='pending'
        """, (now, order_id))

        if order["kind"] == "subscription":
            user_id = order["user_id"]

            active = db.execute("""
                SELECT * FROM subscriptions
                WHERE user_id=? AND status='active'
                ORDER BY ends_at DESC LIMIT 1
            """, (user_id,)).fetchone()

            queued = db.execute("""
                SELECT MAX(ends_at) AS last_end
                FROM subscriptions
                WHERE user_id=? AND status='queued'
            """, (user_id,)).fetchone()

            start = now
            if active:
                start = max(start, active["ends_at"])
            if queued and queued["last_end"]:
                start = max(start, queued["last_end"])

            plan = PLANS[order["plan_key"]]
            status = "active" if start == now else "queued"

            db.execute("""
                INSERT INTO subscriptions
                (user_id, plan_key, starts_at, ends_at,
                 quota_bytes, used_bytes, status)
                VALUES (?, ?, ?, ?, ?, 0, ?)
            """, (
                user_id,
                order["plan_key"],
                start,
                start + plan["duration"],
                plan["quota"],
                status,
            ))

        return True


def reject_order(order_id):
    with connection() as db:
        cur = db.execute("""
            UPDATE orders SET status='rejected'
            WHERE order_id=? AND status='pending'
        """, (order_id,))
        return cur.rowcount == 1


def get_subscription_status(user_id):
    now = int(time.time())

    with connection() as db:
        active = db.execute("""
            SELECT * FROM subscriptions
            WHERE user_id=? AND status='active'
            ORDER BY ends_at LIMIT 1
        """, (user_id,)).fetchone()

        if active and (
            active["ends_at"] <= now
            or active["used_bytes"] >= active["quota_bytes"]
        ):
            db.execute("""
                UPDATE subscriptions SET status='expired'
                WHERE id=?
            """, (active["id"],))
            activate_next_subscription(db, user_id, now)
            active = db.execute("""
                SELECT * FROM subscriptions
                WHERE user_id=? AND status='active'
                ORDER BY ends_at LIMIT 1
            """, (user_id,)).fetchone()

        if not active:
            activate_next_subscription(db, user_id, now)
            active = db.execute("""
                SELECT * FROM subscriptions
                WHERE user_id=? AND status='active'
                ORDER BY ends_at LIMIT 1
            """, (user_id,)).fetchone()

        return dict(active) if active else None


def consume_subscription_quota(user_id, amount):
    now = int(time.time())

    with connection() as db:
        active = db.execute("""
            SELECT * FROM subscriptions
            WHERE user_id=? AND status='active'
            ORDER BY ends_at LIMIT 1
        """, (user_id,)).fetchone()

        if not active:
            return False

        remaining = active["quota_bytes"] - active["used_bytes"]

        if active["ends_at"] <= now or amount > remaining:
            return False

        db.execute("""
            UPDATE subscriptions
            SET used_bytes=used_bytes+?
            WHERE id=? AND status='active'
        """, (amount, active["id"]))

        updated = db.execute(
            "SELECT * FROM subscriptions WHERE id=?",
            (active["id"],)
        ).fetchone()

        if (
            updated["used_bytes"] >= updated["quota_bytes"]
            or updated["ends_at"] <= now
        ):
            db.execute("""
                UPDATE subscriptions SET status='expired'
                WHERE id=?
            """, (active["id"],))
            activate_next_subscription(db, user_id, now)

        return True


def get_pending_orders():
    with connection() as db:
        rows = db.execute("""
            SELECT * FROM orders
            WHERE status='pending'
            ORDER BY created_at
        """).fetchall()
        return [dict(row) for row in rows]
                                                             
