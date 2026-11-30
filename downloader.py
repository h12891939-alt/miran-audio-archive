
import os
import re
import socket
import yt_dlp
from urllib.parse import urlparse


class DownloadError(Exception):
    pass


def validate_url(url):
    parsed = urlparse(url.strip())

    if parsed.scheme not in ("http", "https"):
        raise DownloadError("لینک واردشده معتبر نیست.")

    if not parsed.hostname:
        raise DownloadError("نشانی سایت معتبر نیست.")

    host = parsed.hostname.lower()

    blocked = (
        host == "localhost"
        or host.endswith(".localhost")
        or host.endswith(".local")
    )

    if blocked:
        raise DownloadError("این نشانی قابل دریافت نیست.")

    try:
        addresses = socket.getaddrinfo(host, None)
        for item in addresses:
            ip = item[4][0]
            if (
                ip.startswith("127.")
                or ip.startswith("10.")
                or ip.startswith("192.168.")
                or ip.startswith("169.254.")
                or ip == "::1"
            ):
                raise DownloadError("این نشانی قابل دریافت نیست.")
    except DownloadError:
        raise
    except Exception:
        raise DownloadError("امکان بررسی نشانی سایت وجود ندارد.")

    return url.strip()


def safe_filename(name):
    name = re.sub(r'[\\/:*?"<>|]+', "_", name)
    name = name.strip(" .")
    return name[:120] or "download"


def download_media(url, output_dir, max_bytes):
    url = validate_url(url)
    os.makedirs(output_dir, exist_ok=True)

    output_template = os.path.join(
        output_dir, "%(title).100s-%(id)s.%(ext)s"
    )

    common = {
        "outtmpl": output_template,
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 2,
        "fragment_retries": 2,
        "max_filesize": max_bytes,
        "quiet": True,
        "no_warnings": True,
    }

    attempts = [
        {"format": "bestvideo*+bestaudio/best"},
        {"format": "best"},
    ]

    last_error = None

    for options in attempts:
        try:
            with yt_dlp.YoutubeDL({**common, **options}) as ydl:
                info = ydl.extract_info(url, download=True)
                path = ydl.prepare_filename(info)

            if not os.path.isfile(path):
                candidates = [
                    os.path.join(output_dir, name)
                    for name in os.listdir(output_dir)
                ]
                candidates = [
                    p for p in candidates if os.path.isfile(p)
                ]
                if not candidates:
                    raise DownloadError("فایل دریافت‌شده پیدا نشد.")
                path = max(candidates, key=os.path.getmtime)

            if os.path.getsize(path) > max_bytes:
                os.remove(path)
                raise DownloadError("حجم فایل بیشتر از حد مجاز است.")

            return {
                "path": path,
                "title": safe_filename(info.get("title", "download")),
                "webpage_url": info.get("webpage_url", url),
            }

        except Exception as exc:
            last_error = exc

    raise DownloadError(
        "دریافت این لینک با روش‌های مجاز ممکن نشد. "
        "ممکن است سایت دسترسی را محدود کرده باشد."
    ) from last_error
  
