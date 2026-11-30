
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager


# =========================================================
# تنظیمات
# =========================================================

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

RESERVATION_TIMEOUT = 6 * 60 * 60


# =========================================================
# اتصال دیتابیس
# =========================================================

@contextmanager
def connection(immediate=False):
    folder = os.path.dirname(DB_PATH)

    if folder:
        os.makedirs(folder, exist_ok=True)

    db = sqlite3.connect(
        DB_PATH,
        timeout=30,
        isolation_level=None,
    )

    db.row_factory = sqlite3.Row

    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 30000")
        db.execute("PRAGMA journal_mode = WAL")

        if immediate:
            db.execute("BEGIN IMMEDIATE")
        else:
            db.execute("BEGIN")

        yield db
        db.commit()

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()


# =========================================================
# ایجاد جداول
# =========================================================

def init_db():
    with connection(immediate=True) as db:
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

        CREATE TABLE IF NOT EXISTS quota_reservations (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            subscription_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'reserved',
            created_at INTEGER NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id),
            FOREIGN KEY(subscription_id) REFERENCES subscriptions(id)
        );

        CREATE TABLE IF NOT EXISTS single_entitlements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id TEXT NOT NULL UNIQUE,
            user_id INTEGER NOT NULL,
            max_bytes INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'available',
            reservation_token TEXT,
            reserved_at INTEGER,
            used_at INTEGER,
            FOREIGN KEY(order_id) REFERENCES orders(order_id),
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE INDEX IF NOT EXISTS idx_sub_user
        ON subscriptions(user_id, status, starts_at);

        CREATE INDEX IF NOT EXISTS idx_orders_user
        ON orders(user_id, created_at);

        CREATE INDEX IF NOT EXISTS idx_reservations_user
        ON quota_reservations(user_id, status);

        CREATE INDEX IF NOT EXISTS idx_single_user
        ON single_entitlements(user_id, status);
        """)


# =========================================================
# پاکسازی رزروهای رهاشده
# =========================================================

def _cleanup_reservations(db, now):
    cutoff = now - RESERVATION_TIMEOUT

    db.execute("""
        UPDATE quota_reservations
        SET status='cancelled'
        WHERE status='reserved'
          AND created_at<?
    """, (cutoff,))

    db.execute("""
        UPDATE single_entitlements
        SET status='available',
            reservation_token=NULL,
            reserved_at=NULL
        WHERE status='reserved'
          AND reserved_at<?
    """, (cutoff,))


def cleanup_reservations():
    now = int(time.time())

    with connection(immediate=True) as db:
        _cleanup_reservations(db, now)


# =========================================================
# کاربران
# =========================================================

def save_user(user_id, username=None):
    now = int(time.time())

    with connection(immediate=True) as db:
        db.execute("""
            INSERT INTO users(user_id, username, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id)
            DO UPDATE SET username=excluded.username
        """, (user_id, username, now))


# =========================================================
# سفارش‌ها
# =========================================================

def create_order(user_id, kind, amount, plan_key=None):
    if kind not in ("subscription", "single"):
        raise ValueError("نوع سفارش معتبر نیست.")

    if amount <= 0:
        raise ValueError("مبلغ سفارش معتبر نیست.")

    if kind == "subscription":
        if plan_key not in PLANS:
            raise ValueError("طرح اشتراک معتبر نیست.")

        if amount != PLANS[plan_key]["price"]:
            raise ValueError("مبلغ سفارش با تعرفه اشتراک مطابقت ندارد.")

    if kind == "single":
        if amount != SINGLE_PRICE:
            raise ValueError("مبلغ سفارش دانلود تکی معتبر نیست.")

        plan_key = "single"

    order_id = uuid.uuid4().hex[:12].upper()
    now = int(time.time())

    with connection(immediate=True) as db:
        db.execute("""
            INSERT INTO users(user_id, username, created_at)
            VALUES (?, NULL, ?)
            ON CONFLICT(user_id) DO NOTHING
        """, (user_id, now))

        db.execute("""
            INSERT INTO orders(
                order_id, user_id, kind, plan_key,
                amount, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?)
        """, (
            order_id,
            user_id,
            kind,
            plan_key,
            amount,
            now,
        ))

    return order_id


def attach_receipt(order_id, file_id):
    if not file_id:
        return False

    with connection(immediate=True) as db:
        cur = db.execute("""
            UPDATE orders
            SET receipt_file_id=?
            WHERE order_id=?
              AND status='pending'
        """, (file_id, order_id))

        return cur.rowcount == 1


def get_order(order_id):
    with connection() as db:
        row = db.execute("""
            SELECT * FROM orders
            WHERE order_id=?
        """, (str(order_id),)).fetchone()

        return dict(row) if row else None


def get_pending_orders():
    with connection() as db:
        rows = db.execute("""
            SELECT * FROM orders
            WHERE status='pending'
            ORDER BY created_at ASC
        """).fetchall()

        return [dict(row) for row in rows]


# =========================================================
# صف اشتراک‌ها
# =========================================================

def _reschedule_queue(db, user_id, now):
    active = db.execute("""
        SELECT ends_at
        FROM subscriptions
        WHERE user_id=? AND status='active'
        ORDER BY ends_at DESC
        LIMIT 1
    """, (user_id,)).fetchone()

    cursor = active["ends_at"] if active else now

    queued = db.execute("""
        SELECT * FROM subscriptions
        WHERE user_id=? AND status='queued'
        ORDER BY id ASC
    """, (user_id,)).fetchall()

    for item in queued:
        plan = PLANS[item["plan_key"]]

        start = cursor
        end = start + plan["duration"]

        db.execute("""
            UPDATE subscriptions
            SET starts_at=?, ends_at=?
            WHERE id=? AND status='queued'
        """, (start, end, item["id"]))

        cursor = end


def _activate_next_subscription(db, user_id, now):
    row = db.execute("""
        SELECT * FROM subscriptions
        WHERE user_id=? AND status='queued'
        ORDER BY id ASC
        LIMIT 1
    """, (user_id,)).fetchone()

    if not row:
        return None

    plan = PLANS[row["plan_key"]]

    db.execute("""
        UPDATE subscriptions
        SET status='active',
            starts_at=?,
            ends_at=?,
            used_bytes=0
        WHERE id=? AND status='queued'
    """, (
        now,
        now + plan["duration"],
        row["id"],
    ))

    _reschedule_queue(db, user_id, now)

    return row["id"]


def activate_next_subscription(db, user_id, now):
    return _activate_next_subscription(db, user_id, now)


def _reconcile_subscriptions(db, user_id, now):
    active = db.execute("""
        SELECT * FROM subscriptions
        WHERE user_id=? AND status='active'
    """, (user_id,)).fetchall()

    for item in active:
        expired = (
            item["ends_at"] <= now
            or item["used_bytes"] >= item["quota_bytes"]
        )

        if expired:
            db.execute("""
                UPDATE subscriptions
                SET status='expired'
                WHERE id=? AND status='active'
            """, (item["id"],))

            # رزروهای باقی‌مانده این اشتراک دیگر قابل مصرف نیستند.
            db.execute("""
                UPDATE quota_reservations
                SET status='cancelled'
                WHERE subscription_id=?
                  AND status='reserved'
            """, (item["id"],))

    active_count = db.execute("""
        SELECT COUNT(*) AS total
        FROM subscriptions
        WHERE user_id=? AND status='active'
    """, (user_id,)).fetchone()["total"]

    if active_count == 0:
        _activate_next_subscription(db, user_id, now)
    else:
        _reschedule_queue(db, user_id, now)


# =========================================================
# تأیید و رد سفارش
# =========================================================

def approve_order(order_id):
    now = int(time.time())

    with connection(immediate=True) as db:
        order = db.execute("""
            SELECT * FROM orders
            WHERE order_id=?
        """, (str(order_id),)).fetchone()

        if not order:
            return False

        if order["status"] != "pending":
            return False

        if not order["receipt_file_id"]:
            return False

        if order["kind"] == "subscription":
            if order["plan_key"] not in PLANS:
                return False

            plan = PLANS[order["plan_key"]]

            db.execute("""
                INSERT INTO subscriptions(
                    user_id, plan_key, starts_at, ends_at,
                    quota_bytes, used_bytes, status
                )
                VALUES (?, ?, ?, ?, ?, 0, 'queued')
            """, (
                order["user_id"],
                order["plan_key"],
                now,
                now + plan["duration"],
                plan["quota"],
            ))

            cur = db.execute("""
                UPDATE orders
                SET status='approved', approved_at=?
                WHERE order_id=? AND status='pending'
            """, (now, str(order_id)))

            if cur.rowcount != 1:
                return False

            _reconcile_subscriptions(db, order["user_id"], now)

        elif order["kind"] == "single":
            db.execute("""
                INSERT INTO single_entitlements(
                    order_id, user_id, max_bytes, status
                )
                VALUES (?, ?, ?, 'available')
            """, (
                str(order_id),
                order["user_id"],
                SINGLE_MAX_BYTES,
            ))

            cur = db.execute("""
                UPDATE orders
                SET status='approved', approved_at=?
                WHERE order_id=? AND status='pending'
            """, (now, str(order_id)))

            if cur.rowcount != 1:
                return False

        else:
            return False

        return True


def reject_order(order_id):
    with connection(immediate=True) as db:
        cur = db.execute("""
            UPDATE orders
            SET status='rejected'
            WHERE order_id=?
              AND status='pending'
        """, (str(order_id),))

        return cur.rowcount == 1


# =========================================================
# وضعیت اشتراک
# =========================================================

def get_subscription_status(user_id):
    now = int(time.time())

    with connection(immediate=True) as db:
        _cleanup_reservations(db, now)
        _reconcile_subscriptions(db, user_id, now)

        active = db.execute("""
            SELECT * FROM subscriptions
            WHERE user_id=? AND status='active'
            ORDER BY id ASC
            LIMIT 1
        """, (user_id,)).fetchone()

        if not active:
            return None

        reserved = db.execute("""
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM quota_reservations
            WHERE subscription_id=?
              AND status='reserved'
        """, (active["id"],)).fetchone()["total"]

        result = dict(active)

        result["remaining_bytes"] = max(
            0,
            active["quota_bytes"] - active["used_bytes"] - reserved,
        )

        result["time_remaining"] = max(
            0,
            active["ends_at"] - now,
        )

        result["reserved_bytes"] = reserved

        return result


# =========================================================
# رزرو سهمیه اشتراک
# =========================================================

def reserve_subscription_quota(user_id, amount):
    if not isinstance(amount, int) or amount <= 0:
        return None

    now = int(time.time())
    token = uuid.uuid4().hex

    with connection(immediate=True) as db:
        _cleanup_reservations(db, now)
        _reconcile_subscriptions(db, user_id, now)

        active = db.execute("""
            SELECT * FROM subscriptions
            WHERE user_id=? AND status='active'
            ORDER BY id ASC
            LIMIT 1
        """, (user_id,)).fetchone()

        if not active or active["ends_at"] <= now:
            return None

        reserved = db.execute("""
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM quota_reservations
            WHERE subscription_id=?
              AND status='reserved'
        """, (active["id"],)).fetchone()["total"]

        remaining = (
            active["quota_bytes"]
            - active["used_bytes"]
            - reserved
        )

        if amount > remaining:
            return None

        db.execute("""
            INSERT INTO quota_reservations(
                token, user_id, subscription_id,
                amount, status, created_at
            )
            VALUES (?, ?, ?, ?, 'reserved', ?)
        """, (
            token,
            user_id,
            active["id"],
            amount,
            now,
        ))

        return token


def complete_subscription_reservation(token, actual_amount=None):
    """
    ثبت مصرف سهمیه پس از تحویل موفق.

    actual_amount:
    حجم واقعی فایل تحویل‌شده به بایت.
    اگر مشخص نشود، کل حجم رزروشده مصرف می‌شود.
    """

    now = int(time.time())

    with connection(immediate=True) as db:
        reservation = db.execute("""
            SELECT * FROM quota_reservations
            WHERE token=?
        """, (token,)).fetchone()

        if not reservation or reservation["status"] != "reserved":
            return False

        amount = (
            reservation["amount"]
            if actual_amount is None
            else actual_amount
        )

        if (
            not isinstance(amount, int)
            or amount <= 0
            or amount > reservation["amount"]
        ):
            return False

        sub = db.execute("""
            SELECT * FROM subscriptions
            WHERE id=?
        """, (reservation["subscription_id"],)).fetchone()

        if (
            not sub
            or sub["status"] != "active"
            or sub["ends_at"] <= now
        ):
            db.execute("""
                UPDATE quota_reservations
                SET status='cancelled'
                WHERE token=? AND status='reserved'
            """, (token,))

            _reconcile_subscriptions(
                db,
                reservation["user_id"],
                now,
            )

            return False

        cur = db.execute("""
            UPDATE quota_reservations
            SET status='completed'
            WHERE token=? AND status='reserved'
        """, (token,))

        if cur.rowcount != 1:
            return False

        db.execute("""
            UPDATE subscriptions
            SET used_bytes=used_bytes+?
            WHERE id=?
        """, (amount, sub["id"]))

        _reconcile_subscriptions(
            db,
            reservation["user_id"],
            now,
        )

        return True


def cancel_subscription_reservation(token):
    with connection(immediate=True) as db:
        cur = db.execute("""
            UPDATE quota_reservations
            SET status='cancelled'
            WHERE token=? AND status='reserved'
        """, (token,))

        return cur.rowcount == 1


def consume_subscription_quota(user_id, amount):
    if not isinstance(amount, int) or amount <= 0:
        return False

    now = int(time.time())

    with connection(immediate=True) as db:
        _cleanup_reservations(db, now)
        _reconcile_subscriptions(db, user_id, now)

        active = db.execute("""
            SELECT * FROM subscriptions
            WHERE user_id=? AND status='active'
            ORDER BY id ASC
            LIMIT 1
        """, (user_id,)).fetchone()

        if not active or active["ends_at"] <= now:
            return False

        reserved = db.execute("""
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM quota_reservations
            WHERE subscription_id=?
              AND status='reserved'
        """, (active["id"],)).fetchone()["total"]

        remaining = (
            active["quota_bytes"]
            - active["used_bytes"]
            - reserved
        )

        if amount > remaining:
            return False

        db.execute("""
            UPDATE subscriptions
            SET used_bytes=used_bytes+?
            WHERE id=?
        """, (amount, active["id"]))

        _reconcile_subscriptions(db, user_id, now)

        return True


# =========================================================
# دانلود تکی
# =========================================================

def reserve_single_download(user_id, amount):
    if (
        not isinstance(amount, int)
        or amount <= 0
        or amount > SINGLE_MAX_BYTES
    ):
        return None

    now = int(time.time())
    token = uuid.uuid4().hex

    with connection(immediate=True) as db:
        _cleanup_reservations(db, now)

        entitlement = db.execute("""
            SELECT * FROM single_entitlements
            WHERE user_id=?
              AND status='available'
              AND max_bytes>=?
            ت
