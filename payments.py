
from database import (
    create_order,
    attach_receipt,
    get_order,
    approve_order,
    reject_order,
    get_pending_orders,
    get_subscription_status,
    reserve_subscription_quota as db_reserve_subscription_quota,
    complete_subscription_reservation,
    cancel_subscription_reservation,
    reserve_single_download,
    complete_single_download,
    cancel_single_download,
    get_available_single_downloads,
    get_available_free_downloads,
    reserve_free_download,
    complete_free_download,
    cancel_free_download,
    SINGLE_PRICE,
    PLANS,
)


def create_subscription_order(user_id, plan_key):
    plan = PLANS.get(plan_key)

    if not plan:
        raise ValueError("طرح اشتراک نامعتبر است.")

    order_id = create_order(
        user_id=user_id,
        kind="subscription",
        plan_key=plan_key,
        amount=plan["price"],
    )

    return get_order(order_id)


def create_single_order(user_id):
    order_id = create_order(
        user_id=user_id,
        kind="single",
        plan_key=None,
        amount=SINGLE_PRICE,
    )

    return get_order(order_id)


def submit_receipt(order_id, file_id):
    order = get_order(order_id)

    if not order:
        raise ValueError("سفارش پیدا نشد.")

    if order["status"] != "pending":
        raise ValueError("این سفارش در وضعیت انتظار نیست.")

    return attach_receipt(order_id, file_id)


def get_payment_order(order_id):
    return get_order(order_id)


def confirm_payment(order_id, admin_id=None):
    order = get_order(order_id)

    if not order:
        raise ValueError("سفارش پیدا نشد.")

    if order["status"] != "pending":
        raise ValueError("این سفارش قبلاً بررسی شده است.")

    if not order.get("receipt_file_id"):
        raise ValueError("برای این سفارش رسید پرداخت ثبت نشده است.")

    result = approve_order(order_id)

    if not result:
        raise ValueError("تأیید پرداخت انجام نشد.")

    return {
        "order_id": order_id,
        "user_id": order["user_id"],
        "amount": order["amount"],
        "kind": order["kind"],
        "plan_key": order.get("plan_key"),
        "admin_id": admin_id,
    }


def decline_payment(order_id):
    order = get_order(order_id)

    if not order:
        raise ValueError("سفارش پیدا نشد.")

    if order["status"] != "pending":
        raise ValueError("این سفارش قبلاً بررسی شده است.")

    return reject_order(order_id)


def list_pending_payments():
    return get_pending_orders()


def subscription_status(user_id):
    return get_subscription_status(user_id)


def reserve_subscription_quota(user_id, estimated_bytes):
    return db_reserve_subscription_quota(
        user_id,
        estimated_bytes,
    )


def finish_subscription_quota(token, actual_bytes=None):
    return complete_subscription_reservation(
        token,
        actual_bytes,
    )


def cancel_subscription_quota(token):
    return cancel_subscription_reservation(token)


def reserve_single_order(user_id, estimated_bytes):
    return reserve_single_download(
        user_id,
        estimated_bytes,
    )


def finish_single_order(token, actual_bytes=None):
    return complete_single_download(
        token,
        actual_bytes,
    )


def cancel_single_order(token):
    return cancel_single_download(token)


def available_single_downloads(user_id):
    return get_available_single_downloads(user_id)


def available_free_downloads(user_id):
    return get_available_free_downloads(user_id)


def reserve_free_order(user_id, estimated_bytes):
    return reserve_free_download(
        user_id,
        estimated_bytes,
    )


def finish_free_order(token, actual_bytes=None):
    return complete_free_download(
        token,
        actual_bytes,
    )


def cancel_free_order(token):
    return cancel_free_download(token)
