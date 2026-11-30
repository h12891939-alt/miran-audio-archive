
from database import (
    create_order,
    attach_receipt,
    get_order,
    approve_order,
    reject_order,
    get_pending_orders,
    get_subscription_status,
    reserve_subscription_quota,
    complete_subscription_reservation,
    cancel_subscription_reservation,
    reserve_single_download,
    complete_single_download,
    cancel_single_download,
    get_available_single_downloads,
    SINGLE_PRICE,
    PLANS,
)


# =========================================================
# ایجاد سفارش
# =========================================================

def create_subscription_order(user_id: int, plan_key: str):
    if plan_key not in PLANS:
        raise ValueError("طرح اشتراک نامعتبر است.")

    plan = PLANS[plan_key]

    order_id = create_order(
        user_id=user_id,
        kind="subscription",
        plan_key=plan_key,
        amount=plan["price"],
    )

    return {
        "order_id": order_id,
        "amount": plan["price"],
        "title": plan["title"],
        "status": "pending",
    }


def create_single_order(user_id: int):
    order_id = create_order(
        user_id=user_id,
        kind="single",
        plan_key="single",
        amount=SINGLE_PRICE,
    )

    return {
        "order_id": order_id,
        "amount": SINGLE_PRICE,
        "title": "دانلود تکی",
        "status": "pending",
    }


# =========================================================
# ثبت رسید پرداخت
# =========================================================

def submit_receipt(order_id: str, file_id: str):
    order = get_order(order_id)

    if not order:
        raise ValueError("سفارش پیدا نشد.")

    if order["status"] != "pending":
        raise ValueError("این سفارش در انتظار پرداخت نیست.")

    if not file_id:
        raise ValueError("فایل رسید معتبر نیست.")

    if not attach_receipt(order_id, file_id):
        raise ValueError("ثبت رسید انجام نشد.")

    return True


def get_payment_order(order_id: str):
    return get_order(order_id)


# =========================================================
# تأیید پرداخت توسط مدیر
# =========================================================

def confirm_payment(order_id: str, admin_id: int):
    order = get_order(order_id)

    if not order:
        raise ValueError("سفارش پیدا نشد.")

    if order["status"] != "pending":
        raise ValueError("این سفارش قبلاً بررسی شده است.")

    if not order["receipt_file_id"]:
        raise ValueError("رسید پرداخت ثبت نشده است.")

    if not approve_order(order_id):
        raise ValueError("تأیید پرداخت انجام نشد.")

    return {
        "success": True,
        "order_id": order_id,
        "user_id": order["user_id"],
        "amount": order["amount"],
        "kind": order["kind"],
        "admin_id": admin_id,
    }


def decline_payment(order_id: str, admin_id: int):
    order = get_order(order_id)

    if not order:
        raise ValueError("سفارش پیدا نشد.")

    if order["status"] != "pending":
        raise ValueError("این سفارش قبلاً بررسی شده است.")

    if not reject_order(order_id):
        raise ValueError("رد سفارش انجام نشد.")

    return {
        "success": True,
        "order_id": order_id,
        "user_id": order["user_id"],
        "admin_id": admin_id,
    }


def list_pending_payments():
    return get_pending_orders()


# =========================================================
# وضعیت اشتراک
# =========================================================

def subscription_status(user_id: int):
    return get_subscription_status(user_id)


# =========================================================
# سهمیه دانلود اشتراکی
# =========================================================

def reserve_download_quota(user_id: int, estimated_bytes: int):
    return reserve_subscription_quota(
        user_id,
        estimated_bytes,
    )


def finish_download_quota(
    token: str,
    actual_bytes: int = None,
):
    return complete_subscription_reservation(
        token,
        actual_bytes,
    )


def cancel_download_quota(token: str):
    return cancel_subscription_reservation(token)


# =========================================================
# دانلود تکی
# =========================================================

def reserve_single_order_download(
    user_id: int,
    estimated_bytes: int,
):
    return reserve_single_download(
        user_id,
        estimated_bytes,
    )


def finish_single_order_download(
    token: str,
    actual_bytes: int,
):
    return complete_single_download(
        token,
        actual_bytes,
    )


def cancel_single_order_download(token: str):
    return cancel_single_download(token)


def available_single_downloads(user_id: int):
    return get_available_single_downloads(user_id)
    
