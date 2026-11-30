
import os
import re
import uuid
import socket
import ipaddress
import shutil
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.utils import DownloadError


MAX_SOURCE_GB = float(os.getenv("MAX_SOURCE_GB", "4"))
MAX_SOURCE_BYTES = int(MAX_SOURCE_GB * 1024 ** 3)

DOWNLOAD_TIMEOUT = int(os.getenv("DOWNLOAD_TIMEOUT", "1800"))


class DownloaderError(Exception):
    """خطای قابل نمایش در بخش دریافت فایل."""


def safe_filename(name: str, max_length: int = 100) -> str:
    """پاک‌سازی نام فایل برای جلوگیری از نام‌های خطرناک."""

    name = str(name or "miran_audio")

    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    name = re.sub(r"[\x00-\x1f]", "", name)
    name = re.sub(r"\s+", " ", name).strip()

    if not name:
        name = "miran_audio"

    return name[:max_length]


def validate_url(url: str) -> str:
    """
    اعتبارسنجی اولیه لینک.
    فقط HTTP و HTTPS و پورت‌های استاندارد مجاز هستند.
    """

    if not isinstance(url, str):
        raise DownloaderError("لینک واردشده معتبر نیست.")

    url = url.strip()

    if len(url) > 4096:
        raise DownloaderError("طول لینک بیش از حد مجاز است.")

    parsed = urlparse(url)

    if parsed.scheme.lower() not in ("http", "https"):
        raise DownloaderError("فقط لینک‌های HTTP و HTTPS پذیرفته می‌شوند.")

    if not parsed.hostname:
        raise DownloaderError("آدرس سایت معتبر نیست.")

    if parsed.username or parsed.password:
        raise DownloaderError("لینک‌های دارای نام کاربری یا رمز عبور پذیرفته نمی‌شوند.")

    try:
        port = parsed.port
    except ValueError:
        raise DownloaderError("شماره پورت لینک معتبر نیست.")

    if port not in (None, 80, 443):
        raise DownloaderError("پورت این لینک مجاز نیست.")

    hostname = parsed.hostname.rstrip(".").lower()

    if hostname in ("localhost",):
        raise DownloaderError("دسترسی به آدرس‌های محلی مجاز نیست.")

    try:
        hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        raise DownloaderError("نام دامنه معتبر نیست.")

    # بررسی آدرس IP مستقیم
    try:
        ip = ipaddress.ip_address(hostname)

        if not ip.is_global:
            raise DownloaderError("دسترسی به آدرس‌های خصوصی یا داخلی مجاز نیست.")

    except ValueError:
        # اگر نام دامنه است، IPهای حاصل از DNS بررسی می‌شوند.
        try:
            addresses = socket.getaddrinfo(
                hostname,
                port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM
            )
        except socket.gaierror:
            raise DownloaderError("دامنه موردنظر قابل شناسایی نیست.")

        if not addresses:
            raise DownloaderError("آدرس سایت قابل شناسایی نیست.")

        for address in addresses:
            ip_text = address[4][0]

            try:
                ip = ipaddress.ip_address(ip_text)
            except ValueError:
                raise DownloaderError("آدرس شبکه معتبر نیست.")

            if not ip.is_global:
                raise DownloaderError(
                    "این لینک به یک آدرس خصوصی یا غیرعمومی اشاره می‌کند."
                )

    return url


