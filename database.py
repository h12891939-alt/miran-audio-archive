
import os
import sqlite3
import time
import uuid
from pathlib import Path
from contextlib import contextmanager


DB_PATH = os.getenv("DATABASE_PATH", "/app/data/miran.db")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))

FREE_DOWNLOAD_LIMIT = 2
FREE_MAX_BYTES = 1024**3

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
RESERVATION_TIMEOUT = 6 * 60 * 60


def _connect():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        DB_PATH,
        timeout=30,
        isolation_level=None,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def _transaction():
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _dict(row):
    return dict(row) if row is not None else None


def _cleanup_expired_reservations(conn, now):
    cutoff = now - RESERVATION_TIMEOUT

    conn.execute("""
        UPDATE quota_reservations
        SET status = 'cancelled'
        WHERE status = 'reserved' AND created_at <= ?
    """, (cutoff,))

    conn.execute("""
        UPDATE single_entitlements
        SET status = 'available',
            reservation_token = NULL,
            reserved_at = NULL
        WHERE status = 'reserved' AND reserved_at <= ?
    """, (cutoff,))

    conn.execute("""
        UPDATE free_downloads
        SET status = 'available',
            reservation_token = NULL,
            reserved_at = NULL
        WHERE status = 'reserved' AND reserved_at <= ?
    """, (cutoff,))


