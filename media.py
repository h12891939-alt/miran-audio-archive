
import os
import json
import shutil
import subprocess
import tempfile
import uuid

from pathlib import Path


MAX_OUTPUT_MB = int(os.getenv("MAX_OUTPUT_MB", "1950"))
MAX_OUTPUT_BYTES = MAX_OUTPUT_MB * 1024 * 1024

FFMPEG_TIMEOUT = int(os.getenv("FFMPEG_TIMEOUT", "7200"))


class MediaError(Exception):
    """خطای پردازش فایل صوتی یا تصویری."""


def format_size(size_bytes: int) -> str:
    """تبدیل حجم فایل به نمایش خوانا."""

    size = float(size_bytes)

    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.2f} {unit}"

        size /= 1024

    return f"{size:.2f} TB"


def run_command(command: list, timeout: int = FFMPEG_TIMEOUT):
    """اجرای امن دستور خارجی."""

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
        raise MediaError("زمان پردازش فایل به پایان رسید.")

    except FileNotFoundError:
        raise MediaError("FFmpeg یا ابزارهای موردنیاز روی سرور نصب نیستند.")

    if result.returncode != 0:
        error = (result.stderr or "")[-2000:]
        raise MediaError(f"پردازش فایل ناموفق بود: {error}")

    return result


def probe_media(filepath: str) -> dict:
    """دریافت اطلاعات فایل با ffprobe."""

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
        raise MediaError("اطلاعات فایل قابل خواندن نیست.")

    streams = data.get("streams", [])
    fmt = data.get("format", {})

    duration = float(fmt.get("duration") or 0)

    video = next(
        (s for s in streams if s.get("codec_type") == "video"),
        None
    )

    audio = next(
        (s for s in streams if s.get("codec_type") == "audio"),
        None
    )

    return {
        "duration": duration,
        "format": fmt.get("format_name", ""),
        "video": video,
        "audio": audio,
        "streams": streams,
    }


def convert_audio(input_path: str, output_path: str) -> dict:
    """تبدیل فایل صوتی به MP3."""

    source = Path(input_path)
    destination = Path(output_path)

    if not source.is_file():
        raise MediaError("فایل صوتی ورودی پیدا نشد.")

    destination.parent.mkdir(parents=True, exist_ok=True)

    temp_output = destination.with_name(
        f"{destination.stem}_{uuid.uuid4().hex}.tmp.mp3"
    )

    command = [
        "ffmpeg",
        "-y",
        "-i", str(source),
        "-vn",
        "-c:a", "libmp3lame",
        "-b:a", "192k",
        "-ar", "44100",
        "-ac", "2",
        "-map_metadata", "-1",
        str(temp_output),
    ]

    try:
        run_command(command)

        if not temp_output.exists() or temp_output.stat().st_size == 0:
            raise MediaError("فایل MP3 ساخته نشد.")

        os.replace(temp_output, destination)

        return {
            "filepath": str(destination),
            "size": destination.stat().st_size,
            "format": "mp3",
        }

    except Exception:
        temp_output.unlink(missing_ok=True)
        raise


def _is_compatible_mp4(info: dict) -> bool:
    """بررسی سازگاری فایل با خروجی MP4 موردنظر."""

    video = info.get("video")
    audio = info.get("audio")

    if not video or not audio:
        return False

    fmt = info.get("format", "").split(",")

    return (
        "mp4" in fmt
        and video.get("codec_name") == "h264"
        and audio.get("codec_name") == "aac"
    )


