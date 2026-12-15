"""Cuts one garment out of any product photo and measures it. CPU only.

Nothing here is tuned to particular products:

* Sizes are relative to the garment itself, never to the photo.
* Length and fullness are only reported when the photo really shows them (see
  `_measure`). Otherwise they are None, and the mask stays generous.
* Fabric hidden by hair, hands or a bag is rebuilt from the garment's own
  texture, so CatVTON never sees white bites or blurry patches.
"""
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image
from scipy.ndimage import binary_fill_holes, distance_transform_edt

from parsing import LABELS, BackgroundRemover, HumanParser, ellipse, flatten_on_white, largest_parts, mask_of

CATEGORIES = ("upper", "lower", "overall")
UPPER_CLOTHES = ("top", "dress")
LOWER_CLOTHES = ("skirt", "pants")
GARMENT_LABELS = {
    "upper": UPPER_CLOTHES,
    "lower": LOWER_CLOTHES,
    "overall": ("top", "dress", "skirt", "pants", "belt", "scarf"),
}
BODY_LABELS = ("face", "hair", "arms", "hands", "legs", "feet", "torso")
IN_FRONT = ("hands", "arms", "hair", "jewelry", "bag")  # things that hide fabric

WORK_SIDE = 1536  # longest side the photo is processed at


@dataclass
class Garment:
    image: Image.Image       # the garment alone, on white
    mask: np.ndarray         # its pixels in `image`
    labels: np.ndarray       # parser labels for `image`
    category: str
    worn: bool               # photographed on a person
    trousers: bool           # the lower half has two legs
    length: float | None     # share of the way to the ankle, from the shoulder (full outfits)
                             # or waist (bottoms). None = the photo doesn't show it
    drop: float | None       # tops only: length as a multiple of the hip width
    fullness: float | None   # hem width / waist width; None = can't tell
    leg_width: float | None  # trousers: one leg's width / waist width


def rows(mask: np.ndarray) -> tuple[int, int] | None:
    ys = np.flatnonzero(mask.any(1))
    return (int(ys[0]), int(ys[-1])) if len(ys) else None


def run_width(mask: np.ndarray, y: float, center: int | None = None) -> int:
    """Width at row y. With `center`, only the unbroken run through it (so no sleeves)."""
    widths = []
    for row in mask[max(0, int(y) - 2): int(y) + 3]:
        xs = np.flatnonzero(row)
        if not len(xs):
            continue
        if center is None:
            widths.append(xs[-1] - xs[0] + 1)
            continue
        breaks = np.flatnonzero(np.diff(xs) > 1)
        starts, ends = np.r_[xs[0], xs[breaks + 1]], np.r_[xs[breaks], xs[-1]]
        nearest = np.argmin(np.maximum(np.maximum(starts - center, center - ends), 0))
        widths.append(ends[nearest] - starts[nearest] + 1)
    return int(np.median(widths)) if widths else 0


# ---------------------------------------------------------------------------
# Measuring, only where there is evidence
# ---------------------------------------------------------------------------
def _standing(labels: np.ndarray, garment: np.ndarray) -> int | None:
    """The ankle's row if the model visibly stands upright, otherwise None."""
    feet = largest_parts(mask_of(labels, "feet"), 0.25)
    found, span = rows(feet), rows(garment)
    if not found or not span or found[1] <= span[0]:
        return None
    height = found[1] - span[0]
    n, _, stats, _ = cv2.connectedComponentsWithStats(feet.astype(np.uint8))
    bottoms = [stats[i, cv2.CC_STAT_TOP] + stats[i, cv2.CC_STAT_HEIGHT] for i in range(1, n)]
    if max(bottoms) - min(bottoms) > height * 0.12:
        return None  # one foot up: sitting, climbing, kicking
    if np.ptp(np.flatnonzero((feet | garment).any(0))) > height * 0.9:
        return None  # sitting or lying down
    return int(found[1] - (found[1] - found[0]) * 0.6)


