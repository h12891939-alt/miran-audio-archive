
import os
import re
import uuid
import shutil
import logging
import asyncio

from pathlib import Path
from urllib.parse import urlparse

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.constants import ChatAction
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
    save_user,
    PLANS,
)

from payments import (
    create_subscription_order,
    create_single_order,
    submit_receipt,
    get_payment_order,
    confirm_payment,
    decline_payment,
    list_pending_payments,
    subscription_status,
    reserve_subscription_quota,
    finish_subscription_quota,
    cancel_subscription_quota,
    reserve_single_order,
    finish_single_order,
    cancel_single_order,
    available_single_downloads,
    available_free_downloads,
    reserve_free_order,
    finish_free_order,
    cancel_free_order,
)

from downloader import (
    download_media,
    cleanup_download,
    MAX_SOURCE_BYTES,
)

from media import (
    convert_audio,
    convert_video,
    format_size,
    MAX_OUTPUT_BYTES as MEDIA_MAX_OUTPUT_BYTES,
)


# =========================================================
# تنظیمات
# =========================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "1572573140"))

CARD_NUMBER = os.getenv("CARD_NUMBER", "")
CARD_HOLDER = os.getenv("CARD_HOLDER", "")

SAVE_DIR = Path(os.getenv("SAVE_DIR", "/app/audio_files"))
TEMP_DIR = Path(os.getenv("TEMP_DIR", "/app/temp"))

MAX_TELEGRAM_DOWNLOAD_BYTES = (
    int(os.getenv("MAX_TELEGRAM_DOWNLOAD_MB", "20"))
    * 1024 * 1024
)

TELEGRAM_UPLOAD_LIMIT = (
    int(os.getenv("MAX_TELEGRAM_UPLOAD_MB", "50"))
    * 1024 * 1024
)

MAX_OUTPUT_BYTES = min(
    MEDIA_MAX_OUTPUT_BYTES,
    max(0, TELEGRAM_UPLOAD_LIMIT - 1024 * 1024),
)

FREE_MAX_BYTES = 1024 ** 3
SINGLE_MAX_BYTES = 1024 ** 3

MAX_CONCURRENT_JOBS = 2

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger("miran")

JOB_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_JOBS)
USER_LOCKS = {}


def get_user_lock(user_id):
    if user_id not in USER_LOCKS:
        USER_LOCKS[user_id] = asyncio.Lock()

    return USER_LOCKS[user_id]


# =========================================================
# ابزارهای عمومی
# =========================================================

def format_bytes(value):
    try:
        return format_size(int(value))
    except Exception:
        return str(value)


def safe_filename(name):
    name = Path(name or "media").name
    name = re.sub(r"[^\w.\-]+", "_", name)
    name = name.strip("._")
    return name[:100] or "media"


def user_archive_dir(user_id):
    path = SAVE_DIR / str(user_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_directories():
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    TEMP_DIR.mkdir(parents=True, exist_ok=True)


def is_owner(user_id):
    return bool(OWNER_ID and int(user_id) == OWNER_ID)


def is_valid_url(text):
    try:
        parsed = urlparse(text.strip())

        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
        )
    except Exception:
        return False


def main_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🎧 شروع پردازش فایل یا لینک",
                callback_data="process",
            )
        ],
        [
            InlineKeyboardButton(
                "💳 خرید اشتراک",
                callback_data="plans",
            ),
            InlineKeyboardButton(
                "📦 دانلود تکی",
                callback_data="buy_single",
            ),
        ],
        [
            InlineKeyboardButton(
                "📊 وضعیت حساب من",
                callback_data="status",
            ),
        ],
        [
            InlineKeyboardButton(
                "ℹ️ راهنما",
                callback_data="help",
            ),
        ],
    ])


