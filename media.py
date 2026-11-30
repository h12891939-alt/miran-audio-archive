
import os
import json
import shutil
import subprocess
import uuid
import logging

from pathlib import Path


# =========================================================
# تنظیمات
# =========================================================

MAX_OUTPUT_MB = int(os.getenv("MAX_OUTPUT_MB", "1950"))
MAX_OUTPUT_BYTES = MAX_OUTPUT_MB * 1024 * 1024

FFMPEG_TIMEOUT = int(os.getenv("FFMPEG_TIMEOUT", "7200"))

logger = logging.getLogger("miran.media")


class MediaError(Exception):
    """خطای پردازش فایل صوتی یا تصویری."""


# =========================================================
# نمایش حجم فایل
# =========================================================

def format_size(size_bytes: int) -> str:
    size = float(size_bytes)

    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.2f} {unit}"
        size /= 1024

    return f"{size:.2f} TB"


# =========================================================
# اجرای دستورات
# =========================================================

def run_command(command: list, timeout: int = FFMPEG_TIMEOUT):
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
        )

    except subprocess.TimeoutExpired:
        raise MediaError(
            "زمان پردازش فایل به پایان رسید."
        )

    except FileNotFoundError:
        raise MediaError(
            "FFmpeg یا ابزارهای موردنیاز روی سرور نصب نیستند."
        )

    if result.returncode != 0:
        error = (result.stderr or "")[-1500:]
        logger.error("FFmpeg error: %s", error)

        raise MediaError(
            "پردازش فایل ناموفق بود. "
            "لطفاً فایل دیگری امتحان کنید."
        )

    return result


# =========================================================
# بررسی اطلاعات رسانه
# =========================================================