def _measure(labels: np.ndarray, shape: np.ndarray, category: str, worn: bool) -> dict:
    top, bottom = rows(shape)
    span = max(bottom - top, 1)
    center = int(np.median(np.where(shape)[1]))
    solid = binary_fill_holes(shape)  # a hand in front must not split a row in two

    def widths(lo, hi, middle=None):
        found = [run_width(solid, top + span * f, middle) for f in np.linspace(lo, hi, 9)]
        return [x for x in found if x] or [0]

    skirt, pants = mask_of(labels, "skirt") & shape, mask_of(labels, "pants") & shape
    least = 0.5 if category == "lower" else 0.12
    trousers = bool(pants.sum() > skirt.sum() and pants.sum() > shape.sum() * least)
    out = {"trousers": trousers, "length": None, "drop": None, "fullness": None, "leg_width": None}
    cut_off = bottom >= shape.shape[0] * 0.985  # runs out of the photo

    if category == "upper":
        hips = np.percentile(widths(0.7, 0.95, center), 75)
        if hips and not cut_off:
            out["drop"] = float(span / hips)
        return out

    ankle = _standing(labels, shape) if worn else None
    if ankle and ankle > top:
        out["length"] = float(min(span / (ankle - top), 1.0))
    elif not worn and category == "lower" and not cut_off:
        # Laid flat, a waistband is about a third of the waist-to-ankle length.
        waistband = max(widths(0.02, 0.08))
        guess = span / max(waistband, 1) * 0.33
        out["length"] = float(guess) if guess < 0.7 else 1.0

    if ankle or not worn:
        lo, hi = (0.0, 0.12) if category == "lower" else (0.2, 0.5)
        # Percentiles, so one stray row (a flying drape, a notch) can't decide.
        waist = np.percentile(widths(lo, hi, center), 25)
        hem = np.percentile(widths(0.75, 0.97), 75)
        if waist:
            out["fullness"] = float(np.clip(hem / waist, 1.0, 2.6))
            if trousers:
                t, b = rows(pants)
                legs = [pants[int(t + (b - t) * f)].sum() / 2 for f in np.linspace(0.6, 0.95, 8)]
                out["leg_width"] = float(np.clip(max(legs) / waist, 0.3, 1.2))
    return out


