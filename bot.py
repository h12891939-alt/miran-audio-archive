
import os
import logging

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from database import (
    init_db,
    PLANS,
    get_subscription_status,
)

from payments import (
    create_subscription_order,
    create_single_order,
    submit_receipt,
    confirm_payment,
    decline_payment,
)


# -----------------------------
# تنظیمات
# -----------------------------

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))

CARD_NUMBER = os.getenv("CARD_NUMBER", "")
CARD_HOLDER = os.getenv("CARD_HOLDER", "")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(__name__)


# -----------------------------
# ابزارهای عمومی
# -----------------------------

def main_menu():
    keyboard = [
        [
            InlineKeyboardButton("🎵 دانلود تکی", callback_data="single"),
        ],
        [
            InlineKeyboardButton("📅 اشتراک روزانه", callback_data="plan:daily"),
            InlineKeyboardButton("📆 اشتراک هفتگی", callback_data="plan:weekly"),
        ],
        [
            InlineKeyboardButton("🗓 اشتراک ماهانه", callback_data="plan:monthly"),
        ],
        [
            InlineKeyboardButton("📊 وضعیت اشتراک", callback_data="status"),
        ],
        [
            InlineKeyboardButton("ℹ️ راهنما", callback_data="help"),
        ],
    ]

    return InlineKeyboardMarkup(keyboard)


def payment_keyboard(order_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📤 ارسال رسید پرداخت",
                callback_data=f"receipt:{order_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "🏠 بازگشت به منوی اصلی",
                callback_data="home",
            )
        ],
    ])


def admin_keyboard(order_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✅ تأیید پرداخت",
                callback_data=f"admin:approve:{order_id}",
            ),
            InlineKeyboardButton(
                "❌ رد پرداخت",
                callback_data=f"admin:reject:{order_id}",
            ),
        ]
    ])


def format_amount(amount):
    return f"{int(amount):,} تومان"


async def show_payment_details(
    update,
    context,
    order,
):
    user = update.effective_user

    context.user_data["pending_order_id"] = order["order_id"]

    text = (
        "💳 <b>اطلاعات پرداخت</b>\n\n"
        f"شماره سفارش: <code>{order['order_id']}</code>\n"
        f"نوع سفارش: {order['title']}\n"
        f"مبلغ قابل پرداخت: <b>{format_amount(order['amount'])}</b>\n\n"
        f"شماره کارت:\n<code>{CARD_NUMBER}</code>\n\n"
        f"به نام:\n<b>{CARD_HOLDER}</b>\n\n"
        "پس از پرداخت، تصویر یا فایل رسید را از طریق دکمه زیر ارسال کنید."
    )

    await update.effective_message.reply_text(
        text,
        parse_mode="HTML",
        reply_markup=payment_keyboard(order["order_id"]),
    )


# -----------------------------
# شروع ربات
# -----------------------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    welcome = (
        f"سلام {user.first_name} عزیز 🌹\n\n"
        "به آرشیو صوتی میران خوش آمدید.\n\n"
        "از منوی زیر سرویس موردنظر خود را انتخاب کنید."
    )

    await update.message.reply_text(
        welcome,
        reply_markup=main_menu(),
    )


# -----------------------------
# راهنما
# -----------------------------

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "📚 <b>راهنمای استفاده از ربات</b>\n\n"
        "۱. ابتدا سرویس موردنظر خود را انتخاب کنید.\n"
        "۲. مبلغ سفارش را به شماره کارت اعلام‌شده واریز کنید.\n"
        "۳. رسید پرداخت را ارسال کنید.\n"
        "۴. پس از بررسی و تأیید مدیر، سفارش شما فعال می‌شود.\n\n"
        "⚠️ قابلیت دریافت لینک و تبدیل فایل در مرحله تکمیل فنی ربات قرار دارد."
    )

    await update.message.reply_text(
        text,
        parse_mode="HTML",
        reply_markup=main_menu(),
    )


# -----------------------------
# مدیریت دکمه‌ها
# -----------------------------

