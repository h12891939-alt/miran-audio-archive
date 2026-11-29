import os, logging, tempfile, subprocess
from pathlib import Path
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = os.getenv("OWNER_ID", "").strip()
SAVE_DIR = Path(os.getenv("SAVE_DIR", "audio_files"))
SAVE_DIR.mkdir(exist_ok=True)
logging.basicConfig(level=logging.INFO)

def allowed(update):
    return not OWNER_ID or (update.effective_user and str(update.effective_user.id) == OWNER_ID)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        await update.message.reply_text("این ربات خصوصی است.")
        return
    await update.message.reply_text(
        "سلام! وویس، فایل صوتی یا فایل حاوی صدا بفرست.\n"
        "فایل دریافتی را ذخیره می‌کنم و نسخه قابل دانلود می‌فرستم.\n"
        "برای تبدیل به MP3، دستور /mp3 را قبل از ارسال فایل بفرست."
    )

async def mp3_mode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update): return
    context.user_data["mp3"] = True
    await update.message.reply_text("حالت تبدیل MP3 فعال شد. فایل صوتی را ارسال کن.")

async def receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        await update.message.reply_text("این ربات خصوصی است.")
        return
    msg=update.message
    item=msg.voice or msg.audio or msg.document or msg.video_note
    if not item:
        return
    if msg.document and msg.document.mime_type and not msg.document.mime_type.startswith("audio/"):
        await msg.reply_text("این سند ظاهراً فایل صوتی نیست. لطفاً فایل صوتی یا وویس بفرست.")
        return
    file_id=item.file_id
    tgfile=await context.bot.get_file(file_id)
    original_name=getattr(item, "file_name", None) or ("voice.ogg" if msg.voice else "audio_file")
    suffix=Path(original_name).suffix or ".bin"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp:
        tmp=temp.name
    await tgfile.download_to_drive(tmp)
    target=SAVE_DIR / f"{msg.from_user.id}_{msg.message_id}{suffix}"
    os.replace(tmp, target)
    await msg.reply_text(f"فایل ذخیره شد: {target.name}")
    if context.user_data.pop("mp3", False):
        out=target.with_suffix(".mp3")
        try:
            subprocess.run(["ffmpeg","-y","-i",str(target),"-vn","-codec:a","libmp3lame","-q:a","2",str(out)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            await msg.reply_audio(audio=out.open("rb"), filename=out.name)
            await msg.reply_document(document=out.open("rb"), filename=out.name)
        except Exception:
            await msg.reply_text("تبدیل MP3 انجام نشد. شاید فایل/کدک پشتیبانی نشود.")
    else:
        try:
            await msg.reply_document(document=target.open("rb"), filename=target.name)
        except Exception as e:
            logging.exception("Could not resend file")

async def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is missing")
    app=Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("mp3", mp3_mode))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO | filters.Document.ALL | filters.VIDEO_NOTE, receive))
    await app.run_polling()

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
