"""CatVTON try-on engine for an 8 GB laptop GPU.

Only the CatVTON UNet and VAE ever touch the GPU (FP16, sliced and tiled).
Parsing, background removal and the safety checker stay on the CPU.
"""
import gc
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np
import torch
from huggingface_hub import snapshot_download
from PIL import Image, ImageOps

from garment import CATEGORIES, LOWER_CLOTHES, UPPER_CLOTHES, extract_garment
from layers import guess_category, keep_one_piece
from masking import build_mask
from parsing import BackgroundRemover, HumanParser, ellipse, flatten_on_white, mask_of

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.join(HERE, "CatVTON"))

BASE_REPO = "booksforcharlie/stable-diffusion-inpainting"
CATVTON_REPO = "zhengchong/CatVTON"

SIZE = (768, 1024)  # the resolution the "mix" weights were trained at; never exceeded
MIN_STEPS, MAX_STEPS = 28, 32

Progress = Callable[[str, float], None]


class ContentBlocked(Exception):
    """The safety checker rejected a result."""


@dataclass
class Settings:
    steps: int = 30
    guidance: float = 2.5
    seed: int = 42


@dataclass
class Result:
    image: Image.Image      # RGBA, transparent background
    report: dict


def cached_snapshot(repo: str, patterns: list[str]) -> str:
    """Use the local copy when complete; only go online for a first download."""
    try:
        return snapshot_download(repo, allow_patterns=patterns, local_files_only=True)
    except Exception:
        return snapshot_download(repo, allow_patterns=patterns)


class Helpers:
    """The CPU-side models. Ready well before CatVTON, and usable on their own."""

    def __init__(self, on_stage: Callable[[str], None] = print):
        on_stage("Loading background remover")
        self.remover = BackgroundRemover()
        on_stage("Loading garment parser")
        self.parser = HumanParser()

    def cutout(self, image: Image.Image) -> Image.Image:
        return self.remover.cutout(ImageOps.exif_transpose(image))

    def classify(self, image: Image.Image) -> dict:
        return guess_category(ImageOps.exif_transpose(image), self.parser)

    def person_canvas(self, person: Image.Image) -> Image.Image:
        """RGBA figure padded (never cropped) to 3:4, so heads and shoes survive."""
        person = ImageOps.exif_transpose(person)
        if person.mode != "RGBA" or person.getchannel("A").getextrema()[0] > 250:
            person = self.remover.cutout(person)
        return ImageOps.pad(person, SIZE, Image.LANCZOS, color=(255, 255, 255, 0))

    def keep_one_piece(self, base: Image.Image, outfit: Image.Image, keep: str) -> Image.Image:
        return keep_one_piece(self.person_canvas(base), self.person_canvas(outfit), keep, self.parser)


