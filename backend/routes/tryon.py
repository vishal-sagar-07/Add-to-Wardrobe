from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import storage
import tryon_jobs
import worker_client
from database import get_db
from routes.avatar import active_avatar
from routes.wardrobe import find

router = APIRouter(tags=["try-on"])


@router.get("/status")
def status():
    return {"worker": worker_client.health()}


class TryOnRequest(BaseModel):
    """Everything to wear, in dressing order: the piece just picked goes last."""

    garment_ids: list[int] = Field(min_length=1, max_length=2)
    variation: int = Field(0, ge=0, le=1000)
    current_image_url: str = Field("", max_length=500)  # the look on screen, so its pieces can be reused


@router.post("/tryon", status_code=202)
def start_tryon(req: TryOnRequest, db: Session = Depends(get_db)):
    avatar = active_avatar(db)
    if not avatar:
        raise HTTPException(400, "Upload your photo first.")
    garments = [find(i, db) for i in req.garment_ids]
    if len(garments) == 2 and {g.category for g in garments} != {"upper", "lower"}:
        raise HTTPException(422, "Only a top and a bottom can be worn together.")
    for garment in garments:
        if not storage.resolve(garment.local_image_path):
            raise HTTPException(400, f"The image for “{garment.title}” is missing. Add it again.")
        if storage.short_side(garment.local_image_path) < storage.MIN_GARMENT_SIDE:
            raise HTTPException(422, f"“{garment.title}” was saved as a tiny thumbnail, so there's no fabric "
                                     "detail to work with. Add it again with a large photo.")
    layers = [tryon_jobs.Layer(g.title, g.category, g.local_image_path) for g in garments]
    current = storage.from_public_url(req.current_image_url) if req.current_image_url else None
    job = tryon_jobs.submit(avatar.front_image_path, layers, req.variation, current)
    if not job:
        raise HTTPException(429, "A look is already being made. Wait for it to finish.")
    return job


@router.get("/tryon/{job_id}")
def tryon_status(job_id: str):
    job = tryon_jobs.get(job_id)
    if not job:
        raise HTTPException(404, "This try-on was interrupted because the app restarted. Please try again.")
    return job