# ---------------------------------------------------------------------------
# Rebuilding hidden fabric
# ---------------------------------------------------------------------------
def _symmetry(shape: np.ndarray) -> int | None:
    """Mirror axis as (left + right), if the garment's upper part is symmetric."""
    top, bottom = rows(shape)
    part = shape[top: top + max(int((bottom - top) * 0.45), 2)]
    step = max(1, shape.shape[1] // 256)
    small = part[::step, ::step]
    xs = np.flatnonzero(small.any(0))
    if not len(xs):
        return None
    middle, reach = int(xs[0] + xs[-1]), max(2, len(xs) // 5)
    best, axis = 0.0, None
    for total in range(middle - reach, middle + reach + 1):
        mirrored = _mirror(small, total)
        score = (small & mirrored).sum() / max((small | mirrored).sum(), 1)
        if score > best:
            best, axis = score, total * step
    return axis if best > 0.8 else None


def _mirror(mask: np.ndarray, axis: int) -> np.ndarray:
    source = axis - np.arange(mask.shape[1])
    ok = (source >= 0) & (source < mask.shape[1])
    out = np.zeros_like(mask)
    out[:, ok] = mask[:, source[ok]]
    return out


def _close(mask: np.ndarray, size: int) -> np.ndarray:
    """Morphological closing at quarter size, because the kernel is large."""
    h, w = mask.shape
    pad = size // 4 + 2
    small = cv2.resize(mask.astype(np.uint8), (max(w // 4, 1), max(h // 4, 1)), interpolation=cv2.INTER_AREA)
    small = cv2.copyMakeBorder(small, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0)
    small = cv2.morphologyEx(small, cv2.MORPH_CLOSE, ellipse(size // 4))[pad:-pad, pad:-pad]
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)


def clone_fabric(rgb: np.ndarray, gap: np.ndarray, clean: np.ndarray, size: int, axis: int | None = None) -> np.ndarray:
    """Fill each piece of `gap` with the best-matching real patch from `clean`.

    Tries nearby shifted copies and, for symmetric garments, the mirrored side.
    The winner is the copy whose surroundings match the gap's own edge best.
    """
    if not gap.any() or not clean.any():
        return rgb.copy()
    out = rgb.astype(np.float32).copy()
    h, w = gap.shape
    near = distance_transform_edt(~clean, return_distances=False, return_indices=True)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(gap.astype(np.uint8))
    rim_size = max(3, size // 60)
    step = max(2, size // 50)
    rng = np.random.default_rng(0)
    for i in range(1, n):
        x, y, bw, bh = stats[i, :4]
        pad = rim_size * 2
        y0, x0 = max(0, y - pad), max(0, x - pad)
        box = np.s_[y0: y + bh + pad, x0: x + bw + pad]
        piece = lab[box] == i
        rim = cv2.dilate(piece.astype(np.uint8), ellipse(rim_size * 2 + 1)).astype(bool) & ~piece & clean[box]
        py, px = (a + o for a, o in zip(np.where(piece), (y0, x0)))
        ry, rx = (a + o for a, o in zip(np.where(rim), (y0, x0)))
        some = rng.choice(len(py), min(len(py), 600), replace=False)
        edge = rng.choice(len(ry), min(len(ry), 400), replace=False) if len(ry) else None

        best, chosen = np.inf, None
        reach = int(max(bw, bh) + size * 0.2)
        wide, narrow = np.arange(-reach, reach + 1, step), np.arange(-3, 4) * step
        for flip in (False, True) if axis is not None else (False,):
            shifts = narrow if flip else wide
            for dy in shifts:
                sy = py[some] + dy
                if sy.min() < 0 or sy.max() >= h:
                    continue
                for dx in shifts:
                    sx = (axis - px[some] if flip else px[some]) + dx
                    if sx.min() < 0 or sx.max() >= w or clean[sy, sx].mean() < 0.97:
                        continue
                    cost = 6.0 * np.hypot(dy, 0 if flip else dx) / size  # prefer close by
                    if edge is not None:
                        qy = np.clip(ry[edge] + dy, 0, h - 1)
                        qx = np.clip((axis - rx[edge] if flip else rx[edge]) + dx, 0, w - 1)
                        cost += float(np.abs(out[ry[edge], rx[edge]] - out[qy, qx]).mean())
                    if cost < best:
                        best, chosen = cost, (flip, dy, dx)
        if chosen is None:
            nearest = cv2.GaussianBlur(rgb[near[0][box], near[1][box]].astype(np.float32), (0, 0), max(1.0, size / 150))
            out[box][piece] = nearest[piece]
            continue
        flip, dy, dx = chosen
        sy = np.clip(py + dy, 0, h - 1)
        sx = np.clip((axis - px if flip else px) + dx, 0, w - 1)
        bad = ~clean[sy, sx]
        sy[bad], sx[bad] = near[0][sy[bad], sx[bad]], near[1][sy[bad], sx[bad]]
        patch = out[sy, sx]
        if len(ry):  # match the light around the gap
            qy = np.clip(ry + dy, 0, h - 1)
            qx = np.clip((axis - rx if flip else rx) + dx, 0, w - 1)
            patch = patch + np.clip(np.median(out[ry, rx] - out[qy, qx], 0), -20, 20)
        out[py, px] = patch
    # Soften only the seams.
    g = gap.astype(np.uint8)
    seam = (cv2.dilate(g, ellipse(5)) - cv2.erode(g, ellipse(5))).astype(bool)
    soft = cv2.GaussianBlur(out, (0, 0), max(0.8, size / 700))
    return np.where(seam[..., None], soft, out).clip(0, 255).astype(np.uint8)


def _hidden_fabric(found: np.ndarray, occluder: np.ndarray, size: int, axis: int | None) -> np.ndarray:
    """Where the garment continues behind hair, hands, arms or a bag."""
    touched = cv2.dilate(occluder.astype(np.uint8), ellipse(max(3, size // 80))).astype(bool)
    closed = _close(found, int(size * 0.16))
    gaps = (closed | binary_fill_holes(closed)) & ~found & touched
    if axis is not None:
        gaps |= _mirror(found, axis) & ~found & touched
    n, lab, stats, _ = cv2.connectedComponentsWithStats(gaps.astype(np.uint8))
    gaps = np.isin(lab, [i for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] < found.sum() * 0.1])
    # Pinholes, whatever the parser called them.
    holes = binary_fill_holes(found) & ~found
    n, lab, stats, _ = cv2.connectedComponentsWithStats(holes.astype(np.uint8))
    return gaps | np.isin(lab, [i for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] < found.sum() * 0.002])


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------
def extract_garment(photo: Image.Image, category: str, parser: HumanParser, remover: BackgroundRemover) -> Garment:
    photo = flatten_on_white(photo)
    photo.thumbnail((WORK_SIDE, WORK_SIDE), Image.LANCZOS)
    rgb = np.asarray(photo)
    h, w = rgb.shape[:2]

    probs = parser.probabilities(photo)
    labels = probs.argmax(0)
    worn = bool(mask_of(labels, *BODY_LABELS).mean() > 0.015)
    names = GARMENT_LABELS[category]
    if category == "upper" and mask_of(labels, "top").sum() > mask_of(labels, "dress").sum():
        names = ("top",)
    ids = [LABELS.index(n) for n in names]
    every = [LABELS.index(n) for n in GARMENT_LABELS["overall"]]
    soft, clothes = probs[ids].sum(0), probs[every].sum(0)

    if (soft > 0.5).sum() < 0.12 * (clothes > 0.5).sum():
        # The type doesn't match the photo (say, a dress filed under Bottom): use whatever is worn.
        soft, ids = clothes, every
    if not worn:
        # No person: the cutout has the finer edge. Use it when it agrees that this
        # is a single garment; otherwise (a set, or props in shot) trust the parser.
        outer = remover.alpha(photo).astype(np.float32) / 255.0
        solid, mine = outer > 0.5, soft > 0.5
        agreement = (solid & mine).sum() / max((solid | mine).sum(), 1)
        if agreement > 0.85 or mine.mean() < 0.02:
            soft = outer
    found = soft > 0.5
    if found.mean() < 0.005:
        raise ValueError("No garment could be found in this photo. Try a clearer product image.")
    found = largest_parts(found)

    # Second look, zoomed in: the parser works at 384x576, so a close crop is far sharper.
    ys, xs = np.where(found)
    pad = int(max(np.ptp(ys), np.ptp(xs)) * 0.10)
    crop = np.s_[max(0, ys.min() - pad): ys.max() + pad + 1, max(0, xs.min() - pad): xs.max() + pad + 1]
    if worn and found[crop].size < 0.75 * w * h:
        close = parser.probabilities(Image.fromarray(rgb[crop]))[ids].sum(0)
        refined = soft.copy()
        refined[crop] = 0.35 * soft[crop] + 0.65 * close
        if (refined > 0.5).sum() > 0.6 * found.sum():
            soft, found = refined, largest_parts(refined > 0.5)

    facts = _measure(labels, found, category, worn)

    pixels = rgb
    if worn:
        ys, xs = np.where(found)
        size = int(max(np.ptp(ys), np.ptp(xs), 1))
        occluder = mask_of(labels, *IN_FRONT) & ~found
        axis = _symmetry(found) if category != "lower" else None
        gaps = _hidden_fabric(found, occluder, size, axis)
        if gaps.any():
            # Fabric right next to hair or skin is tinted by it, so don't copy from there.
            inner = cv2.erode(found.astype(np.uint8), ellipse(size // 100)).astype(bool)
            away = inner & ~cv2.dilate((occluder | gaps).astype(np.uint8), ellipse(size // 40)).astype(bool)
            clean = away if away.sum() > 0.3 * inner.sum() else inner
            fringe = found & cv2.dilate(gaps.astype(np.uint8), ellipse(size // 60)).astype(bool)
            pixels = clone_fabric(rgb, gaps | fringe, clean & ~fringe, size, axis)
            whole = found | gaps
            near = cv2.dilate(gaps.astype(np.uint8), ellipse(size // 16)).astype(bool)
            smooth = cv2.morphologyEx(whole.astype(np.uint8), cv2.MORPH_OPEN, ellipse(size // 28)).astype(bool)
            whole = largest_parts(whole & (smooth | ~near), 0.02)  # drop thin spikes between strands
            soft = np.where(gaps & whole, 1.0, np.where(near & ~whole, 0.0, soft))
            found = whole

    edge = cv2.GaussianBlur(soft.astype(np.float32), (0, 0), 1.2)
    alpha = np.clip((edge - 0.45) / 0.2, 0, 1) * cv2.dilate(found.astype(np.uint8), ellipse(5))
    out = (pixels * alpha[..., None] + 255 * (1 - alpha[..., None])).astype(np.uint8)

    ys, xs = np.where(alpha > 0.5)
    pad = int(max(np.ptp(ys), np.ptp(xs)) * 0.05)
    box = np.s_[max(0, ys.min() - pad): ys.max() + pad + 1, max(0, xs.min() - pad): xs.max() + pad + 1]
    return Garment(Image.fromarray(out[box]), (alpha > 0.9)[box], labels[box], category, worn, **facts)
