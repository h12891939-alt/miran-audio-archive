
import os
import subprocess
from pathlib import Path

MAX_OUTPUT_BYTES = 1950 * 1024 * 1024


class MediaError(Exception):
    pass


def run_ffmpeg(args):
    result = subprocess.run(
        ["ffmpeg", "-y", "-nostdin"] + args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60 * 60,
        check=False,
    )

    if result.returncode != 0:
        raise MediaError(
            result.stderr.decode("utf-8", errors="ignore")[-1500:]
        )


def convert_audio(source, destination):
    run_ffmpeg([
        "-i", str(source),
        "-vn",
        "-codec:a", "libmp3lame",
        "-q:a", "2",
        str(destination),
    ])
    return str(destination)


def convert_video(source, destination):
    run_ffmpeg([
        "-i", str(source),
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "23",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(destination),
    ])
    return str(destination)


def compress_video(source, destination):
    original_size = os.path.getsize(source)

    if original_size <= MAX_OUTPUT_BYTES:
        return {
            "path": str(source),
            "compressed": False,
            "quality_reduced": False,
            "original_size": original_size,
            "output_size": original_size,
        }

    # تلاش اول: فشرده‌سازی با کیفیت مناسب
    run_ffmpeg([
        "-i", str(source),
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "28",
        "-c:a", "aac",
        "-b:a", "96k",
        "-fs", str(MAX_OUTPUT_BYTES),
        "-movflags", "+faststart",
        str(destination),
    ])

    if not os.path.exists(destination):
        raise MediaError("ساخت فایل خروجی ناموفق بود.")

    output_size = os.path.getsize(destination)

    if output_size > MAX_OUTPUT_BYTES:
        os.remove(destination)
        raise MediaError(
            "حجم فایل با فشرده‌سازی مجاز به سقف ارسال نرسید. "
            "لطفاً فایل کوتاه‌تری ارسال کنید."
        )

    return {
        "path": str(destination),
        "compressed": True,
        "quality_reduced": True,
        "original_size": original_size,
        "output_size": output_size,
    }


def format_size(size):
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} GB"
  
