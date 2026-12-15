"""Paths and settings. Everything is absolute, so the server can start from any folder."""
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BACKEND_DIR.parent / "frontend"

# Holds wardrobe.db and storage/. Override to run against a copy of your data.
DATA_DIR = Path(os.environ.get("VTON_DATA_DIR", BACKEND_DIR)).resolve()
DB_PATH = DATA_DIR / "wardrobe.db"
STORAGE_DIR = DATA_DIR / "storage"

HOST = "127.0.0.1"
PORT = int(os.environ.get("VTON_PORT", "8000"))
WORKER_URL = os.environ.get("VTON_WORKER_URL", "http://127.0.0.1:8001").rstrip("/")

# Bump when masking or inference settings change, so old renders are not reused.
ENGINE_VERSION = "3"

for folder in ("avatars", "garments", "tryons"):
    (STORAGE_DIR / folder).mkdir(parents=True, exist_ok=True)
