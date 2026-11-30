
import os
import re
import uuid
import socket
import ipaddress
import shutil
import logging

from pathlib import Path
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.utils import DownloadError


# =========================================================
# تنظیمات
# =========================================================

MAX_SOURCE_GB = float(os.getenv("MAX_SOURCE_GB", "4"))
MAX_SOURCE_BYTES = int(MAX_SOURCE_GB * 1024**3)

DOWNLOAD_TIMEOUT = int(
    os.getenv("DOWNLOAD_TIMEOUT", "1800")
)

SOCKET_TIMEOUT = int(
    os.getenv("DOWNLOAD_SOCKET_TIMEOUT", "30")
)

ALLOWED_EXTENSIONS = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi",
    ".mp3", ".m4a", ".aac", ".wav", ".ogg",
    ".opus", ".flac", ".m4v", ".ts",
}

logger = logging.getLogger("miran.downloader")


class DownloaderError(Exception):
    """خطای قابل نمایش در بخش دریافت فایل."""


# =========================================================
# نام امن فایل
# =========================================================

def safe_filename(name: str, max_length: int = 100) -> str:
    name = str(name or "miran_audio")

    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    name = re.sub(r"[\x00-\x1f]", "", name)
    name = re.sub(r"\s+", " ", name).strip()

    if not name:
        name = "miran_audio"

    return name[:max_length]


# =========================================================
# بررسی آدرس شبکه
# =========================================================

def _check_public_ip(ip_text: str):
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        raise DownloaderError("آدرس شبکه معتبر نیست.")

    if not ip.is_global:
        raise DownloaderError(
            "دسترسی به آدرس‌های خصوصی یا داخلی مجاز نیست."
        )


def validate_url(url: str) -> str:
    if not isinstance(url, str):
        raise DownloaderError("لینک واردشده معتبر نیست.")

    url = url.strip()

    if not url or len(url) > 4096:
        raise DownloaderError("طول لینک معتبر نیست.")

    try:
        parsed = urlparse(url)

        if parsed.scheme.lower() not in ("http", "https"):
            raise DownloaderError(
                "فقط لینک‌های HTTP و HTTPS پذیرفته می‌شوند."
            )

        if not parsed.hostname:
            raise DownloaderError("آدرس سایت معتبر نیست.")

        if parsed.username or parsed.password:
            raise DownloaderError(
                "لینک دارای نام کاربری یا رمز عبور پذیرفته نمی‌شود."
            )

        port = parsed.port

    except ValueError:
        raise DownloaderError("ساختار لینک معتبر نیست.")

    if port not in (None, 80, 443):
        raise DownloaderError("پورت این لینک مجاز نیست.")

    hostname = parsed.hostname.rstrip(".").lower()

    if hostname == "localhost":
        raise DownloaderError(
            "دسترسی به آدرس‌های محلی مجاز نیست."
        )

    try:
        hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        raise DownloaderError("نام دامنه معتبر نیست.")

    # بررسی IP مستقیم
    try:
        ipaddress.ip_address(hostname)
        _check_public_ip(hostname)

    except ValueError:
        # بررسی تمام آدرس‌های DNS دامنه
        try:
            addresses = socket.getaddrinfo(
                hostname,
                port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )

        except socket.gaierror:
            raise DownloaderError(
                "دامنه موردنظر قابل شناسایی نیست."
            )

        if not addresses:
            raise DownloaderError(
                "آدرس سایت قابل شناسایی نیست."
            )

        checked = set()

        for address in addresses:
            ip_text = address[4][0]

            if ip_text in checked:
                continue

            checked.add(ip_text)
            _check_public_ip(ip_text)

    return url


# =========================================================
# انتخاب فایل نهایی
# =========================================================

def _find_final_file(job_dir: Path) -> Path:
    candidates = []

    for path in job_dir.iterdir():

        if not path.is_file() or path.is_symlink():
            continue

        if path.name.startswith("."):
            continue

        if path.suffix.lower() not in ALLOWED_EXTENSIONS:
            continue

        try:
            size = path.stat().st_size
        except OSError:
            continue

        if size > 0:
            candidates.append((size, path))

    if not candidates:
        raise DownloaderError(
            "فایل رسانه‌ای نهایی پیدا نشد."
        )

    candidates.sort(
        key=lambda item: item[0],
        reverse=True,
    )

    return candidates[0][1]


# =========================================================
# دانلود رسانه
# =========================================================