def plans_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "اشتراک روزانه - ۶۵ هزار تومان",
                callback_data="buy_daily",
            )
        ],
        [
            InlineKeyboardButton(
                "اشتراک هفتگی - ۱۵۰ هزار تومان",
                callback_data="buy_weekly",
            )
        ],
        [
            InlineKeyboardButton(
                "اشتراک ماهانه - ۳۰۰ هزار تومان",
                callback_data="buy_monthly",
            )
        ],
        [
            InlineKeyboardButton(
                "بازگشت",
                callback_data="home",
            )
        ],
    ])


def payment_keyboard(order_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📎 ارسال رسید پرداخت",
                callback_data=f"receipt:{order_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "بازگشت به منوی اصلی",
                callback_data="home",
            )
        ],
    ])


def format_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🎵 تبدیل به MP3",
                callback_data="format:mp3",
            )
        ],
        [
            InlineKeyboardButton(
                "🎬 تبدیل به MP4",
                callback_data="format:mp4",
            )
        ],
        [
            InlineKeyboardButton(
                "لغو",
                callback_data="cancel_job",
            )
        ],
    ])


def admin_keyboard(order_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✅ تأیید پرداخت",
                callback_data=f"admin_approve:{order_id}",
            ),
            InlineKeyboardButton(
                "❌ رد پرداخت",
                callback_data=f"admin_reject:{order_id}",
            ),
        ]
    ])


async def safe_owner_message(context, text, reply_markup=None):
    if not OWNER_ID:
        return

    try:
        await context.bot.send_message(
            chat_id=OWNER_ID,
            text=text,
            reply_markup=reply_markup,
        )
    except Exception:
        logger.exception("ارسال پیام به مدیر ناموفق بود.")


async def save_telegram_user(update):
    user = update.effective_user

    if user:
        save_user(
            user_id=user.id,
            username=user.username,
        )


# =========================================================
# شروع و راهنما
# =========================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await save_telegram_user(update)
    context.user_data.clear()

    await update.effective_message.reply_text(
        "سلام! به آرشیو صوتی میران خوش آمدید. 🎧\n\n"
        "هر کاربر جدید دو دانلود رایگان تا سقف یک گیگابایت "
        "دریافت می‌کند.\n\n"
        "از منوی زیر می‌توانید فایل یا لینک خود را پردازش کنید، "
        "اشتراک بخرید یا وضعیت حساب خود را ببینید.",
        reply_markup=main_keyboard(),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "راهنمای استفاده از Miran Audio Archive\n\n"
        "۱. دو دانلود رایگان اولیه در اختیار کاربران جدید است.\n"
        "۲. پس از اتمام دانلودهای رایگان، می‌توانید اشتراک بخرید.\n"
        "۳. فایل صوتی، ویدئویی یا لینک را ارسال کنید.\n"
        "۴. فرمت خروجی را انتخاب کنید.\n\n"
        "تعرفه‌ها:\n"
        "دانلود تکی: ۵۰ هزار تومان، حداکثر یک گیگابایت\n"
        "روزانه: ۶۵ هزار تومان، ۲ گیگابایت\n"
        "هفتگی: ۱۵۰ هزار تومان، ۶ گیگابایت\n"
        "ماهانه: ۳۰۰ هزار تومان، ۵۰ گیگابایت\n\n"
        "فرمت‌های خروجی:\n"
        "🎵 MP3 برای صوت\n"
        "🎬 MP4 برای ویدئو\n\n"
        "فقط محتوای عمومی و مجاز قابل پردازش است. "
        "برخی سایت‌ها ممکن است دریافت محتوا را محدود کنند."
    )

    await update.effective_message.reply_text(
        text,
        reply_markup=main_keyboard(),
    )


# =========================================================
# وضعیت حساب
# =========================================================