# =========================================================

def approve_order(order_id):
    now = int(time.time())

    with connection(immediate=True) as db:

        order = db.execute("""
            SELECT * FROM orders
            WHERE order_id=?
        """, (order_id,)).fetchone()

        if not order:
            return False

        if order["status"] != "pending":
            return False

        if not order["receipt_file_id"]:
            return False

        if order["kind"] == "subscription":

            if order["plan_key"] not in PLANS:
                return False

            plan = PLANS[order["plan_key"]]

            db.execute("""
                INSERT INTO subscriptions(
                    user_id, plan_key, starts_at, ends_at,
                    quota_bytes, used_bytes, status
                )
                VALUES (?, ?, ?, ?, ?, 0, 'queued')
            """, (
                order["user_id"],
                order["plan_key"],
                now,
                now + plan["duration"],
                plan["quota"],
            ))

            db.execute("""
                UPDATE orders
                SET status='approved', approved_at=?
                WHERE order_id=? AND status='pending'
            """, (now, order_id))

            _reconcile_subscriptions(db, order["user_id"], now)

        elif order["kind"] == "single":

            db.execute("""
                INSERT INTO single_entitlements(
                    order_id, user_id, max_bytes, status
                )
                VALUES (?, ?, ?, 'available')
            """, (
                order_id,
                order["user_id"],
                SINGLE_MAX_BYTES,
            ))

            db.execute("""
                UPDATE orders
                SET status='approved', approved_at=?
                WHERE order_id=? AND status='pending'
            """, (now, order_id))

        else:
            return False

        return True


