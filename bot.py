
import os
import logging
import asyncio
import subprocess
from pathlib import Path
from uuid import uuid4

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# -----------------------------
# تنظیمات
# -----------------------------

BOT_TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = os.getenv("OWNER_ID")

SAVE_DIR = Path(os.getenv("SAVE_DIR", "audio_files"))
SAVE_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(__name__)


# -----------------------------
# شروع ربات
# -----------------------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "سلام! 🎧\n\n"
        "به آرشیو صوتی میران خوش آمدید.\n\n"
        "فایل صوتی، ویس یا ویدیو مسیج خود را ارسال کنید "
        "تا ذخیره و برایتان ارسال شود.\n\n"
        "برای دریافت نسخه MP3، ابتدا دستور /mp3 را بفرستید "
        "و سپس فایل موردنظر را ارسال کنید."
    )


# -----------------------------
# راهنمای تبدیل MP3
# -----------------------------

async def mp3_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    context.user_data["convert_mp3"] = True

    await update.message.reply_text(
        "حالت تبدیل MP3 فعال شد. 🎵\n"
        "حالا فایل صوتی یا ویدیوی موردنظرت را ارسال کن."
    )


# -----------------------------
# دریافت و ذخیره فایل
# -----------------------------

async def receive_file(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    message = update.message

    if message is None:
        return

    media = None
    original_name = None

    if message.voice:
        media = message.voice
        original_name = "voice.ogg"

    elif message.audio:
        media = message.audio
        original_name = message.audio.file_name or "audio"

    elif message.document:
        media = message.document
        original_name = message.document.file_name or "document"

        mime = media.mime_type or ""

        if not mime.startswith("audio/") and not mime.startswith("video/"):
            await message.reply_text(
                "لطفاً فقط فایل صوتی یا ویدیویی ارسال کن."
            )
            return

    elif message.video_note:
        media = message.video_note
        original_name = "video_note.mp4"

    else:
        return

    convert_mp3 = context.user_data.pop("convert_mp3", False)

    extension = Path(original_name).suffix or ".dat"
    safe_name = f"{uuid4().hex}{extension}"

    file_path = SAVE_DIR / safe_name

    status = await message.reply_text("در حال دریافت و ذخیره فایل... ⏳")

    try:
        telegram_file = await context.bot.get_file(media.file_id)
        await telegram_file.download_to_drive(custom_path=str(file_path))

        await status.edit_text("فایل با موفقیت ذخیره شد. ✅")

        # ارسال فایل اصلی
        await message.reply_document(
            document=str(file_path),
            filename=original_name,
            caption="فایل شما با موفقیت دریافت و ذخیره شد. 🎧"
        )

        # تبدیل اختیاری به MP3
        if convert_mp3:
            await status.edit_text("در حال تبدیل فایل به MP3... 🎵")

            mp3_path = file_path.with_suffix(".mp3")

            process = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-y",
                "-i", str(file_path),
                "-vn",
                "-codec:a", "libmp3lame",
                "-q:a", "2",
                str(mp3_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            _, stderr = await process.communicate()

            if process.returncode != 0:
                logger.error(
                    "FFmpeg error: %s",
                    stderr.decode(errors="replace")
                )

                await message.reply_text(
                    "تبدیل به MP3 انجام نشد. "
                    "ممکن است فرمت فایل پشتیبانی نشود."
                )

            else:
                await message.reply_audio(
                    audio=str(mp3_path),
                    title="Miran Audio Archive"
                )

                await message.reply_document(
                    document=str(mp3_path),
                    filename=mp3_path.name,
                    caption="نسخه MP3 فایل شما آماده است. ✅"
                )

                await status.edit_text(
                    "فایل ذخیره و نسخه MP3 نیز آماده شد. ✅"
                )

        else:
            await status.edit_text(
                "عملیات با موفقیت انجام شد. ✅"
            )

    except Exception:
        logger.exception("Error while processing incoming file")

        await status.edit_text(
            "هنگام دریافت یا پردازش فایل مشکلی پیش آمد. "
            "لطفاً دوباره تلاش کن."
        )


# -----------------------------
# مدیریت خطاها
# -----------------------------

async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE
):
    logger.error(
        "An error occurred:",
        exc_info=context.error
    )


# -----------------------------
# اجرای اصلی ربات
# -----------------------------

def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is not configured in environment variables."
        )

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("mp3", mp3_command))

    app.add_handler(
        MessageHandler(
            filters.VOICE
            | filters.AUDIO
            | filters.Document.ALL
            | filters.VIDEO_NOTE,
            receive_file
        )
    )

    app.add_error_handler(error_handler)

    logger.info("Miran Audio Archive is starting...")

    # اجرای صحیح و مستقیم؛ بدون asyncio.run
    app.run_polling()


if __name__ == "__main__":
    main()
    
