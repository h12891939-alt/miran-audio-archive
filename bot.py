
import os
import asyncio
import logging
import mimetypes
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

# -------------------------
# Settings
# -------------------------

BOT_TOKEN = os.getenv("BOT_TOKEN")

SAVE_DIR = Path(os.getenv("SAVE_DIR", "audio_files"))
SAVE_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = {
    ".mp3", ".m4a", ".aac", ".wav", ".ogg", ".oga",
    ".opus", ".flac", ".wma", ".aiff", ".aif",
    ".amr", ".3gp", ".weba", ".mpga", ".mid", ".midi"
}

VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".avi", ".webm",
    ".m4v", ".3gp", ".mpeg", ".mpg", ".ts",
    ".wmv", ".flv", ".ogv"
}


# -------------------------
# Start command
# -------------------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "سلام! به آرشیو صوتی و تصویری میران خوش آمدید. 🎧\n\n"
        "فایل صوتی یا ویدیویی خود را با هر فرمت ارسال کنید.\n\n"
        "فایل صوتی به MP3 و فایل ویدیویی به MP4 تبدیل می‌شود "
        "و به صورت فایل قابل دانلود برایتان ارسال خواهد شد.\n\n"
        "دیگر نیازی به دستور جداگانه نیست."
    )


# -------------------------
# Identify incoming media
# -------------------------

def identify_media(message):
    if message.voice:
        return message.voice, "audio", "voice.ogg"

    if message.audio:
        return (
            message.audio,
            "audio",
            message.audio.file_name or "audio"
        )

    if message.video:
        return (
            message.video,
            "video",
            message.video.file_name or "video.mp4"
        )

    if message.video_note:
        return message.video_note, "video", "video_note.mp4"

    if message.animation:
        return message.animation, "video", "animation.mp4"

    if message.document:
        media = message.document
        filename = media.file_name or "file"
        extension = Path(filename).suffix.lower()
        mime = (media.mime_type or "").lower()

        if mime.startswith("audio/") or extension in AUDIO_EXTENSIONS:
            return media, "audio", filename

        if mime.startswith("video/") or extension in VIDEO_EXTENSIONS:
            return media, "video", filename

    return None, None, None


# -------------------------
# Convert using FFmpeg
# -------------------------

async def convert_file(input_path, output_path, media_type):

    if media_type == "audio":
        command = [
            "ffmpeg",
            "-y",
            "-i", str(input_path),
            "-vn",
            "-map", "0:a:0",
            "-c:a", "libmp3lame",
            "-b:a", "192k",
            "-id3v2_version", "3",
            str(output_path),
        ]

    else:
        command = [
            "ffmpeg",
            "-y",
            "-i", str(input_path),
            "-map", "0:v:0",
            "-map", "0:a?",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "23",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            "-sn",
            str(output_path),
        ]

    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    _, stderr = await process.communicate()

    if process.returncode != 0:
        logger.error(
            "FFmpeg conversion error: %s",
            stderr.decode(errors="replace")[-4000:]
        )
        raise RuntimeError("File conversion failed")

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError("Output file was not created")


# -------------------------
# Receive and convert files
# -------------------------

async def receive_file(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    message = update.message

    if not message:
        return

    media, media_type, original_name = identify_media(message)

    if not media:
        await message.reply_text(
            "لطفاً یک فایل صوتی یا ویدیویی ارسال کن."
        )
        return

    file_id = uuid4().hex

    original_extension = Path(original_name).suffix.lower() or ".dat"

    input_path = SAVE_DIR / f"{file_id}_original{original_extension}"

    output_extension = ".mp3" if media_type == "audio" else ".mp4"
    output_path = SAVE_DIR / f"{file_id}{output_extension}"

    status = await message.reply_text(
        "فایل دریافت شد. در حال دانلود و تبدیل... ⏳"
    )

    try:
        telegram_file = await context.bot.get_file(media.file_id)

        await telegram_file.download_to_drive(
            custom_path=str(input_path)
        )

        await status.edit_text(
            "دانلود انجام شد. در حال تبدیل فایل... ⚙️"
        )

        await convert_file(
            input_path,
            output_path,
            media_type
        )

        await status.edit_text(
            "تبدیل با موفقیت انجام شد. در حال ارسال فایل... 📤"
        )

        if media_type == "audio":
            output_name = Path(original_name).stem + ".mp3"
            caption = (
                "فایل صوتی شما آماده دانلود است. 🎵\n"
                "فرمت: MP3"
            )
        else:
            output_name = Path(original_name).stem + ".mp4"
            caption = (
                "فایل ویدیویی شما آماده دانلود است. 🎬\n"
                "فرمت: MP4"
            )

        # Send as DOCUMENT, not as audio/video player
        with open(output_path, "rb") as output_file:
            await message.reply_document(
                document=output_file,
                filename=output_name,
                caption=caption
            )

        await status.edit_text(
            "فایل با موفقیت تبدیل و ارسال شد. ✅\n"
            "می‌توانی آن را دانلود و در گوشی ذخیره کنی."
        )

    except Exception:
        logger.exception("Error processing file")

        await status.edit_text(
            "متأسفانه در دانلود یا تبدیل فایل مشکلی پیش آمد. ❌\n"
            "لطفاً فایل دیگری امتحان کن."
        )


# -------------------------
# Error handler
# -------------------------

async def error_handler(update, context):
    logger.error(
        "Bot error:",
        exc_info=context.error
    )


# -------------------------
# Main
# -------------------------

def main():

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))

    media_filters = (
        filters.VOICE
        | filters.AUDIO
        | filters.VIDEO
        | filters.VIDEO_NOTE
        | filters.ANIMATION
        | filters.Document.ALL
    )

    app.add_handler(
        MessageHandler(media_filters, receive_file)
    )

    app.add_error_handler(error_handler)

    logger.info("Miran Audio Archive started successfully.")

    app.run_polling()


if __name__ == "__main__":
    main()
    