def reject_order(order_id):
    with connection(immediate=True) as db:

        cur = db.execute("""
            UPDATE orders
            SET status='rejected'
            WHERE order_id=?
              AND status='pending'
        """, (order_id,))

        return cur.rowcount == 1


# =========================================================
# وضعیت اشتراک
# =========================================================

def get_subscription_status(user_id):
    now = int(time.time())

    with connection(immediate=True) as db:

        _reconcile_subscriptions(db, user_id, now)

        active = db.execute("""
            SELECT * FROM subscriptions
            WHERE user_id=? AND status='active'
            ORDER BY id ASC
            LIMIT 1
        """, (user_id,)).fetchone()

        if not active:
            return None

        reserved = db.execute("""
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM quota_reservations
            WHERE subscription_id=?
              AND status='reserved'
        """, (active["id"],)).fetchone()["total"]

        result = dict(active)

        result["remaining_bytes"] = max(
            0,
            active["quota_bytes"]
            - active["used_bytes"]
            - reserved,
        )

        result["time_remaining"] = max(
            0,
            active["ends_at"] - now,
        )

        result["reserved_bytes"] = reserved

        return result


# =========================================================
# رزرو سهمیه اشتراک
# =========================================================

def reserve_subscription_quota(user_id, amount):
    """
#    پیش از شروع دانلود، سهمیه را رزرو می‌کند.
    در صورت نبود سهمیه کافی، None برمی‌گرداند.
    """

    if amount <= 0:
        return None

    now = int(time.time())
    token = uuid.uuid4().hex

    with connection(immediate=True) as db:

        _reconcile_subscriptions(db, user_id, now)

        active = db.execute("""
            SELECT * FROM subscriptions
            WHERE user_id=? AND status='active'
            ORDER BY id ASC
            LIMIT 1
        """, (user_id,)).fetchone()

        if not active or active["ends_at"] <= now:
            return None

        reserved = db.execute("""
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM quota_reservations
            WHERE subscription_id=?
              AND status='reserved'
        """, (active["id"],)).fetchone()["total"]

        remaining = (
            active["quota_bytes"]
            - active["used_bytes"]
            - reserved
        )

        if amount > remaining:
            return None

        db.execute("""
            INSERT INTO quota_reservations(
                token, user_id, subscription_id,
                amount, status, created_at
            )
            VALUES (?, ?, ?, ?, 'reserved', ?)
        """, (
            token,
            user_id,
            active["id"],
            amount,
            now,
        ))

        return token


