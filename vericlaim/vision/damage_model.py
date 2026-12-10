"""Local car-damage model: YOLO11s-seg trained on VehiDE (scripts/train_yolo.py).

Scored once on 1,372 held-out test photos (results/yolo-test-report.md):
mask mAP50 0.366 overall, from 0.757 (broken glass) down to 0.152 (dent).

The model runs on the GPU when there is one, otherwise on the CPU. It is
loaded once, on first use, and shared by the pipeline and the web demo.

Weights are looked up in this order:
  1. $VERICLAIM_DAMAGE_MODEL (a path; the value "off" disables the model)
  2. models/damage-yolo11s-seg.pt
  3. runs/vehide/s40/weights/best.pt (the training output)
When none is available, or ultralytics is not installed, `available()` is
False and the image agent falls back to Gemini, then to "not analyzed".
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
_CANDIDATES = [ROOT / "models" / "damage-yolo11s-seg.pt",
               ROOT / "runs" / "vehide" / "s40" / "weights" / "best.pt"]

CONF = 0.25          # Ultralytics default prediction threshold, not tuned on the test split
IMGSZ = 640
MIN_SIDE = 160       # below this, a photo is too small to show damage
BLANK_STD = 4.0      # grey-level spread under which a photo is blank

LABELS_FR = {
    "scratch": "rayure", "dent": "bosse", "crack": "fissure",
    "missing_part": "pièce manquante", "broken_lamp": "phare/feu cassé",
    "puncture": "perforation", "broken_glass": "vitre brisée",
}
# Colour per damage type (RGB), distinct on light and dark car bodies
COLORS = {
    "scratch": (255, 193, 7), "dent": (0, 145, 255), "crack": (255, 87, 34),
    "missing_part": (156, 39, 176), "broken_lamp": (0, 200, 140),
    "puncture": (233, 30, 99), "broken_glass": (0, 188, 212),
}

_lock = threading.Lock()
_model = None
_load_error: Optional[str] = None


def weights_path() -> Optional[Path]:
    env = os.environ.get("VERICLAIM_DAMAGE_MODEL", "").strip()
    if env.lower() == "off":
        return None
    if env:
        p = Path(env)
        return p if p.exists() else None
    return next((p for p in _CANDIDATES if p.exists()), None)


def available() -> bool:
    if weights_path() is None:
        return False
    try:
        import ultralytics  # noqa: F401
    except ImportError:
        return False
    return _load_error is None


def _get_model():
    global _model, _load_error
    if _model is None:
        path = weights_path()
        if path is None:
            raise RuntimeError("damage model weights not found")
        try:
            from ultralytics import YOLO
            _model = YOLO(str(path))
        except Exception as e:  # corrupt weights, incompatible version...
            _load_error = str(e)[:200]
            raise
    return _model


@dataclass
class Detection:
    type: str
    confidence: float
    area_pct: float                        # share of the photo covered by the outline
    box: Tuple[float, float, float, float]  # x1, y1, x2, y2 as fractions of width/height
    polygon: List[Tuple[float, float]] = field(default_factory=list, repr=False)

    @property
    def label_fr(self) -> str:
        return LABELS_FR.get(self.type, self.type)


@dataclass
class Analysis:
    status: str                  # "ok", "unreadable", "low_quality"
    detail: str = ""
    width: int = 0
    height: int = 0
    detections: List[Detection] = field(default_factory=list)
    ms: float = 0.0


def check_quality(path: Path):
    """Open the photo fully; return (Analysis-or-None, PIL image).

    A truncated, blank or tiny photo is reported, never guessed on.
    """
    from PIL import Image, ImageStat
    try:
        with Image.open(path) as im:
            im.load()
            img = im.convert("RGB")
    except Exception as e:
        return Analysis("unreadable", f"image illisible : {str(e)[:120]}"), None
    w, h = img.size
    if min(w, h) < MIN_SIDE:
        return Analysis("low_quality", f"image trop petite ({w}x{h} px)", w, h), img
    if max(ImageStat.Stat(img.convert("L")).stddev) < BLANK_STD:
        return Analysis("low_quality", "image uniforme (vide ou noire)", w, h), img
    return None, img


def analyze(path: Path) -> Analysis:
    """Run the damage model on one photo."""
    import time
    bad, img = check_quality(Path(path))
    if bad is not None:
        return bad
    w, h = img.size
    t = time.perf_counter()
    with _lock:
        model = _get_model()
        # agnostic_nms: one type per region. Without it the model can put two
        # labels on the same hole (e.g. missing part 0.55 and puncture 0.55).
        res = model.predict(img, conf=CONF, imgsz=IMGSZ, verbose=False, retina_masks=False,
                            agnostic_nms=True)[0]
    ms = (time.perf_counter() - t) * 1000
    dets: List[Detection] = []
    names = res.names
    boxes = res.boxes
    polys = res.masks.xyn if res.masks is not None else []
    for i in range(len(boxes)):
        x1, y1, x2, y2 = (float(v) for v in boxes.xyxyn[i].tolist())
        poly = [(float(a), float(b)) for a, b in polys[i]] if i < len(polys) else []
        dets.append(Detection(
            type=names[int(boxes.cls[i])], confidence=float(boxes.conf[i]),
            area_pct=round(100 * _poly_area(poly), 2) if poly else round(100 * (x2 - x1) * (y2 - y1), 2),
            box=(x1, y1, x2, y2), polygon=poly,
        ))
    dets.sort(key=lambda d: -d.confidence)
    return Analysis("ok", "", w, h, dets, round(ms, 1))


def warm_up() -> bool:
    """Load the model and run it once on a dummy image, so the first real photo
    is fast (the web server calls this at startup, in the background)."""
    if not available():
        return False
    try:
        from PIL import Image
        with _lock:
            _get_model().predict(Image.new("RGB", (IMGSZ, IMGSZ), (128, 128, 128)),
                                 conf=CONF, imgsz=IMGSZ, verbose=False)
        return True
    except Exception:
        return False


def _poly_area(poly: List[Tuple[float, float]]) -> float:
    """Shoelace area of a polygon in normalised coordinates (0..1)."""
    s = 0.0
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        s += x1 * y2 - x2 * y1
    return abs(s) / 2


# Severity from what is seen. A heuristic, NOT measured: VehiDE has no severity
# label. Documented as such in the report; the repair estimate stays the
# reference for the amount.
_SEVERE_TYPES = {"missing_part"}
_MODERATE_TYPES = {"dent", "crack", "puncture", "broken_lamp", "broken_glass"}


def severity(dets: List[Detection]) -> str:
    if not dets:
        return "unknown"   # nothing found does not prove there is no damage
    area = sum(d.area_pct for d in dets)
    types = {d.type for d in dets}
    if types & _SEVERE_TYPES or area >= 25:
        return "severe"
    if types & _MODERATE_TYPES or area >= 5:
        return "moderate"
    return "minor"


def annotate(path: Path, analysis: Optional[Analysis] = None, max_side: int = 1100):
    """Return a PIL image with the damage outlines and labels drawn on the photo."""
    from PIL import Image, ImageDraw, ImageFont
    analysis = analysis or analyze(path)
    with Image.open(path) as im:
        img = im.convert("RGB")
    scale = min(1.0, max_side / max(img.size))
    if scale < 1:
        img = img.resize((round(img.width * scale), round(img.height * scale)))
    W, H = img.size
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for d in analysis.detections:
        c = COLORS.get(d.type, (255, 255, 255))
        if len(d.polygon) >= 3:
            pts = [(x * W, y * H) for x, y in d.polygon]
            od.polygon(pts, fill=c + (90,), outline=c + (255,), width=3)
        else:
            x1, y1, x2, y2 = d.box
            od.rectangle([x1 * W, y1 * H, x2 * W, y2 * H], outline=c + (255,), width=3)
    out = Image.alpha_composite(img.convert("RGBA"), overlay)
    draw = ImageDraw.Draw(out)
    try:
        font = ImageFont.truetype("arial.ttf", max(14, W // 55))
    except OSError:
        font = ImageFont.load_default()
    for d in analysis.detections:
        c = COLORS.get(d.type, (255, 255, 255))
        x1, y1 = d.box[0] * W, d.box[1] * H
        text = f"{d.label_fr} {d.confidence:.0%}"
        tb = draw.textbbox((0, 0), text, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        ty = max(0, y1 - th - 8)
        draw.rectangle([x1, ty, x1 + tw + 10, ty + th + 8], fill=c + (255,))
        draw.text((x1 + 5, ty + 3), text, fill=(0, 0, 0), font=font)
    return out.convert("RGB")
