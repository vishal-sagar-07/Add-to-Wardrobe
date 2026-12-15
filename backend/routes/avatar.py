from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy.orm import Session

import storage
import worker_client
from database import UserAvatar, get_db

router = APIRouter(prefix="/avatar", tags=["avatar"])


def active_avatar(db: Session) -> UserAvatar | None:
    """The newest avatar whose photo still exists."""
    for avatar in db.query(UserAvatar).order_by(UserAvatar.id.desc()):
        if storage.resolve(avatar.front_image_path):
            return avatar
    return None


@router.get("")
def get_avatar(db: Session = Depends(get_db)):
    avatar = active_avatar(db)
    if not avatar:
        return {"exists": False}
    return {
        "exists": True,
        "id": avatar.id,
        "name": avatar.name,
        "height_cm": avatar.height_cm,
        "fit_preference": avatar.fit_preference,
        "front_image_url": storage.public_url(avatar.front_image_path),
    }


@router.post("/create", status_code=201)
def create_avatar(
    name: str = Form("My Avatar", max_length=80),
    height_cm: int = Form(170, ge=50, le=260),
    fit_preference: str = Form("Regular", max_length=20),
    front_image: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    photo = storage.normalise_photo(storage.read_upload(front_image))
    cut = worker_client.cutout(photo)
    path = storage.save("avatars", "front", cut or photo)
    avatar = UserAvatar(name=name.strip() or "My Avatar", height_cm=height_cm,
                        fit_preference=fit_preference, front_image_path=path)
    db.add(avatar)
    db.commit()
    return {"status": "created", "avatar_id": avatar.id, "background_removed": cut is not None}
