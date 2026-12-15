"""CPU-only helpers around an outfit: taking one piece off, and typing a photo."""
import cv2
import numpy as np
from PIL import Image

from garment import BODY_LABELS, clone_fabric, rows
from masking import find_body, socks_to_legs
from parsing import HumanParser, ellipse, flatten_on_white, mask_of

UPPER_BODY = ("face", "hair", "top", "scarf", "hat", "glasses", "arms", "hands", "torso", "jewelry", "bag")
LOWER_BODY = ("skirt", "pants", "belt", "legs", "feet")


def _halves(labels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Split a figure into what belongs to its top half and its bottom half."""
    body = find_body(labels)
    labels = socks_to_legs(labels, body)
    below = np.arange(labels.shape[0])[:, None] >= body.waist
    dress = mask_of(labels, "dress")
    return mask_of(labels, *UPPER_BODY) | (dress & ~below), mask_of(labels, *LOWER_BODY) | (dress & below)


def keep_one_piece(base: Image.Image, outfit: Image.Image, keep: str, parser: HumanParser) -> Image.Image:
    """Undress one slot without the GPU.

    `base` is the plain avatar and `outfit` a finished top + bottom look of the
    same size. The kept half comes from the outfit and the other half from the
    avatar, like a paper doll. Both were painted over the same photo, so they
    line up exactly.
    """
    plain, look = np.asarray(base).astype(np.float32), np.asarray(outfit).astype(np.float32)
    labels_plain = parser.probabilities(flatten_on_white(base)).argmax(0)
    labels_look = parser.probabilities(flatten_on_white(outfit)).argmax(0)

    # The top half always lies over the bottom half.
    if keep == "lower":
        front_px, front_labels, back_px, back_labels = plain, labels_plain, look, labels_look
    else:
        front_px, front_labels, back_px, back_labels = look, labels_look, plain, labels_plain
    front = _halves(front_labels)[0] & (front_px[..., 3] > 127)
    back = _halves(back_labels)[1] & (back_px[..., 3] > 127) & ~front

    # The removed piece may have hidden part of the waistband: continue the fabric up.
    h = plain.shape[0]
    body = find_body(back_labels)
    figure = cv2.morphologyEx((front | back).astype(np.uint8), cv2.MORPH_CLOSE, ellipse(h // 24)).astype(bool)
    row = np.arange(h)[:, None]
    gap = figure & ~front & ~back & (row > body.waist - h // 16) & (row < body.below_waist(0.5))
    gap &= (plain[..., 3] > 127) | (look[..., 3] > 127)
    cloth = back & mask_of(back_labels, "skirt", "pants", "dress")
    source = cv2.erode(cloth.astype(np.uint8), ellipse(5)).astype(bool)
    if gap.any() and source.any():
        top, bottom = rows(cloth)
        filled = clone_fabric(back_px[..., :3].astype(np.uint8), gap, source, max(bottom - top, 1))
        back_px = back_px.copy()
        back_px[..., :3][gap] = filled[gap]
        back_px[..., 3][gap] = 255
        back |= gap

    # Lay the front over the back with a soft, narrow seam.
    def coverage(part, pixels):
        return np.where(cv2.dilate(part.astype(np.uint8), ellipse(5)) > 0, pixels[..., 3] / 255, 0.0)

    over = coverage(front, front_px) * cv2.GaussianBlur(front.astype(np.float32), (0, 0), 1.2)
    # Where only the front exists, its own edge softness is all that matters.
    alone = cv2.dilate(back.astype(np.uint8), ellipse(9)) == 0
    over = np.where(alone, coverage(front, front_px), over)
    under = coverage(back, back_px) * (1 - over)
    alpha = over + under
    rgb = front_px[..., :3] * over[..., None] + back_px[..., :3] * under[..., None]
    rgb /= np.maximum(alpha, 1e-3)[..., None]
    return Image.fromarray(np.dstack([rgb, alpha * 255]).clip(0, 255).astype(np.uint8), "RGBA")


def guess_category(photo: Image.Image, parser: HumanParser) -> dict:
    """Type a garment from its photo: {category, confidence 0-1, reason}."""
    image = flatten_on_white(photo)
    image.thumbnail((1024, 1024))
    labels = parser.probabilities(image).argmax(0)
    h = labels.shape[0]
    top, bottom, dress = mask_of(labels, "top"), mask_of(labels, "skirt", "pants"), mask_of(labels, "dress")
    total = int(top.sum() + bottom.sum() + dress.sum())

    def answer(category, confidence, reason):
        return {"category": category, "confidence": round(float(confidence), 2), "reason": reason}

    if total < labels.size * 0.01:
        return answer(None, 0, "no clothing found in the photo")
    t, b, d = top.sum() / total, bottom.sum() / total, dress.sum() / total
    if d > 0.55:
        return answer("overall", 0.6 + 0.35 * d, "one piece covering top and bottom")
    lab = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2LAB).astype(np.float32)
    matching = min(t, b) > 0.03 and np.linalg.norm((lab[top].mean(0) - lab[bottom].mean(0)) * (0.5, 1, 1)) < 14
    if matching and mask_of(labels, "face").any() and mask_of(labels, "feet").any():
        return answer("overall", 0.8, "a matching top and bottom, shown head to toe")
    if b < 0.08:
        return answer("upper", 0.9, "only a top is shown")
    if b > 0.88:
        return answer("lower", 0.9, "only a bottom is shown")
    if mask_of(labels, *BODY_LABELS).mean() <= 0.015:
        return answer("overall", 0.85, "a top and bottom laid out together")

    # Worn together: the piece being sold is the one the photographer kept whole.
    if bottom[int(h * 0.985):].any() and not mask_of(labels, "feet").any():
        return answer("upper", 0.8, "the bottom is cropped out of the photo")
    if mask_of(labels, "face").mean() < 0.002:
        return answer("lower", 0.8, "the photo is framed on the bottom")
    if matching:
        return answer("overall", 0.65, "a matching top and bottom")
    return answer("upper" if t >= b else "lower", 0.35, "a top and bottom are worn together")
