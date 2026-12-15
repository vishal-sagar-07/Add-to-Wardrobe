"""Try-on queue: turns the worn slots (top, bottom or full outfit) into one image.

The rules that keep looks crisp and the GPU cool:

* Each garment is painted once, onto the avatar wearing at most the one piece
  being kept. A new piece never goes on top of the piece it replaces.
* The kept piece comes from its own cached render, or is lifted out of the look
  on screen on the CPU (`_alone`). So a click costs at most one GPU run.
* Taking a piece off never uses the GPU.
* Finished images are cached by exactly what went into them.
"""
import json
import threading
import traceback
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import storage
import worker_client
from config import ENGINE_VERSION
from database import SessionLocal, TryOnRender

BASE_SEED = 42
JOBS_KEPT = 50
MAX_ACTIVE = 2  # one running, one waiting


@dataclass(frozen=True)
class Layer:
    title: str
    category: str
    image_path: str

    @property
    def key(self) -> str:
        # Image paths are unique; garment ids can be reused by SQLite after a delete.
        return f"{self.category}:{self.image_path}"


@dataclass(frozen=True)
class Render:
    """A row of tryon_renders, detached from the database."""
    id: int
    key: str
    image_path: str
    report: dict

    @property
    def person(self) -> str:
        return self.key.split("|")[1]

    @property
    def layers(self) -> list[str]:
        """Layer keys in the order they were painted."""
        return [p for p in self.key.split("|")[2:] if not p.startswith(("#", "~"))]


_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tryon")
_jobs: OrderedDict[str, dict] = OrderedDict()
_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
def _key(person: str, *layers: str, variation: int = 0, source: int | None = None) -> str:
    parts = [f"v{ENGINE_VERSION}", person, *layers]
    if variation:
        parts.append(f"#{variation}")
    if source is not None:
        parts.append(f"~{source}")  # lifted out of that render, on the CPU
    return "|".join(parts)


def _find(**where) -> Render | None:
    with SessionLocal() as db:
        row = db.query(TryOnRender).filter_by(**where).first()
        if row and storage.resolve(row.image_path):
            return Render(row.id, row.key, row.image_path, json.loads(row.report or "{}"))
    return None


def _remember(key: str, image: bytes, report: dict) -> Render:
    path = storage.save("tryons", "look", image)
    with SessionLocal() as db:
        row = db.query(TryOnRender).filter_by(key=key).first()
        if row:  # its image file had gone missing
            row.image_path, row.report = path, json.dumps(report)
        else:
            row = TryOnRender(key=key, image_path=path, report=json.dumps(report))
            db.add(row)
        db.commit()
        return Render(row.id, key, path, report)


# ---------------------------------------------------------------------------
# Building a look
# ---------------------------------------------------------------------------
def _alone(person: str, piece: Layer, current: Render | None) -> Render | None:
    """The avatar wearing only `piece`, exactly as it looks on screen. Never uses the GPU."""
    own = _find(key=_key(person, piece.key))
    if not current or current.person != person or piece.key not in current.layers:
        return own
    if len(current.layers) == 1:
        return current
    if own and current.layers[0] == piece.key:
        return own  # the look on screen was painted over this very image
    lifted = _key(person, piece.key, source=current.id)
    hit = _find(key=lifted)
    if hit:
        return hit
    base, look = storage.resolve(person), storage.resolve(current.image_path)
    if not base or not look:
        return own
    image = worker_client.undress(base.read_bytes(), look.read_bytes(), piece.category)
    fit = current.report.get("fits", {}).get(piece.key)
    return _remember(lifted, image, {"fits": {piece.key: fit}})


def _paint(job: dict, person: str, base: Render | None, piece: Layer, variation: int, step: int, steps: int) -> Render:
    """Put one garment on with the GPU, over the avatar or over one kept piece."""
    def progress(stage, fraction):
        job.update(stage=stage, garment=piece.title, layer=step, layers=steps, uses_gpu=True,
                   progress=round((step - 1 + fraction) / steps, 3))

    progress("Waiting for the GPU", 0.0)
    under, cloth = storage.resolve(base.image_path if base else person), storage.resolve(piece.image_path)
    if not under or not cloth:
        raise worker_client.WorkerError("An image file for this outfit is missing.")
    image, report = worker_client.tryon(
        under.read_bytes(), cloth.read_bytes(), piece.category, BASE_SEED + variation, progress)
    job["seconds"] = round((job["seconds"] or 0) + report.get("seconds", 0), 1)
    report["fits"] = {**(base.report.get("fits", {}) if base else {}), piece.key: report.pop("fit", None)}
    return _remember(_key(person, *(base.layers if base else []), piece.key, variation=variation), image, report)


def _build(job: dict, person: str, layers: list[Layer], variation: int, current: Render | None) -> Render:
    *kept, newest = layers
    if not kept:
        # One piece: either it was just picked, or it is what's left after taking one off.
        if not variation:
            hit = _alone(person, newest, current)
            if hit:
                return hit
        return _find(key=_key(person, newest.key, variation=variation)) or \
            _paint(job, person, None, newest, variation, 1, 1)

    keep = kept[0]
    hit = _find(key=_key(person, keep.key, newest.key, variation=variation))
    if not hit and not variation:
        hit = _find(key=_key(person, newest.key, keep.key))  # the same pair, dressed in the other order
    if hit:
        return hit
    base = _alone(person, keep, current)
    steps = 1 if base else 2
    base = base or _paint(job, person, None, keep, 0, 1, steps)
    return _paint(job, person, base, newest, variation, steps, steps)


def _run(job: dict, person: str, layers: list[Layer], variation: int, current_path: str | None):
    try:
        job["status"] = "running"
        current = _find(image_path=current_path) if current_path else None
        look = _build(job, person, layers, variation, current)
        fits = look.report.get("fits", {})
        job.update(
            status="done", stage="Done", progress=1.0, image_url=storage.public_url(look.image_path),
            fit=[{"title": x.title, "category": x.category, **(fits.get(x.key) or {})} for x in layers],
        )
    except worker_client.WorkerError as exc:
        job.update(status="error", error=str(exc))
    except Exception:
        traceback.print_exc()
        job.update(status="error",
                   error="Something went wrong while making this look. See the backend window for details.")


def submit(person: str, layers: list[Layer], variation: int = 0, current_path: str | None = None) -> dict | None:
    """Queue a look; `layers` holds the newest piece last. None when the queue is full."""
    job = {"id": uuid.uuid4().hex, "status": "queued", "stage": "Getting ready", "progress": 0.0,
           "garment": layers[-1].title, "layer": 1, "layers": 1, "uses_gpu": False, "image_url": None,
           "fit": [], "seconds": None, "error": None}
    with _lock:
        if sum(j["status"] in ("queued", "running") for j in _jobs.values()) >= MAX_ACTIVE:
            return None
        _jobs[job["id"]] = job
        for old in [k for k, j in _jobs.items() if j["status"] in ("done", "error")][:-JOBS_KEPT]:
            del _jobs[old]
    _pool.submit(_run, job, person, layers, variation, current_path)
    return job


def get(job_id: str) -> dict | None:
    return _jobs.get(job_id)
