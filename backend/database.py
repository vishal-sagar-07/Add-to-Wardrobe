"""SQLite models and session handling."""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String, Text, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from config import DB_PATH

engine = create_engine(f"sqlite:///{DB_PATH.as_posix()}", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autoflush=False, bind=engine)
Base = declarative_base()


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class UserAvatar(Base):
    __tablename__ = "user_avatars"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, default="My Avatar")
    height_cm = Column(Integer, default=170)
    fit_preference = Column(String, default="Regular")
    front_image_path = Column(String, nullable=False)
    side_image_path = Column(String, nullable=True)
    back_image_path = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow)


class GarmentItem(Base):
    __tablename__ = "garment_items"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False)
    brand = Column(String, default="Web Store")
    category = Column(String, default="upper")  # "upper" | "lower" | "overall"
    price = Column(String, default="")
    original_image_url = Column(Text, default="")
    local_image_path = Column(Text, nullable=True)
    source_url = Column(Text, default="")


class SavedOutfit(Base):
    __tablename__ = "saved_outfits"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    top_garment_id = Column(Integer, nullable=True)  # also holds full outfits
    bottom_garment_id = Column(Integer, nullable=True)
    result_image_path = Column(Text, nullable=False)


class TryOnRender(Base):
    """Finished renders, keyed by exactly what went in, so repeats are instant."""

    __tablename__ = "tryon_renders"

    id = Column(Integer, primary_key=True)
    key = Column(Text, nullable=False, unique=True, index=True)
    image_path = Column(Text, nullable=False)
    report = Column(Text, default="{}")
    created_at = Column(DateTime, default=utcnow)


def init_db():
    # Only creates tables that are missing; existing ones are never altered.
    Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