def init_db():
    with _transaction() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                created_at INTEGER NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                plan_key TEXT NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                receipt_file_id TEXT,
                created_at INTEGER NOT NULL,
                approved_at INTEGER
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                plan_key TEXT NOT NULL,
                starts_at INTEGER,
                ends_at INTEGER,
                quota_bytes INTEGER NOT NULL,
                used_bytes INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'queued',
                order_id TEXT UNIQUE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS quota_reservations (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                subscription_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'reserved',
                created_at INTEGER NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS single_entitlements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT NOT NULL UNIQUE,
                user_id INTEGER NOT NULL,
                max_bytes INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'available',
                reservation_token TEXT,
                reserved_at INTEGER,
                used_at INTEGER
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS free_downloads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                max_bytes INTEGER NOT NULL DEFAULT 1073741824,
                status TEXT NOT NULL DEFAULT 'available',
                reservation_token TEXT UNIQUE,
                reserved_at INTEGER,
                used_at INTEGER
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_orders_user_status
            ON orders(user_id, status)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_orders_status_created
            ON orders(status, created_at)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_subscriptions_user_status
            ON subscriptions(user_id, status, starts_at)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_reservations_status
            ON quota_reservations(status, created_at)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_single_user_status
            ON single_entitlements(user_id, status)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_free_user_status
            ON free_downloads(user_id, status)
        """)

        _cleanup_expired_reservations(conn, int(time.time()))


def save_user(user_id: int, username: str = None):
    user_id = int(user_id)
    now = int(time.time())

    with _transaction() as conn:
        conn.execute("""
            INSERT INTO users(user_id, username, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id)
            DO UPDATE SET username = excluded.username
        """, (user_id, username, now))

        if user_id != OWNER_ID:
            existing = conn.execute("""
                SELECT COUNT(*) AS total
                FROM free_downloads
                WHERE user_id = ?
            """, (user_id,)).fetchone()

            if int(existing["total"]) == 0:
                conn.executemany("""
                    INSERT INTO free_downloads(user_id, max_bytes)
                    VALUES (?, ?)
                """, [
                    (user_id, FREE_MAX_BYTES)
                    for _ in range(FREE_DOWNLOAD_LIMIT)
                ])

    return True


def create_order(user_id: int, kind: str, plan_key: str, amount: int):
    if kind not in ("subscription", "single"):
        raise ValueError("نوع سفارش نامعتبر است.")
    if int(amount) <= 0:
        raise ValueError("مبلغ سفارش نامعتبر است.")

    order_id = uuid.uuid4().hex

    with _transaction() as conn:
        conn.execute("""
            INSERT INTO orders(
                order_id, user_id, kind, plan_key,
                amount, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?)
        """, (
            order_id, int(user_id), kind,
            str(plan_key), int(amount), int(time.time())
        ))

    return order_id


def get_order(order_id: str):
    conn = _connect()
    try:
        return _dict(conn.execute(
            "SELECT * FROM orders WHERE order_id = ?",
            (str(order_id),)
        ).fetchone())
    finally:
        conn.close()


def attach_receipt(order_id: str, file_id: str):
    if not file_id:
        return False

    with _transaction() as conn:
        cursor = conn.execute("""
            UPDATE orders SET receipt_file_id = ?
            WHERE order_id = ? AND status = 'pending'
        """, (str(file_id), str(order_id)))
        return cursor.rowcount == 1


def get_pending_orders():
    conn = _connect()
    try:
        rows = conn.execute("""
            SELECT * FROM orders
            WHERE status = 'pending'
            ORDER BY created_at ASC
        """).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def _active_subscription(conn, user_id, now):
    return conn.execute("""
        SELECT * FROM subscriptions
        WHERE user_id = ?
        AND status = 'active'
        AND starts_at <= ?
        AND ends_at > ?
        ORDER BY starts_at ASC, id ASC
        LIMIT 1
    """, (int(user_id), now, now)).fetchone()


def _reserved_subscription_bytes(conn, subscription_id):
    row = conn.execute("""
        SELECT COALESCE(SUM(amount), 0) AS total
        FROM quota_reservations
        WHERE subscription_id = ? AND status = 'reserved'
    """, (int(subscription_id),)).fetchone()
    return int(row["total"] or 0)


def _promote_next_subscription(conn, user_id, now):
    active = _active_subscription(conn, user_id, now)
    if active:
        return active

    conn.execute("""
        UPDATE subscriptions SET status = 'expired'
        WHERE user_id = ? AND status = 'active'
        AND (ends_at <= ? OR used_bytes >= quota_bytes)
    """, (int(user_id), now))

    queued = conn.execute("""
        SELECT * FROM subscriptions
        WHERE user_id = ? AND status = 'queued'
        ORDER BY id ASC LIMIT 1
    """, (int(user_id),)).fetchone()

    if not queued:
        return None

    plan = PLANS.get(queued["plan_key"])
    if not plan:
        conn.execute(
            "UPDATE subscriptions SET status='expired' WHERE id=?",
            (queued["id"],)
        )
        return _promote_next_subscription(conn, user_id, now)

    starts_at = now
    ends_at = now + int(plan["duration"])

    conn.execute("""
        UPDATE subscriptions
        SET status='active', starts_at=?, ends_at=?
        WHERE id=? AND status='queued'
    """, (starts_at, ends_at, queued["id"]))

    return conn.execute(
        "SELECT * FROM subscriptions WHERE id=?",
        (queued["id"],)
    ).fetchone()


def _refresh_user_subscription(conn, user_id, now):
    _cleanup_expired_reservations(conn, now)
    active = _active_subscription(conn, user_id, now)

    if active:
        reserved = _reserved_subscription_bytes(conn, active["id"])
        remaining = (
            int(active["quota_bytes"])
            - int(active["used_bytes"])
            - reserved
        )

        if remaining > 0:
            return active

        if reserved == 0:
            conn.execute(
                "UPDATE subscriptions SET status='expired' WHERE id=?",
                (active["id"],)
            )
            return _promote_next_subscription(conn, user_id, now)

        return active

    return _promote_next_subscription(conn, user_id, now)


def approve_order(order_id: str):
    now = int(time.time())

    with _transaction() as conn:
        order = conn.execute("""
            SELECT * FROM orders
            WHERE order_id=? AND status='pending'
            AND receipt_file_id IS NOT NULL
        """, (str(order_id),)).fetchone()

        if not order:
            return False

        if order["kind"] == "subscription":
            plan = PLANS.get(order["plan_key"])
            if not plan:
                return False

            current = _refresh_user_subscription(
                conn, order["user_id"], now
            )
            queue_it = False

            if current and current["status"] == "active":
                reserved = _reserved_subscription_bytes(
                    conn, current["id"]
                )
                remaining = (
                    int(current["quota_bytes"])
                    - int(current["used_bytes"])
                    - reserved
                )
                queue_it = (
                    int(current["ends_at"] or 0) > now
                    and (remaining > 0 or reserved > 0)
                )

            if queue_it:
                conn.execute("""
                    INSERT INTO subscriptions(
                        user_id, plan_key, quota_bytes,
                        used_bytes, status, order_id
                    )
                    VALUES (?, ?, ?, 0, 'queued', ?)
                """, (
                    order["user_id"], order["plan_key"],
                    int(plan["quota"]), order["order_id"]
                ))
            else:
                if current and current["status"] == "active":
                    conn.execute(
                        "UPDATE subscriptions SET status='expired' WHERE id=?",
                        (current["id"],)
                    )

                conn.execute("""
                    INSERT INTO subscriptions(
                        user_id, plan_key, starts_at, ends_at,
                        quota_bytes, used_bytes, status, order_id
                    )
                    VALUES (?, ?, ?, ?, ?, 0, 'active', ?)
                """, (
                    order["user_id"], order["plan_key"], now,
                    now + int(plan["duration"]),
                    int(plan["quota"]), order["order_id"]
                ))

        elif order["kind"] == "single":
            conn.execute("""
                INSERT INTO single_entitlements(
                    order_id, user_id, max_bytes, status
                )
                VALUES (?, ?, ?, 'available')
            """, (
                order["order_id"], order["user_id"], SINGLE_MAX_BYTES
            ))
        else:
            return False

        cursor = conn.execute("""
            UPDATE orders SET status='approved', approved_at=?
            WHERE order_id=? AND status='pending'
        """, (now, str(order_id)))

        return cursor.rowcount == 1


def reject_order(order_id: str):
    with _transaction() as conn:
        cursor = conn.execute("""
            UPDATE orders SET status='rejected'
            WHERE order_id=? AND status='pending'
        """, (str(order_id),))
        return cursor.rowcount == 1


def get_subscription_status(user_id: int):
    now = int(time.time())

    with _transaction() as conn:
        active = _refresh_user_subscription(conn, int(user_id), now)

        queued = conn.execute("""
            SELECT COUNT(*) AS total FROM subscriptions
            WHERE user_id=? AND status='queued'
        """, (int(user_id),)).fetchone()

        queued_count = int(queued["total"])

        if not active:
            return {
                "active": False,
                "status": "inactive",
                "plan_key": None,
                "plan_title": None,
                "starts_at": None,
                "ends_at": None,
                "quota_bytes": 0,
                "used_bytes": 0,
                "reserved_bytes": 0,
                "remaining_bytes": 0,
                "queued_count": queued_count,
                "time_remaining": 0,
            }

        reserved = _reserved_subscription_bytes(conn, active["id"])
        remaining = max(
            0,
            int(active["quota_bytes"])
            - int(active["used_bytes"])
            - reserved
        )
        plan = PLANS.get(active["plan_key"], {})

        return {
            "active": True,
            "status": "active",
            "subscription_id": int(active["id"]),
            "plan_key": active["plan_key"],
            "plan_title": plan.get("title", active["plan_key"]),
            "starts_at": int(active["starts_at"] or 0),
            "ends_at": int(active["ends_at"] or 0),
            "quota_bytes": int(active["quota_bytes"]),
            "used_bytes": int(active["used_bytes"]),
            "reserved_bytes": reserved,
            "remaining_bytes": remaining,
            "queued_count": queued_count,
            "time_remaining": max(0, int(active["ends_at"] or 0) - now),
        }


def reserve_subscription_quota(user_id: int, estimated_bytes: int):
    amount = int(estimated_bytes)
    if amount <= 0:
        return None

    now = int(time.time())
    token = uuid.uuid4().hex

    with _transaction() as conn:
        active = _refresh_user_subscription(conn, int(user_id), now)
        if not active or active["status"] != "active":
            return None

        reserved = _reserved_subscription_bytes(conn, active["id"])
        remaining = (
            int(active["quota_bytes"])
            - int(active["used_bytes"])
            - reserved
        )
        if amount > remaining:
            return None

        conn.execute("""
            INSERT INTO quota_reservations(
                token, user_id, subscription_id,
                amount, status, created_at
            )
            VALUES (?, ?, ?, ?, 'reserved', ?)
        """, (
            token, int(user_id), int(active["id"]), amount, now
        ))

    return token


def complete_subscription_reservation(
    token: str,
    actual_amount: int = None
):
    now = int(time.time())

    with _transaction() as conn:
        reservation = conn.execute("""
            SELECT * FROM quota_reservations
            WHERE token=? AND status='reserved'
        """, (str(token),)).fetchone()

        if not reservation:
            return False

        actual = (
            int(reservation["amount"])
            if actual_amount is None else int(actual_amount)
        )
        if actual <= 0:
            return False

        subscription = conn.execute("""
            SELECT * FROM subscriptions WHERE id=?
        """, (reservation["subscription_id"],)).fetchone()

        if not subscription:
            return False

        other_reserved = conn.execute("""
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM quota_reservations
            WHERE subscription_id=? AND status='reserved'
            AND token != ?
        """, (reservation["subscription_id"], str(token))).fetchone()

        available = (
            int(subscription["quota_bytes"])
            - int(subscription["used_bytes"])
            - int(other_reserved["total"] or 0)
        )
        if actual > available:
            return False

        cursor = conn.execute("""
            UPDATE quota_reservations SET status='completed'
            WHERE token=? AND status='reserved'
        """, (str(token),))
        if cursor.rowcount != 1:
            return False

        conn.execute("""
            UPDATE subscriptions SET used_bytes=used_bytes+?
            WHERE id=?
        """, (actual, reservation["subscription_id"]))

        updated = conn.execute(
            "SELECT * FROM subscriptions WHERE id=?",
            (reservation["subscription_id"],)
        ).fetchone()

        if (
            int(updated["used_bytes"]) >= int(updated["quota_bytes"])
            or int(updated["ends_at"] or 0) <= now
        ):
            conn.execute("""
                UPDATE subscriptions SET status='expired'
                WHERE id=? AND status='active'
            """, (reservation["subscription_id"],))
            _promote_next_subscription(
                conn, reservation["user_id"], now
            )

        return True


def cancel_subscription_reservation(token: str):
    with _transaction() as conn:
        cursor = conn.execute("""
            UPDATE quota_reservations SET status='cancelled'
            WHERE token=? AND status='reserved'
        """, (str(token),))
        return cursor.rowcount == 1


def reserve_single_download(user_id: int, estimated_bytes: int):
    amount = int(estimated_bytes)
    if amount <= 0 or amount > SINGLE_MAX_BYTES:
        return None

    now = int(time.time())
    token = uuid.uuid4().hex

    with _transaction() as conn:
        _cleanup_expired_reservations(conn, now)

        entitlement = conn.execute("""
            SELECT * FROM single_entitlements
            WHERE user_id=? AND status='available' AND max_bytes>=?
            ORDER BY id ASC LIMIT 1
        """, (int(user_id), amount)).fetchone()

        if not entitlement:
            return None

        cursor = conn.execute("""
            UPDATE single_entitlements
            SET status='reserved', reservation_token=?, reserved_at=?
            WHERE id=? AND status='available'
        """, (token, now, entitlement["id"]))

        if cursor.rowcount != 1:
            return None

    return token


def complete_single_download(token: str, actual_bytes: int):
    actual = int(actual_bytes)
    if actual <= 0:
        return False

    now = int(time.time())

    with _transaction() as conn:
        entitlement = conn.execute("""
            SELECT * FROM single_entitlements
            WHERE reservation_token=? AND status='reserved'
        """, (str(token),)).fetchone()

        if not entitlement or actual > int(entitlement["max_bytes"]):
            return False

        cursor = conn.execute("""
            UPDATE single_entitlements
            SET status='used', used_at=?,
                reservation_token=NULL, reserved_at=NULL
            WHERE id=? AND status='reserved'
            AND reservation_token=?
        """, (now, entitlement["id"], str(token)))

        return cursor.rowcount == 1


def cancel_single_download(token: str):
    with _transaction() as conn:
        cursor = conn.execute("""
            UPDATE single_entitlements
            SET status='available',
                reservation_token=NULL, reserved_at=NULL
            WHERE reservation_token=? AND status='reserved'
        """, (str(token),))
        return cursor.rowcount == 1


def get_available_single_downloads(user_id: int):
    with _transaction() as conn:
        _cleanup_expired_reservations(conn, int(time.time()))
        row = conn.execute("""
            SELECT COUNT(*) AS total FROM single_entitlements
            WHERE user_id=? AND status='available'
        """, (int(user_id),)).fetchone()
        return int(row["total"] or 0)


def get_available_free_downloads(user_id: int):
    if int(user_id) == OWNER_ID:
        return 999999

    with _transaction() as conn:
        _cleanup_expired_reservations(conn, int(time.time()))
        row = conn.execute("""
            SELECT COUNT(*) AS total FROM free_downloads
            WHERE user_id=? AND status='available'
        """, (int(user_id),)).fetchone()
        return int(row["total"] or 0)


def reserve_free_download(user_id: int, estimated_bytes: int):
    user_id = int(user_id)
    amount = int(estimated_bytes)

    if user_id == OWNER_ID:
        return "OWNER_UNLIMITED"

    if amount <= 0 or amount > FREE_MAX_BYTES:
        return None

    now = int(time.time())
    token = uuid.uuid4().hex

    with _transaction() as conn:
        _cleanup_expired_reservations(conn, now)

        entitlement = conn.execute("""
            SELECT * FROM free_downloads
            WHERE user_id=? AND status='available' AND max_bytes>=?
            ORDER BY id ASC LIMIT 1
        """, (user_id, amount)).fetchone()

        if not entitlement:
            return None

        cursor = conn.execute("""
            UPDATE free_downloads
            SET status='reserved',
                reservation_token=?,
                reserved_at=?
            WHERE id=? AND status='available'
        """, (token, now, entitlement["id"]))

        if cursor.rowcount != 1:
            return None

    return token


def complete_free_download(token: str, actual_bytes: int):
    if token == "OWNER_UNLIMITED":
        return True

    actual = int(actual_bytes)
    if actual <= 0:
        return False

    now = int(time.time())

    with _transaction() as conn:
        entitlement = conn.execute("""
            SELECT * FROM free_downloads
            WHERE reservation_token=? AND status='reserved'
        """, (str(token),)).fetchone()

        if not entitlement or actual > int(entitlement["max_bytes"]):
            return False

        cursor = conn.execute("""
            UPDATE free_downloads
            SET status='used', used_at=?,
                reservation_token=NULL, reserved_at=NULL
            WHERE id=? AND status='reserved'
            AND reservation_token=?
        """, (now, entitlement["id"], str(token)))

        return cursor.rowcount == 1


def cancel_free_download(token: str):
    if token == "OWNER_UNLIMITED":
        return True

    with _transaction() as conn:
        cursor = conn.execute("""
            UPDATE free_downloads
            SET status='available',
                reservation_token=NULL, reserved_at=NULL
            WHERE reservation_token=? AND status='reserved'
        """, (str(token),))
        return cursor.rowcount == 1