async def show_status(update, context):
    user = update.effective_user

    if not user:
        return

    user_id = user.id

    if is_owner(user_id):
        await update.effective_message.reply_text(
            "👑 حساب مالک ربات\n\n"
            "وضعیت: دسترسی نامحدود\n"
            "محدودیت سهمیه و پرداخت: ندارد",
            reply_markup=main_keyboard(),
        )
        return

    status = subscription_status(user_id)
    singles = available_single_downloads(user_id)
    free_downloads = available_free_downloads(user_id)

    text = "📊 وضعیت حساب شما\n\n"

    if status and status.get("active"):
        plan_title = PLANS.get(
            status.get("plan_key"),
            {},
        ).get("title", "اشتراک")

        used = status.get("used_bytes", 0)
        quota = status.get("quota_bytes", 0)
        remaining = status.get("remaining_bytes", 0)
        seconds = max(0, status.get("time_remaining", 0))

        hours = seconds // 3600
        minutes = (seconds % 3600) // 60

        text += (
            f"طرح فعال: {plan_title}\n"
            f"مصرف‌شده: {format_bytes(used)}\n"
            f"کل سهمیه: {format_bytes(quota)}\n"
            f"باقی‌مانده: {format_bytes(remaining)}\n"
            f"زمان باقی‌مانده: {hours} ساعت و {minutes} دقیقه\n\n"
        )
    else:
        text += "اشتراک فعالی ندارید.\n\n"

    text += (
        f"دانلود رایگان باقی‌مانده: {free_downloads}\n"
        f"دانلود تکی باقی‌مانده: {singles}\n\n"
        "برای خرید اشتراک یا دانلود تکی از منوی اصلی استفاده کنید."
    )

    await update.effective_message.reply_text(
        text,
        reply_markup=main_keyboard(),
    )


# =========================================================
# ایجاد سفارش و نمایش اطلاعات کارت
# =========================================================

async def send_order_payment(update, context, order):
    if not CARD_NUMBER or not CARD_HOLDER:
        await update.effective_message.reply_text(
            "اطلاعات کارت بانکی هنوز توسط مدیر تنظیم نشده است."
        )
        return

    context.user_data.pop("awaiting_source", None)
    context.user_data.pop("pending_source", None)
    context.user_data.pop("pending_order_id", None)

    text = (
        "💳 اطلاعات پرداخت\n\n"
        f"سفارش: {order['title']}\n"
        f"شماره سفارش: {order['order_id']}\n"
        f"مبلغ: {order['amount']:,} تومان\n\n"
        f"شماره کارت:\n{CARD_NUMBER}\n\n"
        f"به نام:\n{CARD_HOLDER}\n\n"
        "پس از پرداخت، تصویر یا فایل رسید را ارسال کنید."
    )

    await update.effective_message.reply_text(
        text,
        reply_markup=payment_keyboard(order["order_id"]),
    )


async def buy_plan(update, context, plan_key):
    order = create_subscription_order(
        user_id=update.effective_user.id,
        plan_key=plan_key,
    )

    await send_order_payment(update, context, order)


async def buy_single(update, context):
    order = create_single_order(
        user_id=update.effective_user.id,
    )

    await send_order_payment(update, context, order)


# =========================================================
# شروع پردازش
# =========================================================

async def begin_processing(update, context):
    user_id = update.effective_user.id

    if not is_owner(user_id):
        status = subscription_status(user_id)
        singles = available_single_downloads(user_id)
        free_downloads = available_free_downloads(user_id)

        has_subscription = bool(
            status and status.get("active")
        )

        if not has_subscription and singles <= 0 and free_downloads <= 0:
            await update.effective_message.reply_text(
                "دانلودهای رایگان شما تمام شده است.\n"
                "برای ادامه، اشتراک یا دانلود تکی تهیه کنید.",
                reply_markup=main_keyboard(),
            )
            return

    context.user_data["awaiting_source"] = True
    context.user_data.pop("pending_source", None)

    await update.effective_message.reply_text(
        "فایل صوتی، ویدئویی یا لینک موردنظر را ارسال کنید."
    )


# =========================================================
# دریافت فایل یا لینک
# =========================================================

