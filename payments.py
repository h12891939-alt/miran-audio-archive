
from database import (
    create_order,
    attach_receipt,
    get_order,
    approve_order,
    reject_order,
    get_pending_orders,
    SINGLE_PRICE,
    PLANS,
)


def create_subscription_order(user_id: int, plan_key: str):
    """
    ایجاد سفارش خرید اشتراک
    """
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
    """
    ایجاد سفارش دانلود تکی
    """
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


def submit_receipt(order_id: int, file_id: str):
    """
    ثبت تصویر یا فایل رسید پرداخت
    """
    order = get_order(order_id)

    if not order:
        raise ValueError("سفارش موردنظر پیدا نشد.")

    if order["status"] != "pending":
        raise ValueError("این سفارش دیگر در انتظار پرداخت نیست.")

    if not file_id:
        raise ValueError("فایل رسید معتبر نیست.")

    attach_receipt(order_id, file_id)

    return True


def get_payment_order(order_id: int):
    """
    دریافت اطلاعات یک سفارش
    """
    return get_order(order_id)


def confirm_payment(order_id: int, admin_id: int):
    """
    تأیید پرداخت توسط مدیر
    """
    order = get_order(order_id)

    if not order:
        raise ValueError("سفارش پیدا نشد.")

    if order["status"] != "pending":
        raise ValueError("این سفارش قبلاً بررسی شده است.")

    if not order.get("receipt_file_id"):
        raise ValueError("برای این سفارش هنوز رسیدی ثبت نشده است.")

    result = approve_order(order_id)

    if not result:
        raise ValueError("تأیید پرداخت انجام نشد.")

    return {
        "success": True,
        "order_id": order_id,
        "user_id": order["user_id"],
        "amount": order["amount"],
        "kind": order["kind"],
        "admin_id": admin_id,
    }


def decline_payment(order_id: int, admin_id: int):
    """
    رد پرداخت توسط مدیر
    """
    order = get_order(order_id)

    if not order:
        raise ValueError("سفارش پیدا نشد.")

    if order["status"] != "pending":
        raise ValueError("این سفارش قبلاً بررسی شده است.")

    result = reject_order(order_id)

    if not result:
        raise ValueError("رد سفارش انجام نشد.")

    return {
        "success": True,
        "order_id": order_id,
        "user_id": order["user_id"],
        "admin_id": admin_id,
    }


def list_pending_payments():
    """
    دریافت سفارش‌های در انتظار بررسی مدیر
    """
    return get_pending_orders()
  