def complete_subscription_reservation(token):
    """
    پس از تحویل موفق فایل، سهمیه رزروشده را مصرف می‌کند.
    """

    now = int(time.time())

    with connection(immediate=True) as db:

        reservation = db.execute("""
            SELECT * FROM quota_reservations
            WHERE token=?
        """, (token,)).fetchone()

        if not reservation or reservation["status"] != "reserved":
            return False

        sub = db.execute("""
            SELECT * FROM subscriptions
            WHERE id=?
        """, (reservation["subscription_id"],)).fetchone()

        if (
            not sub
            or sub["status"] != "active"
            or sub["ends_at"] <= now
        ):
            db.execute("""
                UPDATE quota_reservations
                SET status='cancelled'
                WHERE token=?
            """, (token,))

            _reconcile_subscriptions(
                db,
                reservation["user_id"],
                now,
            )

            return False

        db.execute("""
            UPDATE subscriptions
            SET used_bytes=used_bytes+?
            WHERE id=?
        """, (
            reservation["amount"],
            sub["id"],
        ))

        db.execute("""
            UPDATE quota_reservations
            SET status='completed'
            WHERE token=? AND status='reserved'
        """, (token,))

        _reconcile_subscriptions(
            db,
            reservation["user_id"],
            now,
        )

        return True