async def receive_source(update, context):
    message = update.effective_message
    user = update.effective_user

    if not message or not user:
        return

    if not context.user_data.get("awaiting_source"):
        return

    source = None

    if message.text:
        text = message.text.strip()

        if not is_valid_url(text):
            await message.reply_text(
                "لطفاً یک لینک معتبر با شروع http یا https ارسال کنید."
            )
            return

        source = {
            "type": "url",
            "url": text,
        }

    elif message.document:
        doc = message.document
        mime = doc.mime_type or ""
        filename = doc.file_name or "media"

        if not (
            mime.startswith("audio/")
            or mime.startswith("video/")
        ):
            await message.reply_text(
                "این فایل از نوع صوتی یا ویدئویی نیست."
            )
            return

        if (
            doc.file_size is not None
            and doc.file_size > MAX_TELEGRAM_DOWNLOAD_BYTES
        ):
            await message.reply_text(
                "حجم فایل از محدودیت دریافت فعلی ربات بیشتر است."
            )
            return

        source = {
            "type": "telegram",
            "file_id": doc.file_id,
            "file_size": doc.file_size or 0,
            "filename": filename,
            "media_type": mime,
        }

    elif message.audio:
        item = message.audio

        if (
            item.file_size is not None
            and item.file_size > MAX_TELEGRAM_DOWNLOAD_BYTES
        ):
            await message.reply_text(
                "حجم فایل از محدودیت دریافت فعلی ربات بیشتر است."
            )
            return

        source = {
            "type": "telegram",
            "file_id": item.file_id,
            "file_size": item.file_size or 0,
            "filename": item.file_name or "audio.mp3",
            "media_type": "audio",
        }

    elif message.voice:
        item = message.voice

        if (
            item.file_size is not None
            and item.file_size > MAX_TELEGRAM_DOWNLOAD_BYTES
        ):
            await message.reply_text(
                "حجم فایل از محدودیت دریافت فعلی ربات بیشتر است."
            )
            return

        source = {
            "type": "telegram",
            "file_id": item.file_id,
            "file_size": item.file_size or 0,
            "filename": "voice.ogg",
            "media_type": "audio",
        }

    elif message.video:
        item = message.video

        if (
            item.file_size is not None
            and item.file_size > MAX_TELEGRAM_DOWNLOAD_BYTES
        ):
            await message.reply_text(
                "حجم فایل از محدودیت دریافت فعلی ربات بیشتر است."
            )
            return

        source = {
            "type": "telegram",
            "file_id": item.file_id,
            "file_size": item.file_size or 0,
            "filename": item.file_name or "video.mp4",
            "media_type": "video",
        }

    else:
        await message.reply_text(
            "لطفاً فایل صوتی، ویدئویی یا لینک معتبر ارسال کنید."
        )
        return

    context.user_data["pending_source"] = source
    context.user_data["awaiting_source"] = False

    if (
        source["type"] == "telegram"
        and source["media_type"].startswith("audio")
    ):
        await message.reply_text(
            "فرمت خروجی صوتی است. لطفاً انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🎵 خروجی MP3",
                        callback_data="format:mp3",
                    )
                ],
                [
                    InlineKeyboardButton(
                        "لغو",
                        callback_data="cancel_job",
                    )
                ],
            ]),
        )
    else:
        await message.reply_text(
            "فرمت خروجی را انتخاب کنید:",
            reply_markup=format_keyboard(),
        )


# =========================================================
# دریافت فایل از تلگرام
# =========================================================

async def download_telegram_file(bot, file_id, destination):
    telegram_file = await bot.get_file(file_id)

    await telegram_file.download_to_drive(
        custom_path=str(destination),
        read_timeout=300,
        write_timeout=300,
        connect_timeout=60,
    )

    if not destination.is_file():
        raise RuntimeError("فایل دریافتی پیدا نشد.")

    actual_size = destination.stat().st_size

    if actual_size <= 0:
        raise RuntimeError("فایل دریافتی خالی است.")

    if actual_size > MAX_TELEGRAM_DOWNLOAD_BYTES:
        raise RuntimeError("حجم واقعی فایل بیش از حد مجاز است.")

    return destination


# =========================================================
# آزادسازی رزرو
# =========================================================

def cancel_reservation(mode, token):
    if not token:
        return

    if mode == "subscription":
        cancel_subscription_quota(token)

    elif mode == "free":
        cancel_free_order(token)

    elif mode == "single":
        cancel_single_order(token)


