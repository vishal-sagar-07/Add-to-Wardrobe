"""GPU worker: a small local HTTP server around the try-on engine (port 8001).

Only the backend talks to it. It answers /health from the moment it starts, so
the app can show loading progress. Generations run strictly one at a time, from a
short queue; the CPU helpers (cutout, classify, undress) never touch the GPU.
"""
import io
import json
import os
import threading
import time
import traceback
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import Response
from PIL import Image

HOST = "127.0.0.1"
PORT = int(os.environ.get("VTON_WORKER_PORT", "8001"))
MAX_JOBS_KEPT = 20
MAX_ACTIVE_JOBS = 3  # running plus waiting; more would only keep the GPU hot

app = FastAPI(title="Add to Wardrobe GPU worker")
# Rejects other Host names, so a web page cannot reach this by DNS rebinding.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

gpu = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")
state = {"status": "loading", "stage": "Starting up", "device": None, "gpu_name": None, "error": None}
helpers = None
engine = None
jobs: OrderedDict[str, dict] = OrderedDict()
lock = threading.Lock()


def load_engine():
    global engine, helpers
    try:
        import torch

        if torch.cuda.is_available():
            state.update(device="cuda", gpu_name=torch.cuda.get_device_name(0))
        else:
            state.update(device="cpu")
            print("WARNING: CUDA not detected; try-ons will be extremely slow.")

        from engine import Helpers, TryOnEngine

        def on_stage(text):
            print(text, flush=True)
            state["stage"] = text

        helpers = Helpers(on_stage)
        engine = TryOnEngine(helpers, on_stage)
        state.update(status="ready", stage="Ready")
        print("GPU worker is ready.", flush=True)
    except Exception as exc:
        traceback.print_exc()
        state.update(status="error", stage="Failed to start", error=f"{type(exc).__name__}: {exc}")


gpu.submit(load_engine)


def require_helpers():
    """Cutouts and photo checks work while CatVTON is still loading."""
    if helpers is None:
        require_engine()
    return helpers


def require_engine():
    if state["status"] == "error":
        raise HTTPException(503, f"The GPU worker failed to start. {state['error']}")
    if engine is None:
        raise HTTPException(503, "The GPU worker is still loading.")
    return engine


def open_image(data: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        return image
    except Exception:
        raise HTTPException(422, "That file is not a readable image.")


def png(image: Image.Image) -> Response:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return Response(buffer.getvalue(), media_type="image/png")


@app.get("/health")
def health():
    busy = sum(j["status"] in ("queued", "running") for j in list(jobs.values()))
    return {**state, "active_jobs": busy}


@app.post("/cutout")
def cutout(image: UploadFile = File(...)):
    return png(require_helpers().cutout(open_image(image.file.read())))


@app.post("/classify")
def classify(image: UploadFile = File(...)):
    """Is this a top, a bottom or a full outfit? Judged from the photo alone."""
    return require_helpers().classify(open_image(image.file.read()))


@app.post("/undress")
def undress(base: UploadFile = File(...), outfit: UploadFile = File(...), keep: str = Form(...)):
    """Take one piece off a finished top + bottom look, without the GPU."""
    if keep not in ("upper", "lower"):
        raise HTTPException(422, "keep must be upper or lower")
    active = require_helpers()
    return png(active.keep_one_piece(open_image(base.file.read()), open_image(outfit.file.read()), keep))


def run_job(job: dict, person: Image.Image, cloth: Image.Image, category: str, seed: int):
    from engine import ContentBlocked, Settings

    def progress(stage, fraction):
        job.update(stage=stage, progress=round(fraction, 3))

    job.update(status="running")
    try:
        result = engine.tryon(person, cloth, category, Settings(seed=seed), progress)
        buffer = io.BytesIO()
        result.image.save(buffer, "PNG")
        job.update(status="done", stage="Done", progress=1.0, png=buffer.getvalue(), report=result.report)
        print(json.dumps(result.report), flush=True)
    except (ValueError, ContentBlocked) as exc:
        job.update(status="error", error=str(exc))
    except Exception as exc:
        traceback.print_exc()
        message = f"{type(exc).__name__}: {exc}"
        if "out of memory" in str(exc).lower():
            message = "The GPU ran out of memory. Close games or other GPU-heavy apps and try again."
        job.update(status="error", error=message)


@app.post("/jobs", status_code=202)
def create_job(
    person_image: UploadFile = File(...),
    cloth_image: UploadFile = File(...),
    category: str = Form(...),
    seed: int = Form(42),
):
    require_engine()
    if category not in ("upper", "lower", "overall"):
        raise HTTPException(422, "category must be upper, lower or overall")
    person = open_image(person_image.file.read())
    cloth = open_image(cloth_image.file.read())
    job = {"id": uuid.uuid4().hex, "status": "queued", "stage": "Waiting for the GPU",
           "progress": 0.0, "error": None, "report": None, "png": None, "created": time.time()}
    with lock:
        if sum(j["status"] in ("queued", "running") for j in jobs.values()) >= MAX_ACTIVE_JOBS:
            raise HTTPException(429, "The GPU already has enough to do. Wait for the current look to finish.")
        jobs[job["id"]] = job
        for old in [k for k, j in jobs.items() if j["status"] in ("done", "error")][:-MAX_JOBS_KEPT]:
            del jobs[old]
    gpu.submit(run_job, job, person, cloth, category, seed)
    return {"id": job["id"]}


def find_job(job_id: str) -> dict:
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown job. The GPU worker may have restarted.")
    return job


@app.get("/jobs/{job_id}")
def job_status(job_id: str):
    return {k: v for k, v in find_job(job_id).items() if k != "png"}


@app.get("/jobs/{job_id}/image")
def job_image(job_id: str):
    job = find_job(job_id)
    if job["png"] is None:
        raise HTTPException(409, "This job has no image yet.")
    return Response(job["png"], media_type="image/png")


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, access_log=False)