def cancel_subscription_reservation(token):
    """
    در صورت شکست دانلود یا تحویل، رزرو را آزاد می‌کند.
    """

    with connection(immediate=True) as db:

        cur = db.execute("""
            UPDATE quota_reservations
            SET status='cancelled'
            WHERE token=? AND status='reserved'
        """, (token,))

        return cur.rowcount == 1


def consume_subscription_quota(user_id, amount):
    """
    تابع سازگار با نسخه قبلی.
    فقط پس از تحویل موفق فایل استفاده شود.
    """

    if amount <= 0:
        return False

    now = int(time.time())

    with connection(immediate=True) as db:

        _reconcile_subscriptions(db, user_id, now)

        active = db.execute("""
            SELECT * FROM subscriptions
            WHERE user_id=? AND status='active'
            ORDER BY id ASC
            LIMIT 1
        """, (user_id,)).fetchone()

        if not active or active["ends_at"] <= now:
            return False

        reserved = db.execute("""
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM quota_reservations
            WHERE subscription_id=?
              AND status='reserved'
        """, (active["id"],)).fetchone()["total"]

        remaining = (
            active["quota_bytes"]
            - active["used_bytes"]
            - reserved
        )

        if amount > remaining:
            return False

        db.execute("""
            UPDATE subscriptions
            SET used_bytes=used_bytes+?
            WHERE id=?
        """, (amount, active["id"]))

        _reconcile_subscriptions(db, user_id, now)

        return True


