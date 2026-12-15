from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy.orm import Session

import storage
import worker_client
from categories import Category, detect
from database import GarmentItem, SavedOutfit, get_db

router = APIRouter(prefix="/wardrobe", tags=["wardrobe"])


def serialize(item: GarmentItem) -> dict:
    local = storage.resolve(item.local_image_path)
    side = storage.short_side(item.local_image_path)
    return {
        "id": item.id,
        "title": item.title,
        "brand": item.brand or "",
        "category": item.category,
        "price": item.price or "",
        "image_url": storage.public_url(item.local_image_path) if local else item.original_image_url,
        "source_url": item.source_url or "",
        "can_try_on": local is not None,
        "photo": "missing" if not side else "tiny" if side < storage.MIN_GARMENT_SIDE
                 else "soft" if side < storage.SHARP_GARMENT_SIDE else "sharp",
    }


def find(garment_id: int, db: Session) -> GarmentItem:
    item = db.get(GarmentItem, garment_id)
    if not item:
        raise HTTPException(404, "That garment is no longer in your wardrobe.")
    return item


@router.get("")
def list_wardrobe(db: Session = Depends(get_db)):
    return [serialize(i) for i in db.query(GarmentItem).order_by(GarmentItem.id.desc())]


class ClipRequest(BaseModel):
    image_url: str = Field(max_length=4000)
    title: str = Field("Clipped Garment", max_length=300)
    brand: str = Field("Web Store", max_length=100)
    price: str = Field("", max_length=40)
    category: Category | None = None
    category_confirmed: bool = False  # the user picked it, so don't second-guess
    # Older versions of the extension sent "product_url".
    source_url: str = Field("", max_length=4000, validation_alias=AliasChoices("source_url", "product_url"))


class InspectRequest(BaseModel):
    image_url: str = Field(max_length=4000)
    title: str = Field("", max_length=300)
    source_url: str = Field("", max_length=4000)


@router.post("/inspect")
def inspect_garment(req: InspectRequest):
    """Preview for the extension: what would this be saved as? Stores nothing."""
    data = storage.download_image(req.image_url, req.source_url)
    storage.require_garment_detail(data)
    return detect(req.title, req.source_url, look=lambda: worker_client.classify(data)).as_dict()


@router.post("/clip", status_code=201)
def clip_garment(req: ClipRequest, db: Session = Depends(get_db)):
    data = storage.download_image(req.image_url, req.source_url)
    storage.require_garment_detail(data)
    source = req.source_url if req.source_url.startswith(("http://", "https://")) else ""
    if req.category and req.category_confirmed:
        category, sure = req.category, True
    else:
        found = detect(req.title, source, req.category, look=lambda: worker_client.classify(data))
        category, sure = found.category, found.sure
    item = GarmentItem(
        title=req.title.strip() or "Clipped Garment",
        brand=req.brand.strip() or "Web Store",
        category=category,
        price=req.price.strip(),
        original_image_url=req.image_url,
        local_image_path=storage.save("garments", "cloth", data),
        source_url=source,
    )
    db.add(item)
    db.commit()
    return {"status": "clipped", "garment_id": item.id, "category": item.category, "title": item.title, "sure": sure}


@router.post("/upload", status_code=201)
def upload_garment(
    title: str = Form("Uploaded Garment", max_length=300),
    category: str = Form("auto"),
    price: str = Form("", max_length=40),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    if category not in ("auto", "upper", "lower", "overall"):
        raise HTTPException(422, "Unknown category.")
    data = storage.read_upload(file)
    storage.require_garment_detail(data)
    sure = True
    if category == "auto":
        found = detect(title, look=lambda: worker_client.classify(data))
        category, sure = found.category, found.sure
    item = GarmentItem(
        title=title.strip() or "Uploaded Garment",
        brand="Local Upload",
        category=category,
        price=price.strip(),
        original_image_url="",
        local_image_path=storage.save("garments", "cloth", data),
        source_url="",
    )
    db.add(item)
    db.commit()
    return {"status": "uploaded", "garment_id": item.id, "category": item.category, "title": item.title, "sure": sure}


class CategoryUpdate(BaseModel):
    category: Category


@router.patch("/{garment_id}/category")
def update_category(garment_id: int, req: CategoryUpdate, db: Session = Depends(get_db)):
    item = find(garment_id, db)
    item.category = req.category
    db.commit()
    return {"status": "updated", "category": item.category}


@router.delete("/{garment_id}")
def delete_garment(garment_id: int, db: Session = Depends(get_db)):
    """Removes the wardrobe entry. The image file stays in storage/garments."""
    item = find(garment_id, db)
    # SQLite may hand this id to a future garment, so saved looks must let go of it.
    for column in (SavedOutfit.top_garment_id, SavedOutfit.bottom_garment_id):
        db.query(SavedOutfit).filter(column == garment_id).update({column: None})
    db.delete(item)
    db.commit()
    return {"status": "deleted"}