def download_media(
    url: str,
    output_dir: str,
    max_bytes: int = MAX_SOURCE_BYTES,
) -> dict:

    url = validate_url(url)

    if not isinstance(max_bytes, int) or max_bytes <= 0:
        raise DownloaderError(
            "محدودیت حجم فایل معتبر نیست."
        )

    max_bytes = min(max_bytes, MAX_SOURCE_BYTES)

    output_path = Path(output_dir).resolve()
    output_path.mkdir(parents=True, exist_ok=True)

    job_id = uuid.uuid4().hex
    job_dir = output_path / job_id
    job_dir.mkdir(parents=True, exist_ok=False)

    output_template = str(
        job_dir / "%(id)s.%(ext)s"
    )

    def progress_hook(data):
        if data.get("status") != "downloading":
            return

        downloaded = data.get("downloaded_bytes") or 0

        if downloaded > max_bytes:
            raise DownloadError(
                "حجم فایل از حد مجاز بیشتر است."
            )

        total = (
            data.get("total_bytes")
            or data.get("total_bytes_estimate")
        )

        if total and total > max_bytes:
            raise DownloadError(
                "حجم فایل از حد مجاز بیشتر است."
            )

    options = {
        "format": "bestvideo*+bestaudio/best",
        "outtmpl": output_template,

        "noplaylist": True,
        "overwrites": False,
        "continuedl": False,

        "max_filesize": max_bytes,

        "socket_timeout": SOCKET_TIMEOUT,
        "retries": 2,
        "fragment_retries": 2,
        "file_access_retries": 1,

        "restrictfilenames": True,
        "windowsfilenames": True,

        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": False,

        "merge_output_format": "mp4",

        "progress_hooks": [progress_hook],

        "cookiefile": None,
        "cookiesfrombrowser": None,

        "allowed_protocols": [
            "http",
            "https",
            "http_dash_segments",
            "http_fragments",
        ],
    }

    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(
                url,
                download=True,
            )

        if not info:
            raise DownloaderError(
                "اطلاعات فایل از سایت دریافت نشد."
            )

        final_file = _find_final_file(job_dir)

        actual_size = final_file.stat().st_size

        if actual_size > max_bytes:
            raise DownloaderError(
                "حجم فایل از سقف مجاز دریافت بیشتر است."
            )

        title = safe_filename(
            info.get("title", "miran_audio")
        )

        return {
            "filepath": str(final_file),
            "title": title,
            "filename": final_file.name,
            "size": actual_size,
            "duration": info.get("duration"),
            "extractor": info.get(
                "extractor_key",
                "unknown",
            ),
            "job_dir": str(job_dir),
        }

    except DownloaderError:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise

    except Exception as error:
        shutil.rmtree(job_dir, ignore_errors=True)

        message = str(error).lower()

        logger.exception(
            "yt-dlp download failed: %s",
            type(error).__name__,
        )

        if "unsupported url" in message:
            raise DownloaderError(
                "این سایت یا لینک توسط سامانه پشتیبانی نمی‌شود."
            )

        if (
            "private" in message
            or "not available" in message
            or "login" in message
        ):
            raise DownloaderError(
                "محتوا عمومی نیست یا در دسترس قرار ندارد."
            )

        if (
            "max-filesize" in message
            or "file is larger" in message
            or "maximum filesize" in message
            or "حجم فایل" in message
        ):
            raise DownloaderError(
                "حجم فایل از سقف مجاز دریافت بیشتر است."
            )

        if "timed out" in message or "timeout" in message:
            raise DownloaderError(
                "زمان دریافت فایل به پایان رسید. "
                "لطفاً دوباره تلاش کنید."
            )

        raise DownloaderError(
            "دریافت فایل ناموفق بود. "
            "لطفاً بعداً دوباره تلاش کنید."
        )


# =========================================================
# پاکسازی فایل موقت
# =========================================================

def cleanup_download(result: dict) -> None:
    if not isinstance(result, dict):
        return

    job_dir = result.get("job_dir")

    if not job_dir:
        return

    try:
        path = Path(job_dir).resolve()

        base = Path(
            os.getenv("TEMP_DIR", "/app/temp")
        ).resolve()

        if path != base and base in path.parents:
            shutil.rmtree(path, ignore_errors=True)

    except Exception:
        logger.exception(
            "پاکسازی پوشه دانلود ناموفق بود."
        )