def finish_reservation(mode, token, actual_bytes):
    if mode == "subscription":
        return finish_subscription_quota(token, actual_bytes)

    if mode == "free":
        return finish_free_order(token, actual_bytes)

    if mode == "single":
        return finish_single_order(token, actual_bytes)

    return False


# =========================================================
# پردازش فایل
# =========================================================

async def process_source(update, context, output_format):
    message = update.effective_message
    user = update.effective_user

    if not message or not user:
        return

    user_id = user.id
    owner = is_owner(user_id)

    user_lock = get_user_lock(user_id)

    if user_lock.locked():
        await message.reply_text(
            "در حال حاضر یک پردازش برای شما در جریان است. "
            "لطفاً تا پایان آن صبر کنید."
        )
        return

    async with user_lock:
        source = context.user_data.get("pending_source")

        if not source:
            await message.reply_text(
                "فایلی برای پردازش انتخاب نشده است."
            )
            return

        job_id = uuid.uuid4().hex
        job_dir = TEMP_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        downloaded_result = None
        source_path = None
        output_path = None

        reservation_token = None
        payment_mode = None
        delivery_successful = False

        try:
            async with JOB_SEMAPHORE:
                await message.reply_text(
                    "⏳ پردازش شما آغاز شد. لطفاً منتظر بمانید."
                )

                await context.bot.send_chat_action(
                    chat_id=message.chat_id,
                    action=ChatAction.TYPING,
                )

                # دریافت منبع
                if source["type"] == "url":
                    downloaded_result = await asyncio.to_thread(
                        download_media,
                        source["url"],
                        str(TEMP_DIR),
                        MAX_SOURCE_BYTES,
                    )

                    source_path = Path(
                        downloaded_result["filepath"]
                    )

                else:
                    extension = Path(
                        safe_filename(source["filename"])
                    ).suffix or ".bin"

                    source_path = job_dir / f"source{extension}"

                    await download_telegram_file(
                        context.bot,
                        source["file_id"],
                        source_path,
                    )

                if not source_path.is_file():
                    raise RuntimeError("فایل ورودی دریافت نشد.")

                source_size = source_path.stat().st_size

                if source_size <= 0:
                    raise RuntimeError("فایل ورودی خالی است.")

                if source_size > MAX_SOURCE_BYTES:
                    raise RuntimeError(
                        "حجم فایل ورودی از سقف مجاز بیشتر است."
                    )

                # تبدیل فایل
                if output_format == "mp3":
                    output_path = job_dir / f"{job_id}.mp3"

                    await asyncio.to_thread(
                        convert_audio,
                        str(source_path),
                        str(output_path),
                        MAX_OUTPUT_BYTES,
                    )

                elif output_format == "mp4":
                    output_path = job_dir / f"{job_id}.mp4"

                    await asyncio.to_thread(
                        convert_video,
                        str(source_path),
                        str(output_path),
                        MAX_OUTPUT_BYTES,
                    )

                else:
                    raise ValueError("فرمت خروجی نامعتبر است.")

                if not output_path.is_file():
                    raise RuntimeError("فایل خروجی ساخته نشد.")

                actual_bytes = output_path.stat().st_size

                if actual_bytes <= 0:
                    raise RuntimeError("فایل خروجی خالی است.")

                if actual_bytes > MAX_OUTPUT_BYTES:
                    raise RuntimeError(
                        "حجم فایل خروجی از محدودیت ارسال بیشتر است."
                    )

                # مالک ربات سهمیه و پرداخت ندارد.
                if not owner:

                    # اولویت اول: اشتراک فعال
                    status = subscription_status(user_id)

                    if (
                        status
                        and status.get("active")
                        and status.get("remaining_bytes", 0) >= actual_bytes
                    ):
                        reservation_token = reserve_subscription_quota(
                            user_id,
                            actual_bytes,
                        )

                        if reservation_token:
                            payment_mode = "subscription"

                    # اولویت دوم: دانلود رایگان
                    if (
                        not reservation_token
                        and actual_bytes <= FREE_MAX_BYTES
                    ):
                        reservation_token = reserve_free_order(
                            user_id,
                            actual_bytes,
                        )

                        if reservation_token:
                            payment_mode = "free"

                    # اولویت سوم: دانلود تکی خریداری‌شده
                    if (
                        not reservation_token
                        and actual_bytes <= SINGLE_MAX_BYTES
                    ):
                        reservation_token = reserve_single_order(
                            user_id,
                            actual_bytes,
                        )

                        if reservation_token:
                            payment_mode = "single"

                    if not reservation_token:
                        await message.reply_text(
                            "سهمیه کافی برای تحویل این فایل ندارید.\n\n"
                            "لطفاً اشتراک مناسب یا دانلود تکی تهیه کنید.",
                            reply_markup=main_keyboard(),
                        )
                        return

                # تحویل فایل
                with open(output_path, "rb") as file_obj:
                    await message.reply_document(
                        document=file_obj,
                        filename=f"Miran_{output_path.name}",
                        caption=(
                            "✅ پردازش با موفقیت انجام شد.\n"
                            f"حجم فایل: {format_bytes(actual_bytes)}"
                        ),
                        read_timeout=300,
                        write_timeout=300,
                        connect_timeout=60,
                    )

                delivery_successful = True

                # ثبت مصرف پس از تحویل موفق
                if not owner and reservation_token:
                    completed = finish_reservation(
                        payment_mode,
                        reservation_token,
                        actual_bytes,
                    )

                    if completed:
                        reservation_token = None
                    else:
                        logger.error(
                            "ثبت مصرف ناموفق بود. user_id=%s job_id=%s",
                            user_id,
                            job_id,
                        )

                        await safe_owner_message(
                            context,
                            "⚠️ فایل تحویل شد اما ثبت مصرف ناموفق بود.\n"
                            f"شناسه کاربر: {user_id}\n"
                            f"شناسه پردازش: {job_id}",
                        )

                context.user_data.pop("pending_source", None)

                await message.reply_text(
                    "پردازش پایان یافت. برای کار بعدی از منوی اصلی استفاده کنید.",
                    reply_markup=main_keyboard(),
                )

        except Exception:
            logger.exception(
                "پردازش ناموفق بود. user_id=%s job_id=%s",
                user_id,
                job_id,
            )

            await message.reply_text(
                "متأسفانه پردازش فایل انجام نشد.\n"
                "در صورت عدم تحویل فایل، سهمیه‌ای بابت این پردازش "
                "کسر نمی‌شود.\n\n"
                "لطفاً فایل یا لینک دیگری را امتحان کنید.",
                reply_markup=main_keyboard(),
            )

        finally:
            if reservation_token and not delivery_successful:
                try:
                    cancel_reservation(
                        payment_mode,
                        reservation_token,
                    )
                except Exception:
                    logger.exception(
                        "آزادسازی رزرو سهمیه ناموفق بود."
                    )

            if downloaded_result:
                try:
                    await asyncio.to_thread(
                        cleanup_download,
                        downloaded_result,
                    )
                except Exception:
                    logger.exception(
                        "پاکسازی دانلود ناموفق بود."
                    )

            try:
                if job_dir.exists():
                    await asyncio.to_thread(
                        shutil.rmtree,
                        job_dir,
                        True,
                    )
            except Exception:
                logger.exception(
                    "پاکسازی پوشه موقت ناموفق بود."
                )