async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    data = query.data

    if data == "home":
        await query.message.reply_text(
            "منوی اصلی:",
            reply_markup=main_menu(),
        )
        return

    if data == "help":
        await query.message.reply_text(
            "برای خرید، ابتدا یکی از سرویس‌ها را انتخاب کنید.\n"
            "سپس پرداخت و ارسال رسید را انجام دهید."
        )
        return

    # سفارش دانلود تکی
    if data == "single":
        try:
            order = create_single_order(user_id)

            await show_payment_details(
                update,
                context,
                order,
            )

        except Exception:
            logger.exception("Single order error")
            await query.message.reply_text(
                "در ایجاد سفارش مشکلی پیش آمد. لطفاً دوباره تلاش کنید."
            )

        return

    # سفارش اشتراک
    if data.startswith("plan:"):
        plan_key = data.split(":", 1)[1]

        if plan_key not in PLANS:
            await query.message.reply_text("طرح انتخاب‌شده معتبر نیست.")
            return

        try:
            order = create_subscription_order(
                user_id,
                plan_key,
            )

            await show_payment_details(
                update,
                context,
                order,
            )

        except Exception:
            logger.exception("Subscription order error")
            await query.message.reply_text(
                "در ایجاد سفارش مشکلی پیش آمد. لطفاً دوباره تلاش کنید."
            )

        return

    # وضعیت اشتراک
    if data == "status":
        try:
            status = get_subscription_status(user_id)

            if not status:
                text = (
                    "شما در حال حاضر اشتراک فعالی ندارید.\n"
                    "برای خرید اشتراک از منوی اصلی استفاده کنید."
                )
            else:
                text = (
                    "📊 <b>وضعیت اشتراک شما</b>\n\n"
                    f"<code>{status}</code>"
                )

            await query.message.reply_text(
                text,
                parse_mode="HTML",
            )

        except Exception:
            logger.exception("Subscription status error")
            await query.message.reply_text(
                "امکان دریافت وضعیت اشتراک وجود ندارد."
            )

        return

    # درخواست ارسال رسید
    if data.startswith("receipt:"):
        order_id = int(data.split(":")[1])

        context.user_data["pending_order_id"] = order_id

        await query.message.reply_text(
            "📤 لطفاً تصویر یا فایل رسید پرداخت همین سفارش را ارسال کنید."
        )

        return

    # تأیید پرداخت توسط مدیر
    if data.startswith("admin:approve:"):
        if user_id != OWNER_ID or OWNER_ID == 0:
            await query.message.reply_text("شما اجازه دسترسی ندارید.")
            return

        order_id = int(data.split(":")[2])

        try:
            result = confirm_payment(order_id, user_id)

            await query.message.reply_text(
                f"✅ سفارش {order_id} تأیید شد."
            )

            try:
                await context.bot.send_message(
                    chat_id=result["user_id"],
                    text=(
                        "✅ پرداخت شما تأیید شد.\n\n"
                        f"شماره سفارش: {order_id}\n"
                        "درخواست شما برای فعال‌سازی ثبت شد."
                    ),
                )
            except Exception:
                logger.exception("User notification failed")

        except Exception as error:
            await query.message.reply_text(
                f"خطا در تأیید سفارش: {error}"
            )

        return

    # رد پرداخت توسط مدیر
    if data.startswith("admin:reject:"):
        if user_id != OWNER_ID or OWNER_ID == 0:
            await query.message.reply_text("شما اجازه دسترسی ندارید.")
            return

        order_id = int(data.split(":")[2])

        try:
            result = decline_payment(order_id, user_id)

            await query.message.reply_text(
                f"❌ سفارش {order_id} رد شد."
            )

            try:
                await context.bot.send_message(
                    chat_id=result["user_id"],
                    text=(
                        "❌ رسید پرداخت شما تأیید نشد.\n\n"
                        "در صورت اشتباه، لطفاً با پشتیبانی تماس بگیرید."
                    ),
                )
            except Exception:
                logger.exception("User notification failed")

        except Exception as error:
            await query.message.reply_text(
                f"خطا در رد سفارش: {error}"
            )

        return


# -----------------------------
# دریافت رسید پرداخت
# -----------------------------

async def receipt_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user
    order_id = context.user_data.get("pending_order_id")

    if not order_id:
        await update.message.reply_text(
            "ابتدا یک سفارش ایجاد کنید و سپس رسید پرداخت را بفرستید."
        )
        return

    file_id = None

    if update.message.photo:
        file_id = update.message.photo[-1].file_id

    elif update.message.document:
        file_id = update.message.document.file_id

    if not file_id:
        await update.message.reply_text(
            "لطفاً تصویر یا فایل رسید را ارسال کنید."
        )
        return

    try:
        submit_receipt(order_id, file_id)

        await update.message.reply_text(
            "✅ رسید شما دریافت شد.\n"
            "پس از بررسی مدیر، نتیجه برای شما ارسال می‌شود."
        )

        if OWNER_ID != 0:
            caption = (
                "🔔 <b>رسید پرداخت جدید</b>\n\n"
                f"شماره سفارش: <code>{order_id}</code>\n"
                f"شناسه کاربر: <code>{user.id}</code>\n"
                f"نام کاربر: {user.first_name}\n"
                f"نام کاربری: @{user.username or 'ندارد'}"
            )

            keyboard = admin_keyboard(order_id)

            if update.message.photo:
                await context.bot.send_photo(
                    chat_id=OWNER_ID,
                    photo=file_id,
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
            else:
                await context.bot.send_document(
                    chat_id=OWNER_ID,
                    document=file_id,
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )

        else:
            logger.warning(
                "OWNER_ID is not configured. Admin notification skipped."
            )

        context.user_data.pop("pending_order_id", None)

    except Exception:
        logger.exception("Receipt processing error")

        await update.message.reply_text(
            "در ثبت رسید مشکلی پیش آمد. لطفاً با پشتیبانی تماس بگیرید."
        )


# -----------------------------
# اجرای ربات
# -----------------------------

def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN در تنظیمات محیطی وارد نشده است.")

    init_db()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))

    application.add_handler(
        CallbackQueryHandler(button_handler)
    )

    application.add_handler(
        MessageHandler(
            filters.PHOTO | filters.Document.ALL,
            receipt_handler,
        )
    )

    logger.info("Miran Audio Archive bot started.")

    application.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


if __name__ == "__main__":
    main()
            
