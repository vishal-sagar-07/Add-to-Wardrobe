"""HTTP client for the GPU worker process."""
import time
from typing import Callable

import requests

from config import WORKER_URL


class WorkerError(Exception):
    """Message is safe to show to the user."""


def _detail(reply: requests.Response) -> str:
    try:
        return str(reply.json().get("detail") or reply.text)
    except ValueError:
        return reply.text[:300]


def health() -> dict:
    try:
        reply = requests.get(f"{WORKER_URL}/health", timeout=2)
        reply.raise_for_status()
        return reply.json()
    except (requests.RequestException, ValueError):
        return {"status": "offline", "stage": "The GPU worker isn't running", "gpu_name": None, "error": None}


def cutout(image: bytes) -> bytes | None:
    """Background removal; None when the worker is unavailable."""
    try:
        reply = requests.post(f"{WORKER_URL}/cutout", files={"image": ("photo.png", image)}, timeout=60)
        return reply.content if reply.ok else None
    except requests.RequestException:
        return None


def classify(image: bytes) -> dict | None:
    """What the photo itself looks like; None when the worker is unavailable."""
    try:
        reply = requests.post(f"{WORKER_URL}/classify", files={"image": ("photo", image)}, timeout=40)
        return reply.json() if reply.ok else None
    except (requests.RequestException, ValueError):
        return None


def undress(base: bytes, outfit: bytes, keep: str) -> bytes:
    """Keep only the "upper" or "lower" piece of a finished look. CPU only."""
    try:
        reply = requests.post(f"{WORKER_URL}/undress", data={"keep": keep}, timeout=90,
                              files={"base": ("base.png", base), "outfit": ("outfit.png", outfit)})
    except requests.RequestException:
        raise WorkerError("The GPU worker isn't running. Start the app with start_studio.bat.")
    if not reply.ok:
        raise WorkerError(_detail(reply))
    return reply.content


def tryon(
    person: bytes, cloth: bytes, category: str, seed: int, progress: Callable[[str, float], None]
) -> tuple[bytes, dict]:
    """Run one garment on the GPU, reporting progress until it finishes."""
    try:
        reply = requests.post(
            f"{WORKER_URL}/jobs",
            files={"person_image": ("person.png", person), "cloth_image": ("cloth.png", cloth)},
            data={"category": category, "seed": seed},
            timeout=30,
        )
    except requests.RequestException:
        raise WorkerError("The GPU worker isn't running. Start the app with start_studio.bat.")
    if not reply.ok:
        raise WorkerError(_detail(reply))

    job_url = f"{WORKER_URL}/jobs/{reply.json()['id']}"
    failures = 0
    while True:
        time.sleep(0.5)
        try:
            reply = requests.get(job_url, timeout=10)
            failures = 0
        except requests.RequestException:
            failures += 1
            if failures >= 10:
                raise WorkerError("Lost contact with the GPU worker. Check its window for errors.")
            continue
        if not reply.ok:
            raise WorkerError(_detail(reply))
        job = reply.json()
        if job["status"] == "error":
            raise WorkerError(job["error"] or "The try-on failed.")
        if job["status"] == "done":
            break
        progress(job["stage"], job["progress"])

    try:
        image = requests.get(f"{job_url}/image", timeout=30)
        image.raise_for_status()
    except requests.RequestException:
        raise WorkerError("The result couldn't be fetched from the GPU worker.")
    return image.content, job["report"] or {}