# =========================================================
# رسید پرداخت
# =========================================================

async def receive_receipt(update, context):
    message = update.effective_message
    user = update.effective_user

    if not message or not user:
        return False

    user_id = user.id
    order_id = context.user_data.get("pending_order_id")

    if not order_id:
        return False

    order = get_payment_order(order_id)

    if not order or order["user_id"] != user_id:
        context.user_data.pop("pending_order_id", None)
        await message.reply_text("سفارش معتبر نیست.")
        return True

    if order["status"] != "pending":
        context.user_data.pop("pending_order_id", None)
        await message.reply_text(
            "این سفارش قبلاً بررسی شده است."
        )
        return True

    file_id = None

    if message.photo:
        file_id = message.photo[-1].file_id

    elif message.document:
        file_id = message.document.file_id

    if not file_id:
        await message.reply_text(
            "لطفاً تصویر یا فایل رسید پرداخت را ارسال کنید."
        )
        return True

    try:
        submit_receipt(order_id, file_id)

        context.user_data.pop("pending_order_id", None)

        await message.reply_text(
            "✅ رسید پرداخت شما ثبت شد.\n"
            "پس از بررسی مدیر، نتیجه به شما اطلاع داده می‌شود.",
            reply_markup=main_keyboard(),
        )

        username = user.username or "بدون نام کاربری"

        await safe_owner_message(
            context,
            "🧾 رسید پرداخت جدید\n\n"
            f"شماره سفارش: {order_id}\n"
            f"شناسه کاربر: {user_id}\n"
            f"نام کاربری: @{username}\n"
            f"مبلغ: {order['amount']:,} تومان",
            reply_markup=admin_keyboard(order_id),
        )

        if OWNER_ID:
            try:
                await context.bot.send_document(
                    chat_id=OWNER_ID,
                    document=file_id,
                    caption=f"رسید سفارش {order_id}",
                )
            except Exception:
                logger.exception(
                    "ارسال رسید به مدیر ناموفق بود."
                )

    except Exception:
        logger.exception("ثبت رسید ناموفق بود.")

        await message.reply_text(
            "ثبت رسید انجام نشد. لطفاً دوباره تلاش کنید."
        )

    return True


