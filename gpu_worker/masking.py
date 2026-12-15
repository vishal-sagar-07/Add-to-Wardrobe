"""Chooses which part of the person CatVTON repaints. CPU only.

CatVTON was trained on broad "clothing-agnostic" masks: the whole body area a
garment type can cover, not the outline of one garment. So that is the default
here. The garment's measurements only ever *add* room (a wide skirt, a long
top), or free the lower legs when its photo clearly shows a short hem.
"""
from dataclasses import dataclass

import cv2
import numpy as np

from garment import Garment, rows, run_width
from parsing import LABELS, ellipse, largest_parts, mask_of

HEM_MARGIN = 0.10         # extra length below a measured hem
DEFAULT_FULLNESS = 1.7    # room for a skirt of unknown width
TROUSER_FULLNESS = 1.25


@dataclass
class Body:
    """Landmarks in pixels, read from the parse. Fractions are only fallbacks."""
    chin: int
    shoulder: int
    waist: int
    ankle: int
    center: int
    waist_width: int

    def below_waist(self, share: float) -> int:
        return int(self.waist + share * (self.ankle - self.waist))

    def below_shoulder(self, share: float) -> int:
        return int(self.shoulder + share * (self.ankle - self.shoulder))


def find_body(labels: np.ndarray) -> Body:
    h, w = labels.shape
    person = largest_parts(labels != 0)
    top, bottom = rows(person) or (int(h * 0.05), int(h * 0.95))
    face = rows(largest_parts(mask_of(labels, "face")))
    chin = face[1] if face else top + int((bottom - top) * 0.14)

    feet = rows(mask_of(labels, "feet"))
    ankle = bottom - int((bottom - chin) * 0.05)
    if feet and feet[0] > chin + (bottom - chin) * 0.75:
        ankle = max(feet[0], bottom - int((bottom - chin) * 0.10))
    reach = max(ankle - chin, 1)

    clothes = rows(largest_parts(mask_of(labels, "top", "dress", "torso", "arms")))
    shoulder = int(np.clip(clothes[0] if clothes else chin, chin, chin + reach * 0.10))

    # An untucked top hides the waistband, so cap how low the waist can be.
    waist = chin + int(reach * 0.36)
    lower = rows(largest_parts(mask_of(labels, "skirt", "pants")))
    if lower:
        waist = int(np.clip(lower[0], chin + reach * 0.26, waist))

    core = person & ~mask_of(labels, "arms", "hands", "bag", "hair")
    xs = np.flatnonzero(core[max(0, waist - 6): waist + 7].any(0))
    if not len(xs):
        xs = np.flatnonzero(person.any(0))
    center = int(np.median(xs)) if len(xs) else w // 2
    width = int(np.clip(run_width(core, waist, center), reach * 0.12, reach * 0.22))
    return Body(chin, shoulder, waist, ankle, center, width)


def socks_to_legs(labels: np.ndarray, body: Body) -> np.ndarray:
    """The parser calls socks "pants"; separate pieces below the knee are legs."""
    labels = labels.copy()
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask_of(labels, "pants", "skirt").astype(np.uint8))
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_TOP] > body.below_waist(0.45):
            labels[lab == i] = LABELS.index("legs")
    return labels


def hem_line(body: Body, garment: Garment, h: int) -> int:
    """Lowest row the new garment may reach. Unknown length means all the way."""
    if garment.category == "upper":
        hips = body.below_waist(0.16)
        if garment.drop:
            hips = max(hips, int(body.shoulder + garment.drop * body.waist_width * 1.15))
        return min(hips, body.below_waist(0.45))
    if garment.length is None or garment.length > 0.82:
        return min(h - 1, body.below_waist(1.07))  # right down to the shoes
    place = body.below_waist if garment.category == "lower" else body.below_shoulder
    return min(h - 1, place(garment.length + HEM_MARGIN))


def build_mask(labels: np.ndarray, garment: Garment) -> np.ndarray:
    """Boolean area to repaint, given the parse of the person."""
    h, w = labels.shape
    unit = max(1, h // 128)  # 8 px at 1024: one latent cell
    body = find_body(labels)
    labels = socks_to_legs(labels, body)
    cat = garment.category
    hem = hem_line(body, garment, h)
    row = np.arange(h)[:, None]
    legs = mask_of(labels, "legs")
    start, fullness = body.waist, garment.fullness

    if cat == "upper":
        area = mask_of(labels, "top", "dress", "scarf", "torso", "arms")
        keep = mask_of(labels, "face", "hair", "hands", "legs", "feet", "hat", "glasses", "bag")
        keep |= mask_of(labels, "skirt", "pants") & (row > hem)
        start, fullness = (body.shoulder + body.waist) // 2, 1.1
    elif cat == "lower":
        area = mask_of(labels, "skirt", "pants", "belt") | (legs & (row <= hem))
        keep = mask_of(labels, "face", "hair", "hands", "arms", "top", "torso", "feet", "bag", "scarf")
        dress = mask_of(labels, "dress")
        if dress.sum() > mask_of(labels, "top").sum():
            keep |= dress & (row < body.waist)  # wearing a dress: only its skirt part makes way
        area |= dress & (row >= body.waist)
    else:
        area = mask_of(labels, "top", "dress", "skirt", "pants", "belt", "scarf", "torso", "arms")
        area |= legs & (row <= hem)
        keep = mask_of(labels, "face", "hair", "hands", "feet", "hat", "glasses")
    if fullness is None:
        fullness = TROUSER_FULLNESS if garment.trousers else DEFAULT_FULLNESS

    bare = (legs | mask_of(labels, "pants")) & (row <= hem)
    if cat == "lower" and garment.trousers and bare[body.below_waist(0.5):].any():
        # Trousers follow this person's own stance, widened to the cut.
        shin = bare[body.below_waist(0.5): body.below_waist(0.9)].sum(1) / 2
        leg = np.median(shin[shin > 0]) if (shin > 0).any() else 0
        wanted = (garment.leg_width or 0.6) * body.waist_width
        grow = int(np.clip((wanted - leg) / 2, w * 0.01, w * 0.06)) + unit
        area |= cv2.dilate(bare.astype(np.uint8), ellipse(grow * 2 + 1)).astype(bool) & (row <= hem + unit)
    elif hem > start:
        # A simple flare from waist to hem: room for the cut, no guessed outline.
        half_top = body.waist_width * 1.1 / 2
        half_hem = min(body.waist_width * max(fullness, 1.1) * 1.15 / 2, w * 0.42)
        c = body.center
        corners = [[c - half_top, start], [c + half_top, start], [c + half_hem, hem], [c - half_hem, hem]]
        room = np.zeros((h, w), np.uint8)
        cv2.fillPoly(room, [np.array(corners).astype(np.int32)], 1)
        area |= room.astype(bool)

    # Smooth the outline so the old garment's exact shape can't leak through.
    area = cv2.morphologyEx((area & ~keep).astype(np.uint8), cv2.MORPH_CLOSE, ellipse(unit * 5))
    area = cv2.dilate(area, ellipse(unit * 3)).astype(bool)

    # Face, hands and shoes stay pixel-exact; other protected parts give way
    # slightly, so no sliver of the old garment survives along their border.
    strict = mask_of(labels, "face", "hands", "feet", "glasses")
    soft = cv2.erode((keep & ~strict).astype(np.uint8), ellipse(unit)).astype(bool)
    return largest_parts(area & ~strict & ~soft, 0.01)