def download_media(
    url: str,
    output_dir: str,
    max_bytes: int = MAX_SOURCE_BYTES
) -> dict:
    """
    دریافت محتوای عمومی از سایت‌های پشتیبانی‌شده توسط yt-dlp.

    خروجی:
    {
        "filepath": مسیر فایل,
        "title": عنوان محتوا,
        "filename": نام فایل,
        "size": حجم فایل به بایت,
        "duration": مدت محتوا,
        "extractor": نام سایت
    }
    """

    url = validate_url(url)

    if max_bytes <= 0:
        raise DownloaderError("محدودیت حجم فایل معتبر نیست.")

    output_path = Path(output_dir).resolve()
    output_path.mkdir(parents=True, exist_ok=True)

    # پوشه اختصاصی برای هر دانلود
    job_id = uuid.uuid4().hex
    job_dir = output_path / job_id
    job_dir.mkdir(parents=True, exist_ok=False)

    output_template = str(job_dir / "%(id)s.%(ext)s")

    downloaded_bytes = 0

    def progress_hook(data):
        nonlocal downloaded_bytes

        if data.get("status") == "downloading":
            current = data.get("downloaded_bytes", 0)

            if current > max_bytes:
                raise DownloadError("حجم فایل از حد مجاز بیشتر است.")

            downloaded_bytes = current

        if data.get("status") == "finished":
            downloaded_bytes = data.get("total_bytes", downloaded_bytes)

            if downloaded_bytes and downloaded_bytes > max_bytes:
                raise DownloadError("حجم فایل از حد مجاز بیشتر است.")

    options = {
        "format": "bestvideo*+bestaudio/best",
        "outtmpl": output_template,

        "noplaylist": True,
        "overwrites": False,
        "continuedl": True,

        "max_filesize": max_bytes,
        "socket_timeout": 30,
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

        # از استفاده از فایل‌های کوکی محلی جلوگیری می‌شود.
        "cookiefile": None,
        "cookiesfrombrowser": None,

        # پروتکل‌های شبکه مجاز
        "protocols": ["http", "https", "http_dash_segments", "http_fragments"],
    }

    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=True)

        if not info:
            raise DownloaderError("اطلاعات فایل از سایت دریافت نشد.")

        # انتخاب فایل خروجی واقعی
        candidates = [
            p for p in job_dir.iterdir()
            if p.is_file() and not p.is_symlink()
        ]

        if not candidates:
            raise DownloaderError("فایل خروجی ساخته نشد.")

        # فایل نهایی معمولاً بزرگ‌ترین فایل موجود است.
        candidates.sort(
            key=lambda p: p.stat().st_size,
            reverse=True
        )

        final_file = candidates[0]
        actual_size = final_file.stat().st_size

        if actual_size <= 0:
            raise DownloaderError("فایل دریافت‌شده خالی است.")

        if actual_size > max_bytes:
            raise DownloaderError("حجم فایل از حد مجاز بیشتر است.")

        title = safe_filename(info.get("title", "miran_audio"))

        return {
            "filepath": str(final_file),
            "title": title,
            "filename": final_file.name,
            "size": actual_size,
            "duration": info.get("duration"),
            "extractor": info.get("extractor_key", "unknown"),
            "job_dir": str(job_dir),
        }

    except DownloaderError:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise

    except Exception as error:
        shutil.rmtree(job_dir, ignore_errors=True)

        message = str(error).lower()

        if "unsupported url" in message:
            raise DownloaderError(
                "این سایت یا لینک توسط سامانه پشتیبانی نمی‌شود."
            )

        if "private" in message or "not available" in message:
            raise DownloaderError(
                "محتوا عمومی نیست یا در دسترس قرار ندارد."
            )

        if "max-filesize" in message or "file is larger" in message:
            raise DownloaderError(
                "حجم فایل از سقف مجاز دریافت بیشتر است."
            )

        raise DownloaderError(
            "دریافت فایل ناموفق بود. لطفاً بعداً دوباره تلاش کنید."
        )


def cleanup_download(result: dict) -> None:
    """حذف پوشه موقت دانلود پس از پایان پردازش و تحویل."""

    if not isinstance(result, dict):
        return

    job_dir = result.get("job_dir")

    if not job_dir:
        return

    try:
        path = Path(job_dir).resolve()
        base = Path(os.getenv("TEMP_DIR", "/app/temp")).resolve()

        # فقط پوشه‌های داخل مسیر موقت مجاز به حذف هستند.
        if path != base and base in path.parents:
            shutil.rmtree(path, ignore_errors=True)

    except Exception:
        pass
    