# =========================================================
# پیام‌های عمومی
# =========================================================

async def message_router(update, context):
    await save_telegram_user(update)

    message = update.effective_message

    if not message:
        return

    if context.user_data.get("pending_order_id"):
        handled = await receive_receipt(update, context)

        if handled:
            return

    await receive_source(update, context)


# =========================================================
# مدیریت دکمه‌ها
# =========================================================

async def callback_handler(update, context):
    query = update.callback_query

    user = query.from_user
    user_id = user.id
    data = query.data or ""

    save_user(
        user_id,
        user.username,
    )

    if data.startswith("admin_"):
        if not is_owner(user_id):
            await query.answer(
                "شما اجازه انجام این عملیات را ندارید.",
                show_alert=True,
            )
            return
    else:
        await query.answer()

    if data == "home":
        context.user_data.clear()

        await query.edit_message_text(
            "منوی اصلی Miran Audio Archive",
            reply_markup=main_keyboard(),
        )
        return

    if data == "help":
        await query.edit_message_text(
            "راهنمای استفاده:\n\n"
            "دو دانلود رایگان اولیه در اختیار کاربران جدید است.\n"
            "پس از آن می‌توانید اشتراک یا دانلود تکی تهیه کنید.\n"
            "فایل یا لینک را ارسال کنید و فرمت خروجی را انتخاب کنید.",
            reply_markup=main_keyboard(),
        )
        return

    if data == "plans":
        await query.edit_message_text(
            "یکی از طرح‌های زیر را انتخاب کنید:",
            reply_markup=plans_keyboard(),
        )
        return

    if data == "status":
        await show_status(update, context)
        return

    if data == "process":
        await begin_processing(update, context)
        return

    if data == "buy_single":
        await buy_single(update, context)
        return

    if data.startswith("buy_"):
        plan_key = data.replace("buy_", "", 1)

        if plan_key in PLANS:
            await buy_plan(update, context, plan_key)

        return

    if data.startswith("receipt:"):
        order_id = data.split(":", 1)[1]
        order = get_payment_order(order_id)

        if (
            not order
            or order["user_id"] != user_id
            or order["status"] != "pending"
        ):
            await query.message.reply_text(
                "این سفارش معتبر نیست یا قبلاً بررسی شده است."
            )
            return

        context.user_data["pending_order_id"] = order_id

        await query.message.reply_text(
            "لطفاً تصویر یا فایل رسید پرداخت را ارسال کنید."
        )
        return

    if data == "cancel_job":
        context.user_data.pop("pending_source", None)
        context.user_data.pop("awaiting_source", None)

        await query.edit_message_text(
            "پردازش لغو شد.",
            reply_markup=main_keyboard(),
        )
        return

    if data.startswith("format:"):
        output_format = data.split(":", 1)[1]

        if output_format not in ("mp3", "mp4"):
            await query.message.reply_text(
                "فرمت نامعتبر است."
            )
            return

        if not context.user_data.get("pending_source"):
            await query.message.reply_text(
                "ابتدا فایل یا لینک را ارسال کنید."
            )
            return

        await process_source(
            update,
            context,
            output_format,
        )
        return

    # عملیات مدیر
    if data.startswith("admin_"):
        try:
            action, order_id = data.split(":", 1)

            order = get_payment_order(order_id)

            if not order:
                raise ValueError("سفارش پیدا نشد.")

            if order["status"] != "pending":
                raise ValueError("این سفارش قبلاً بررسی شده است.")

            if action == "admin_approve":
                result = confirm_payment(
                    order_id,
                    user_id,
                )

                await context.bot.send_message(
                    chat_id=result["user_id"],
                    text=(
                        "✅ پرداخت شما تأیید شد.\n\n"
                        "سفارش شما فعال شده است. "
                        "برای شروع پردازش به منوی اصلی مراجعه کنید."
                    ),
                    reply_markup=main_keyboard(),
                )

                await query.edit_message_text(
                    f"پرداخت سفارش {order_id} تأیید شد."
                )

            elif action == "admin_reject":
                decline_payment(order_id)

                await context.bot.send_message(
                    chat_id=order["user_id"],
                    text=(
                        "❌ رسید پرداخت شما تأیید نشد.\n"
                        "در صورت نیاز، سفارش جدید ثبت کنید."
                    ),
                    reply_markup=main_keyboard(),
                )

                await query.edit_message_text(
                    f"سفارش {order_id} رد شد."
                )

            else:
                await query.message.reply_text(
                    "عملیات مدیریتی نامعتبر است."
                )

        except Exception:
            logger.exception("عملیات مدیر ناموفق بود.")

            await query.message.reply_text(
                "عملیات انجام نشد. لطفاً وضعیت سفارش را بررسی کنید."
            )

        return