def compress_video(
    input_path: str,
    output_path: str,
    max_bytes: int = MAX_OUTPUT_BYTES,
) -> dict:
    """
    فشرده‌سازی ویدئو با محاسبه بیت‌ریت هدف.
    فایل خروجی به صورت ناگهانی قطع نمی‌شود.
    """

    source = Path(input_path)
    destination = Path(output_path)

    if not source.is_file():
        raise MediaError("فایل ویدئویی ورودی پیدا نشد.")

    if max_bytes <= 0:
        raise MediaError("محدودیت حجم خروجی معتبر نیست.")

    destination.parent.mkdir(parents=True, exist_ok=True)

    source_size = source.stat().st_size

    # اگر فایل از قبل استاندارد و زیر سقف باشد،
    # بدون فشرده‌سازی حفظ می‌شود.
    info = probe_media(str(source))

    if (
        source_size <= max_bytes
        and _is_compatible_mp4(info)
        and source.resolve() != destination.resolve()
    ):
        shutil.copy2(source, destination)

        return {
            "filepath": str(destination),
            "size": destination.stat().st_size,
            "compressed": False,
            "quality_reduced": False,
            "format": "mp4",
        }

    duration = info["duration"]

    if duration <= 0:
        raise MediaError("مدت زمان ویدئو قابل تشخیص نیست.")

    if not info.get("video"):
        raise MediaError("فایل ورودی دارای تصویر ویدئویی نیست.")

    # فضای امن برای جلوگیری از عبور از سقف حجم
    usable_bytes = int(max_bytes * 0.94)

    total_bitrate = int((usable_bytes * 8) / duration)

    # صدای AAC با کیفیت مناسب
    audio_bitrate = 128000

    video_bitrate = total_bitrate - audio_bitrate

    # حداقل بیت‌ریت برای جلوگیری از تخریب شدید کیفیت
    if video_bitrate < 250000:
        raise MediaError(
            "برای حفظ کیفیت قابل قبول، حجم این ویدئو "
            "با محدودیت فعلی قابل کاهش نیست."
        )

    # تلاش‌های مرحله‌ای با کاهش کنترل‌شده بیت‌ریت
    attempts = [1.0, 0.88, 0.76, 0.65]

    temp_output = destination.with_name(
        f"{destination.stem}_{uuid.uuid4().hex}.tmp.mp4"
    )

    passlog = str(
        destination.parent / f"ffmpeg_pass_{uuid.uuid4().hex}"
    )

    final_error = None

    try:
        for factor in attempts:
            current_video_bitrate = int(video_bitrate * factor)

            if current_video_bitrate < 250000:
                break

            current_audio_bitrate = audio_bitrate

            # پاس اول: تحلیل ویدئو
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

            # پاس دوم: ساخت فایل نهایی
            second_pass = [
                "ffmpeg",
                "-y",
                "-i", str(source),
                "-map", "0:v:0",
                "-map", "0:a:0?",
                "-c:v", "libx264",
                "-preset", "medium",
                "-b:v", str(current_video_bitrate),
                "-maxrate", str(int(current_video_bitrate * 1.15)),
                "-bufsize", str(int(current_video_bitrate * 2)),
                "-pix_fmt", "yuv420p",
                "-pass", "2",
                "-passlogfile", passlog,
                "-c:a", "aac",
                "-b:a", str(current_audio_bitrate),
                "-movflags", "+faststart",
                "-sn",
                "-dn",
                "-map_metadata", "-1",
                "-f", "mp4",
                str(temp_output),
            ]

            temp_output.unlink(missing_ok=True)

            try:
                run_command(first_pass)
                run_command(second_pass)

                if not temp_output.exists():
                    raise MediaError("فایل خروجی ساخته نشد.")

                actual_size = temp_output.stat().st_size

                if actual_size > 0 and actual_size <= max_bytes:
                    os.replace(temp_output, destination)

                    return {
                        "filepath": str(destination),
                        "size": destination.stat().st_size,
                        "compressed": True,
                        "quality_reduced": True,
                        "format": "mp4",
                        "video_bitrate": current_video_bitrate,
                    }

            except MediaError as error:
                final_error = error

            finally:
                temp_output.unlink(missing_ok=True)

        if final_error:
            raise final_error

        raise MediaError(
            "حجم خروجی با کیفیت قابل قبول به سقف مجاز نرسید. "
            "لطفاً ویدئوی کوتاه‌تر یا نسخه کم‌حجم‌تری ارسال کنید."
        )

    finally:
        # حذف فایل‌های موقت مربوط به دو مرحله فشرده‌سازی
        for suffix in ("-0.log", "-0.log.mbtree"):
            Path(passlog + suffix).unlink(missing_ok=True)


def convert_video(
    input_path: str,
    output_path: str,
    max_bytes: int = MAX_OUTPUT_BYTES,
) -> dict:
    """تبدیل ویدئو به MP4 با کدک H.264 و AAC."""

    return compress_video(
        input_path=input_path,
        output_path=output_path,
        max_bytes=max_bytes,
            )
    
