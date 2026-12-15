"""Image segmentation: human/garment parsing and background removal.

Both run on the CPU, always. The GPU is reserved for CatVTON.
"""
import os
import threading

import cv2
import numpy as np
import torch
from PIL import Image
from rembg import new_session
from rembg import remove as rembg_remove
from transformers import SegformerForSemanticSegmentation

PARSER_REPO = "fashn-ai/fashn-human-parser"
PARSER_W, PARSER_H = 384, 576  # resolution the parser was trained at

LABELS = [
    "background", "face", "hair", "top", "dress", "skirt", "pants", "belt", "bag",
    "hat", "scarf", "glasses", "arms", "hands", "legs", "feet", "torso", "jewelry",
]
ID = {name: i for i, name in enumerate(LABELS)}

_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class HumanParser:
    """FASHN human parser (SegFormer-B4) on the CPU, averaged over a horizontal flip."""

    def __init__(self):
        # Half the cores at most: quick enough, without heating the laptop.
        torch.set_num_threads(min(8, max(1, (os.cpu_count() or 4) // 2)))
        self.model = SegformerForSemanticSegmentation.from_pretrained(PARSER_REPO).to("cpu").eval()
        self._lock = threading.Lock()

    @torch.inference_mode()
    def probabilities(self, image: Image.Image) -> np.ndarray:
        """Per-class probabilities, shape (18, H, W), at the image's own size."""
        rgb = np.asarray(image.convert("RGB"))
        h, w = rgb.shape[:2]
        small = cv2.resize(rgb, (PARSER_W, PARSER_H), interpolation=cv2.INTER_AREA)
        x = ((small.astype(np.float32) / 255.0 - _MEAN) / _STD).transpose(2, 0, 1).copy()
        batch = torch.from_numpy(x)[None]
        batch = torch.cat([batch, batch.flip(-1)])
        with self._lock:
            logits = self.model(pixel_values=batch).logits.float()
        logits = (logits[:1] + logits[1:].flip(-1)) / 2
        probs = logits.softmax(1)
        probs = torch.nn.functional.interpolate(
            probs, size=(h, w), mode="bilinear", align_corners=False
        )
        return probs[0].numpy()


class BackgroundRemover:
    """rembg pinned to the CPU so the GPU's memory stays free for diffusion."""

    def __init__(self):
        self.session = new_session("u2net", providers=["CPUExecutionProvider"])

    def cutout(self, image: Image.Image) -> Image.Image:
        return rembg_remove(image.convert("RGB"), session=self.session).convert("RGBA")

    def alpha(self, image: Image.Image) -> np.ndarray:
        return np.asarray(self.cutout(image))[..., 3]


def mask_of(labels: np.ndarray, *names: str) -> np.ndarray:
    return np.isin(labels, [ID[n] for n in names])


def flatten_on_white(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(white, rgba).convert("RGB")
    return image.convert("RGB")


def largest_parts(mask: np.ndarray, min_share: float = 0.04) -> np.ndarray:
    """Drop specks: keep components at least `min_share` the size of the biggest."""
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if n <= 2:
        return mask.astype(bool)
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep = 1 + np.flatnonzero(areas >= areas.max() * min_share)
    return np.isin(lab, keep)


def ellipse(size: int) -> np.ndarray:
    size = max(1, int(size)) | 1
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