# =========================================================
# پنل مدیر
# =========================================================

async def admin_command(update, context):
    user = update.effective_user

    if not is_owner(user.id if user else 0):
        await update.effective_message.reply_text(
            "شما دسترسی مدیر ندارید."
        )
        return

    orders = list_pending_payments()

    if not orders:
        await update.effective_message.reply_text(
            "سفارش پرداخت در انتظار بررسی وجود ندارد."
        )
        return

    await update.effective_message.reply_text(
        f"تعداد سفارش‌های در انتظار بررسی: {len(orders)}"
    )

    for order in orders:
        text = (
            "🧾 سفارش در انتظار بررسی\n\n"
            f"شماره سفارش: {order['order_id']}\n"
            f"شناسه کاربر: {order['user_id']}\n"
            f"نوع سفارش: {order['kind']}\n"
            f"مبلغ: {order['amount']:,} تومان"
        )

        await update.effective_message.reply_text(
            text,
            reply_markup=admin_keyboard(order["order_id"]),
        )


# =========================================================
# اجرای ربات
# =========================================================

def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "متغیر BOT_TOKEN در تنظیمات محیطی تعریف نشده است."
        )

    ensure_directories()
    init_db()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        CommandHandler("help", help_command)
    )

    application.add_handler(
        CommandHandler("admin", admin_command)
    )

    application.add_handler(
        CallbackQueryHandler(callback_handler)
    )

    application.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            message_router,
        )
    )

    logger.info("Miran Audio Archive bot is starting...")

    application.run_polling(
        drop_pending_updates=False,
    )


if __name__ == "__main__":
    main()