# =========================================================
# دانلود تکی
# =========================================================

def reserve_single_download(user_id, amount):
    """
    رزرو مجوز دانلود تکی.
    هر سفارش فقط یک بار قابل استفاده است.
    """

    if amount <= 0 or amount > SINGLE_MAX_BYTES:
        return None

    now = int(time.time())
    token = uuid.uuid4().hex

    with connection(immediate=True) as db:

        # آزاد کردن رزروهای رهاشده
        db.execute("""
            UPDATE single_entitlements
            SET status='available',
                reservation_token=NULL,
                reserved_at=NULL
            WHERE user_id=?
              AND status='reserved'
              AND reserved_at<?
        """, (
            user_id,
            now - RESERVATION_TIMEOUT,
        ))

        entitlement = db.execute("""
            SELECT * FROM single_entitlements
            WHERE user_id=?
              AND status='available'
              AND max_bytes>=?
            ORDER BY id ASC
            LIMIT 1
        """, (user_id, amount)).fetchone()

        if not entitlement:
            return None

        db.execute("""
            UPDATE single_entitlements
            SET status='reserved',
                reservation_token=?,
                reserved_at=?
            WHERE id=? AND status='available'
        """, (
            token,
            now,
            entitlement["id"],
        ))

        return token


def complete_single_download(token):
    """
    ثبت مصرف مجوز دانلود تکی پس از تحویل موفق.
    """

    now = int(time.time())

    with connection(immediate=True) as db:

        cur = db.execute("""
            UPDATE single_entitlements
            SET status='used',
                used_at=?,
                reservation_token=NULL,
                reserved_at=N
