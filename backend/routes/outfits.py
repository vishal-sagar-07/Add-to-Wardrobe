from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import storage
from database import GarmentItem, SavedOutfit, get_db
from routes.wardrobe import serialize as serialize_garment

router = APIRouter(prefix="/outfits", tags=["lookbook"])


def find(outfit_id: int, db: Session) -> SavedOutfit:
    outfit = db.get(SavedOutfit, outfit_id)
    if not outfit:
        raise HTTPException(404, "That look is no longer in your lookbook.")
    return outfit


@router.get("")
def list_outfits(db: Session = Depends(get_db)):
    garments = {g.id: g for g in db.query(GarmentItem)}
    return [
        {
            "id": o.id,
            "name": o.name,
            "image_url": storage.public_url(o.result_image_path),
            "garments": [
                serialize_garment(garments[i]) for i in (o.top_garment_id, o.bottom_garment_id) if i in garments
            ],
        }
        for o in db.query(SavedOutfit).order_by(SavedOutfit.id.desc())
    ]


class SaveOutfitRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    top_id: int | None = None
    bottom_id: int | None = None
    result_image_url: str


@router.post("/save", status_code=201)
def save_outfit(req: SaveOutfitRequest, db: Session = Depends(get_db)):
    path = storage.from_public_url(req.result_image_url)
    if not path.startswith("storage/tryons/") or not storage.resolve(path):
        raise HTTPException(422, "Try something on first, then save the look.")
    outfit = SavedOutfit(name=req.name.strip() or "My Look", top_garment_id=req.top_id,
                         bottom_garment_id=req.bottom_id, result_image_path=path)
    db.add(outfit)
    db.commit()
    return {"status": "saved", "id": outfit.id}


class RenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.patch("/{outfit_id}")
def rename_outfit(outfit_id: int, req: RenameRequest, db: Session = Depends(get_db)):
    outfit = find(outfit_id, db)
    outfit.name = req.name.strip() or outfit.name
    db.commit()
    return {"status": "renamed", "name": outfit.name}


@router.delete("/{outfit_id}")
def delete_outfit(outfit_id: int, db: Session = Depends(get_db)):
    """Removes the lookbook entry. The picture stays in storage/tryons."""
    db.delete(find(outfit_id, db))
    db.commit()
    return {"status": "deleted"}
