"""Reading and writing images. Database paths look like "storage/garments/x.png"."""
import io
import ipaddress
import socket
import uuid
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps

from config import DATA_DIR, STORAGE_DIR

MAX_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 60_000_000
MIN_GARMENT_SIDE = 240   # below this a garment can't be tried on
SHARP_GARMENT_SIDE = 480  # below this the result will look soft
EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "AVIF": "avif", "GIF": "gif", "BMP": "bmp", "MPO": "jpg"}
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0 Safari/537.36"
)


def resolve(relative: str | None) -> Path | None:
    """Turn a stored path into a real file, refusing anything outside storage/."""
    if not relative:
        return None
    path = (DATA_DIR / relative).resolve()
    return path if path.is_relative_to(STORAGE_DIR) and path.is_file() else None


def public_url(relative: str | None) -> str | None:
    return f"/{relative}" if relative else None


def from_public_url(url: str) -> str:
    """Inverse of public_url; also accepts the absolute URLs older pages sent."""
    return urlsplit(url).path.lstrip("/")


def check_image(data: bytes) -> str:
    """Validate image bytes and return the format name."""
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "That image is over 25 MB. Please use a smaller one.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > MAX_PIXELS:
                raise HTTPException(413, "That image has too many pixels. Please use a smaller one.")
            if min(image.size) < 64:
                raise HTTPException(422, "That image is too small to use.")
            kind = image.format
            image.load()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "That file isn't an image this app can read. Try a JPG or PNG.")
    if kind not in EXTENSIONS:
        raise HTTPException(422, f"{kind} images aren't supported. Try a JPG or PNG.")
    return kind


def read_upload(file: UploadFile) -> bytes:
    data = file.file.read(MAX_BYTES + 1)
    check_image(data)
    return data


def save(folder: str, prefix: str, data: bytes) -> str:
    kind = check_image(data)
    relative = f"storage/{folder}/{prefix}_{uuid.uuid4().hex[:12]}.{EXTENSIONS[kind]}"
    (DATA_DIR / relative).write_bytes(data)
    return relative


@lru_cache(maxsize=2048)
def _size(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


def short_side(relative: str | None) -> int:
    """Shorter side of a stored image in pixels, 0 if it is missing or unreadable."""
    path = resolve(relative)
    try:
        return min(_size(path)) if path else 0
    except Exception:
        return 0


def require_garment_detail(data: bytes):
    """Thumbnails can't be tried on: there is no fabric detail to copy."""
    with Image.open(io.BytesIO(data)) as image:
        width, height = image.size
    if min(width, height) < MIN_GARMENT_SIDE:
        raise HTTPException(422, f"That photo is only a {width}×{height} thumbnail. "
                                 "Open the product's large photo and pick that one.")


def normalise_photo(data: bytes, max_side: int = 2048) -> bytes:
    """Apply phone rotation and a sane size limit; returns PNG bytes."""
    with Image.open(io.BytesIO(data)) as image:
        image = ImageOps.exif_transpose(image)
        image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
        image.thumbnail((max_side, max_side), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
    return buffer.getvalue()


def _require_public_host(url: str):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise HTTPException(422, "The garment image link isn't a web address.")
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(parts.hostname, None)}
    except OSError:
        raise HTTPException(502, "Couldn't reach the store's image server.")
    if not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise HTTPException(422, "The garment image link points to a private address.")


def download_image(url: str, referer: str = "") -> bytes:
    """Fetch a product photo from a public web server."""
    headers = {"User-Agent": BROWSER_UA, "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"}
    if urlsplit(referer).scheme in ("http", "https"):
        parts = urlsplit(referer)
        headers["Referer"] = f"{parts.scheme}://{parts.netloc}/"
    try:
        for _ in range(5):
            _require_public_host(url)
            with requests.get(url, headers=headers, timeout=15, stream=True, allow_redirects=False) as reply:
                if reply.is_redirect:
                    url = urljoin(url, reply.headers["location"])
                    continue
                if reply.status_code != 200:
                    raise HTTPException(502, f"The store refused to share the image (error {reply.status_code}).")
                data = b""
                for chunk in reply.iter_content(65536):
                    data += chunk
                    if len(data) > MAX_BYTES:
                        break
                check_image(data)
                return data
    except requests.RequestException:
        raise HTTPException(502, "Couldn't download the garment image from the store.")
    raise HTTPException(502, "The store's image link redirects too many times.")