class TryOnEngine:
    def __init__(self, helpers: Helpers, on_stage: Callable[[str], None] = print):
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.helpers, self.parser, self.remover = helpers, helpers.parser, helpers.remover
        self._gpu = threading.Lock()  # one generation at a time, whoever calls

        on_stage("Loading try-on model (first run downloads about 5 GB)")
        from diffusers.pipelines.stable_diffusion.safety_checker import StableDiffusionSafetyChecker
        from model.pipeline import CatVTONPipeline
        from transformers import CLIPImageProcessor

        weights = cached_snapshot(CATVTON_REPO, ["mix-48k-1024/*"])
        base = cached_snapshot(
            BASE_REPO,
            ["model_index.json", "scheduler/*", "feature_extractor/*", "safety_checker/*", "unet/*"],
        )
        self.pipeline = CatVTONPipeline(
            base_ckpt=base,
            attn_ckpt=weights,
            attn_ckpt_version="mix",
            weight_dtype=torch.float16 if self.device == "cuda" else torch.float32,
            use_tf32=self.device == "cuda",
            device=self.device,
            skip_safety_check=True,  # run below instead, on the CPU and with a clear error
        )
        # Work in small pieces, so it fits in 8 GB of video memory.
        self.pipeline.vae.enable_slicing()
        self.pipeline.vae.enable_tiling()
        on_stage("Loading safety checker")
        self.safety_features = CLIPImageProcessor.from_pretrained(base, subfolder="feature_extractor")
        self.safety_checker = StableDiffusionSafetyChecker.from_pretrained(base, subfolder="safety_checker").eval()
        self._free()

    def _free(self):
        gc.collect()
        if self.device == "cuda":
            torch.cuda.empty_cache()

    def _check_safety(self, image: Image.Image):
        pixels = self.safety_features(image, return_tensors="pt").pixel_values
        with torch.inference_mode():
            _, flagged = self.safety_checker(images=[np.asarray(image)], clip_input=pixels)
        if any(flagged):
            raise ContentBlocked(
                "The safety filter blocked this result. It can misfire on skin-coloured or "
                "revealing garments; try a different photo or garment."
            )

    def tryon(
        self,
        person: Image.Image,
        cloth: Image.Image,
        category: str,
        settings: Settings | None = None,
        progress: Progress = lambda stage, fraction: None,
    ) -> Result:
        if category not in CATEGORIES:
            raise ValueError(f"Unknown garment category: {category}")
        settings = settings or Settings()
        steps = min(max(settings.steps, MIN_STEPS), MAX_STEPS)
        started = time.perf_counter()

        # --- Everything up to the mask runs on the CPU.
        progress("Studying your photo", 0.02)
        canvas = self.helpers.person_canvas(person)
        person_alpha = np.asarray(canvas)[..., 3].astype(np.float32) / 255.0
        person_rgb = flatten_on_white(canvas)
        labels = self.parser.probabilities(person_rgb).argmax(0)

        progress("Cutting out the garment", 0.06)
        garment = extract_garment(ImageOps.exif_transpose(cloth), category, self.parser, self.remover)
        reference = ImageOps.pad(garment.image, SIZE, Image.LANCZOS, color=(255, 255, 255))
        mask = build_mask(labels, garment)
        if mask.mean() < 0.005:
            raise ValueError("Couldn't find where this garment goes. Use a clear, full-body front photo.")

        raw, usage = self._paint(person_rgb, reference, mask, steps, settings, progress)

        progress("Final touches", 0.90)
        self._check_safety(raw)
        image = self._composite(raw, person_rgb, person_alpha, mask, garment)
        self.last = {"mask": mask, "garment": garment, "raw": raw, "labels": labels}  # for debugging
        report = {
            "seconds": round(time.perf_counter() - started, 1),
            "steps": steps,
            **usage,
            "fit": describe_fit(garment),
        }
        return Result(image, report)

    def _paint(self, person_rgb, reference, mask, steps, settings, progress) -> tuple[Image.Image, dict]:
        """The only GPU work in the app: one run at a time, at full speed."""
        done = 0

        def on_step(*_):
            nonlocal done
            done += 1
            progress("Tailoring the outfit", 0.12 + 0.76 * min(done / steps, 1.0))

        on_gpu = self.device == "cuda"
        with self._gpu:
            self._free()
            if on_gpu:
                torch.cuda.reset_peak_memory_stats()
            progress("Tailoring the outfit", 0.12)
            hook = self.pipeline.unet.register_forward_hook(on_step)
            try:
                with torch.inference_mode():
                    raw = self.pipeline(
                        image=person_rgb,
                        condition_image=reference,
                        mask=Image.fromarray(mask.astype(np.uint8) * 255),
                        num_inference_steps=steps,
                        guidance_scale=settings.guidance,
                        generator=torch.Generator(device=self.device).manual_seed(settings.seed),
                    )[0]
                peak = round(torch.cuda.max_memory_reserved() / 1e9, 2) if on_gpu else None
            finally:
                hook.remove()
                self._free()
        return raw, {"peak_vram_gb": peak}

    def _composite(self, raw, person_rgb, person_alpha, mask, garment) -> Image.Image:
        """Blend the repainted area over the untouched original, then cut out."""
        soft = cv2.GaussianBlur(cv2.dilate(mask.astype(np.float32), ellipse(5)), (0, 0), 3)
        out = np.asarray(raw) * soft[..., None] + np.asarray(person_rgb) * (1 - soft[..., None])
        blended = Image.fromarray(out.astype(np.uint8))

        # Background: rembg gives the fine edge, the parser vetoes non-person areas.
        probs = self.parser.probabilities(blended)
        person = cv2.GaussianBlur(1 - probs[0], (0, 0), 2)
        new_alpha = self.remover.alpha(blended).astype(np.float32) / 255.0
        gate = np.clip((person - 0.15) / 0.3, 0, 1)
        new_alpha = np.maximum(new_alpha * gate, np.clip((person - 0.85) / 0.1, 0, 1))
        alpha = new_alpha * soft + person_alpha * (1 - soft)

        out = match_colour(out, probs.argmax(0), mask, garment)
        # Edge pixels are mixed with the white backdrop; remove it to avoid a halo.
        solid = np.maximum(alpha, 0.25)[..., None]
        out = np.clip((out - 255 * (1 - solid)) / solid, 0, 255)
        rgba = np.dstack([out, alpha * 255]).clip(0, 255).astype(np.uint8)
        return Image.fromarray(rgba, "RGBA")


