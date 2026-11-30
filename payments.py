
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
    get_available_free_downloads,
    reserve_free_download,
    complete_free_download,
    cancel_free_download,
    SINGLE_PRICE,
    PLANS,
)


def create_subscription_order(user_id: int, plan_key: str):
    plan = PLANS.get(plan_key)

    if not plan:
        raise ValueError("طرح اشتراک معتبر نیست.")

    order_id = create_order(
        user_id=user_id,
        kind="subscription",
        plan_key=plan_key,
        amount=plan["price"],
    )

    return get_order(order_id)


def create_single_order(user_id: int):
    order_id = create_order(
        user_id=user_id,
        kind="single",
        plan_key="single",
        amount=SINGLE_PRICE,
    )

    return get_order(order_id)


def submit_receipt(order_id: str, file_id: str):
    order = get_order(order_id)

    if not order:
        return False

    if order["status"] != "pending":
        return False

    if not file_id:
        return False

    return attach_receipt(order_id, file_id)


def get_payment_order(order_id: str):
    return get_order(order_id)


def confirm_payment(order_id: str, admin_id: int = None):
    order = get_order(order_id)

    if not order:
        return None

    if order["status"] != "pending":
        return None

    if not order.get("receipt_file_id"):
        return None

    if not approve_order(order_id):
        return None

    return {
        "order_id": order_id,
        "user_id": order["user_id"],
        "amount": order["amount"],
        "kind": order["kind"],
        "plan_key": order["plan_key"],
        "admin_id": admin_id,
    }


def decline_payment(order_id: str):
    order = get_order(order_id)

    if not order or order["status"] != "pending":
        return False

    return reject_order(order_id)


def list_pending_payments():
    return get_pending_orders()


def subscription_status(user_id: int):
    return get_subscription_status(user_id)


def reserve_subscription_quota(
    user_id: int,
    estimated_bytes: int,
):
    return globals()["reserve_subscription_quota_db"](
        user_id, estimated_bytes
    )


# نام‌های داخلی دیتابیس برای جلوگیری از تداخل
reserve_subscription_quota_db = reserve_subscription_quota


def finish_subscription_quota(
    token: str,
    actual_bytes: int = None,
):
    return complete_subscription_reservation(
        token, actual_bytes
    )


def cancel_subscription_quota(token: str):
    return cancel_subscription_reservation(token)


def reserve_single_order(
    user_id: int,
    estimated_bytes: int,
):
    return reserve_single_download(
        user_id, estimated_bytes
    )


def finish_single_order(token: str, actual_bytes: int):
    return complete_single_download(token, actual_bytes)


def cancel_single_order(token: str):
    return cancel_single_download(token)


def available_single_downloads(user_id: int):
    return get_available_single_downloads(user_id)


def available_free_downloads(user_id: int):
    return get_available_free_downloads(user_id)


def reserve_free_order(
    user_id: int,
    estimated_bytes: int,
):
    return reserve_free_download(user_id, estimated_bytes)


def finish_free_order(token: str, actual_bytes: int):
    return complete_free_download(token, actual_bytes)


def cancel_free_order(token: str):
    return cancel_free_download(token)