def probe_media(filepath: str) -> dict:
    path = Path(filepath)

    if not path.is_file():
        raise MediaError("فایل ورودی پیدا نشد.")

    command = [
        "ffprobe",
        "-v", "error",
        "-show_format",
        "-show_streams",
        "-of", "json",
        str(path),
    ]

    result = run_command(command, timeout=120)

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise MediaError(
            "اطلاعات فایل قابل خواندن نیست."
        )

    streams = data.get("streams", [])
    fmt = data.get("format", {})

    try:
        duration = float(fmt.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0

    video = next(
        (
            stream for stream in streams
            if stream.get("codec_type") == "video"
            and not stream.get("disposition", {}).get("attached_pic", 0)
        ),
        None,
    )

    audio = next(
        (
            stream for stream in streams
            if stream.get("codec_type") == "audio"
        ),
        None,
    )

    return {
        "duration": duration,
        "format": fmt.get("format_name", ""),
        "video": video,
        "audio": audio,
        "streams": streams,
    }


# =========================================================
# تبدیل صوت به MP3
# =========================================================

def convert_audio(
    input_path: str,
    output_path: str,
    max_bytes: int = MAX_OUTPUT_BYTES,
) -> dict:

    source = Path(input_path)
    destination = Path(output_path)

    if not source.is_file():
        raise MediaError(
            "فایل صوتی ورودی پیدا نشد."
        )

    if max_bytes <= 0:
        raise MediaError(
            "محدودیت حجم خروجی معتبر نیست."
        )

    max_bytes = min(max_bytes, MAX_OUTPUT_BYTES)

    info = probe_media(str(source))

    if not info.get("audio"):
        raise MediaError(
            "در فایل ورودی صدای قابل پردازش پیدا نشد."
        )

    duration = info.get("duration", 0)

    if duration <= 0:
        raise MediaError(
            "مدت زمان فایل صوتی قابل تشخیص نیست."
        )

    destination.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temp_output = destination.with_name(
        f"{destination.stem}_{uuid.uuid4().hex}.tmp.mp3"
    )

    usable_bytes = int(max_bytes * 0.90)
    target_bitrate = int(
        (usable_bytes * 8) / duration
    )

    bitrates = [192, 160, 128, 96, 64]

    selected_bitrates = [
        bitrate
        for bitrate in bitrates
        if bitrate * 1000 <= target_bitrate
    ]

    if not selected_bitrates:
        raise MediaError(
            "مدت زمان فایل برای محدودیت حجم فعلی زیاد است. "
            "لطفاً فایل کوتاه‌تری ارسال کنید."
        )

    try:
        for bitrate in selected_bitrates:
            temp_output.unlink(missing_ok=True)

            command = [
                "ffmpeg",
                "-y",
                "-i", str(source),
                "-map", "0:a:0",
                "-vn",
                "-c:a", "libmp3lame",
                "-b:a", f"{bitrate}k",
                "-ar", "44100",
                "-ac", "2",
                "-map_metadata", "-1",
                str(temp_output),
            ]

            run_command(command)

            if not temp_output.is_file():
                raise MediaError(
                    "فایل MP3 ساخته نشد."
                )

            actual_size = temp_output.stat().st_size

            if 0 < actual_size <= max_bytes:
                os.replace(
                    temp_output,
                    destination,
                )

                return {
                    "filepath": str(destination),
                    "size": destination.stat().st_size,
                    "format": "mp3",
                    "bitrate": bitrate,
                }

        raise MediaError(
            "حجم فایل صوتی با بیت‌ریت قابل قبول "
            "به محدودیت مجاز نرسید."
        )

    finally:
        temp_output.unlink(missing_ok=True)


# =========================================================
# بررسی سازگاری MP4
# =========================================================

def _is_compatible_mp4(info: dict) -> bool:
    video = info.get("video")
    audio = info.get("audio")

    if not video or not audio:
        return False

    formats = info.get("format", "").split(",")
    streams = info.get("streams", [])

    if len(streams) != 2:
        return False

    return (
        "mp4" in formats
        and video.get("codec_name") == "h264"
        and audio.get("codec_name") == "aac"
        and all(
            stream.get("codec_type") in ("video", "audio")
            for stream in streams
        )
    )


# =========================================================
# پاکسازی فایل‌های جانبی FFmpeg
# =========================================================

def _cleanup_passlog(passlog: str):
    prefix = Path(passlog)

    for item in prefix.parent.glob(prefix.name + "*"):
        try:
            if item.is_file():
                item.unlink(missing_ok=True)
        except OSError:
            logger.warning(
                "Could not remove FFmpeg passlog: %s",
                item,
            )


# =========================================================
# فشرده‌سازی ویدئو
# =========================================================

def compress_video(
    input_path: str,
    output_path: str,
    max_bytes: int = MAX_OUTPUT_BYTES,
) -> dict:

    source = Path(input_path)
    destination = Path(output_path)

    if not source.is_file():
        raise MediaError(
            "فایل ویدئویی ورودی پیدا نشد."
        )

    if max_bytes <= 0:
        raise MediaError(
            "محدودیت حجم خروجی معتبر نیست."
        )

    max_bytes = min(max_bytes, MAX_OUTPUT_BYTES)

    destination.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    source_size = source.stat().st_size
    info = probe_media(str(source))

    if not info.get("video"):
        raise MediaError(
            "فایل ورودی دارای تصویر ویدئویی نیست."
        )

    # اگر فایل از قبل MP4 استاندارد و کم‌حجم باشد،
    # بدون افت کیفیت کپی می‌شود.
    if (
        source_size <= max_bytes
        and _is_compatible_mp4(info)
    ):

        if source.resolve() == destination.resolve():
            return {
                "filepath": str(destination),
                "size": source_size,
                "compressed": False,
                "quality_reduced": False,
                "format": "mp4",
            }

        temp_copy = destination.with_name(
            f"{destination.stem}_{uuid.uuid4().hex}.tmp.mp4"
        )

        try:
            shutil.copy2(source, temp_copy)

            if temp_copy.stat().st_size > max_bytes:
                raise MediaError(
                    "حجم فایل از سقف مجاز بیشتر است."
                )

            os.replace(
                temp_copy,
                destination,
            )

            return {
                "filepath": str(destination),
                "size": destination.stat().st_size,
                "compressed": False,
                "quality_reduced": False,
                "format": "mp4",
            }

        finally:
            temp_copy.unlink(missing_ok=True)

    duration = info["duration"]

    if duration <= 0:
        raise MediaError(
            "مدت زمان ویدئو قابل تشخیص نیست."
        )

    usable_bytes = int(max_bytes * 0.90)

    total_bitrate = int(
        (usable_bytes * 8) / duration
    )

    has_audio = bool(info.get("audio"))

    audio_bitrate = 128000 if has_audio else 0
    video_bitrate = total_bitrate - audio_bitrate

    if video_bitrate < 250000:
        raise MediaError(
            "برای حفظ کیفیت قابل قبول، حجم این ویدئو "
            "با محدودیت فعلی قابل کاهش نیست."
        )

    attempts = [1.0, 0.90, 0.80, 0.70, 0.60]

    temp_output = destination.with_name(
        f"{destination.stem}_{uuid.uuid4().hex}.tmp.mp4"
    )

    passlog = str(
        destination.parent
        / f"ffmpeg_pass_{uuid.uuid4().hex}"
    )

    try:
        for factor in attempts:
            current_video_bitrate = int(
                video_bitrate * factor
            )

            if current_video_bitrate < 250000:
                break

            first_pass = [
                "ffmpeg",
                "-y",
                "-i", str(source),
                "-map", "0:v:0",
                "-an",
                "-c:v", "libx264",
                "-preset", "medium",
                "-b:v", str(current_video_bitrate),
                "-pix_fmt", "yuv420p",
                "-pass", "1",
                "-passlogfile", passlog,
                "-f", "null",
                os.devnull,
            ]

            second_pass = [
                "ffmpeg",
                "-y",
                "-i", str(source),
                "-map", "0:v:0",
                "-c:v", "libx264",
                "-preset", "medium",
                "-b:v", str(current_video_bitrate),
                "-maxrate", str(
                    int(current_video_bitrate * 1.15)
                ),
                "-bufsize", str(
                    int(current_video_bitrate * 2)
                ),
                "-pix_fmt", "yuv420p",
                "-pass", "2",
                "-passlogfile", passlog,
            ]

            if has_audio:
                second_pass.extend([
                    "-map", "0:a:0?",
                    "-c:a", "aac",
                    "-b:a", str(audio_bitrate),
                ])
            else:
                second_pass.extend(["-an"])

            second_pass.extend([
                "-movflags", "+faststart",
                "-sn",
                "-dn",
                "-map_metadata", "-1",
                "-f", "mp4",
                str(temp_output),
            ])

            temp_output.unlink(missing_ok=True)
            _cleanup_passlog(passlog)

            try:
                run_command(first_pass)
                run_command(second_pass)

                if not temp_output.is_file():
                    raise MediaError(
                        "فایل خروجی ساخته نشد."
                    )

                actual_size = temp_output.stat().st_size

                if 0 < actual_size <= max_bytes:
                    output_info = probe_media(
                        str(temp_output)
                    )

                    if not output_info.get("video"):
                        raise MediaError(
                            "ویدئوی خروجی معتبر نیست."
                        )

                    if (
                        has_audio
                        and not output_info.get("audio")
                    ):
                        raise MediaError(
                            "صدای فایل خروجی حفظ نشده است."
                        )

                    os.replace(
                        temp_output,
                        destination,
                    )

                    return {
                        "filepath": str(destination),
                        "size": destination.stat().st_size,
                        "compressed": True,
                        "quality_reduced": True,
                        "format": "mp4",
                        "video_bitrate": current_video_bitrate,
                    }

            finally:
                temp_output.unlink(missing_ok=True)
                _cleanup_passlog(passlog)

        raise MediaError(
            "حجم خروجی با کیفیت قابل قبول به سقف مجاز نرسید. "
            "لطفاً ویدئوی کوتاه‌تر یا نسخه کم‌حجم‌تری ارسال کنید."
        )

    finally:
        temp_output.unlink(missing_ok=True)
        _cleanup_passlog(passlog)


# =========================================================
# تابع اصلی مورد استفاده bot.py
# =========================================================

def convert_video(
    input_path: str,
    output_path: str,
    max_bytes: int = MAX_OUTPUT_BYTES,
) -> dict:

    return compress_video(
        input_path=input_path,
        output_path=output_path,
        max_bytes=max_bytes,
    )