def match_colour(image: np.ndarray, labels: np.ndarray, mask: np.ndarray, garment) -> np.ndarray:
    """Undo CatVTON's colour drift: match the garment's average colour to its photo.

    The top and bottom of a set are matched separately. Only the average moves,
    so folds, shading and prints stay exactly as painted.
    """
    photo = cv2.cvtColor(np.asarray(garment.image).astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    lab = cv2.cvtColor(image.clip(0, 255).astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    inner = cv2.erode(garment.mask.astype(np.uint8), ellipse(5)).astype(bool)
    parts = [(mask_of(garment.labels, *names) & inner, mask_of(labels, *names) & mask)
             for names in (UPPER_CLOTHES, LOWER_CLOTHES)]
    if not all(a.sum() > 0.1 * inner.sum() and b.sum() > 0.05 * mask.sum() for a, b in parts):
        names = {"upper": UPPER_CLOTHES, "lower": LOWER_CLOTHES}.get(garment.category, UPPER_CLOTHES + LOWER_CLOTHES)
        parts = [(inner, mask_of(labels, *names) & mask)]
    for source, target in parts:
        core = cv2.erode(target.astype(np.uint8), ellipse(7)).astype(bool)
        if source.sum() < 500 or core.sum() < 500:
            continue
        shift = (photo[source].mean(0) - lab[core].mean(0)) * (0.6, 1, 1)  # go easy on lightness
        shift = np.clip(shift, (-12, -40, -40), (12, 40, 40))
        lab += cv2.GaussianBlur(target.astype(np.float32), (0, 0), 2)[..., None] * shift.astype(np.float32)
    return cv2.cvtColor(lab, cv2.COLOR_LAB2RGB).clip(0, 1) * 255


def describe_fit(garment) -> dict:
    """Only what the photo really shows: where the hem lands and how full it is."""
    hem = shape = None
    if garment.category != "upper":
        if garment.length is not None:
            # Put full outfits on the same waist-to-ankle scale as bottoms.
            share = garment.length if garment.category == "lower" else (garment.length - 0.3) / 0.7
            spots = [(0.15, "at the hips"), (0.40, "mid-thigh"), (0.58, "at the knee"),
                     (0.85, "mid-calf"), (9, "at the ankle")]
            hem = next(text for limit, text in spots if share < limit)
        if garment.fullness is not None and not garment.trousers:
            shape = "flared" if garment.fullness >= 1.9 else "A-line" if garment.fullness >= 1.4 else "straight"
    return {"hem": hem, "shape": shape, "worn_reference": garment.worn}
