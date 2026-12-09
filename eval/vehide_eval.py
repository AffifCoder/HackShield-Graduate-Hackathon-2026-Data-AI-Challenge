#!/usr/bin/env python3
"""VehiDE evaluation: measures the vision agent on real damage photos.

Uses the validation split annotations (0Val_via_annos.json). IMPORTANT:
VehiDE contains ONLY damaged vehicles (zero true negatives), so
damage_present agreement is reported as a sanity check, NOT as accuracy.

Meaningful metrics computed here:
- severity agreement: Gemini severity vs annotation-derived severity
  (region count: 1-2 minor, 3-4 moderate, >=5 severe)
- localization: IoU between the Gemini-predicted damage bbox and the
  union bbox of annotated damage polygons
- damage_present agreement (sanity only)

Usage: python eval/vehide_eval.py [--sample N] [--models a,b,c] [--resume]
Requires GOOGLE_API_KEY; free tier is ~20 requests/day/model so models
can be rotated with --models.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_env = ROOT / ".env"
if _env.exists():
    for line in _env.read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

VEHIDE = ROOT / "data" / "vehide" / "dataset"
VAL_ANNO = VEHIDE / "0Val_via_annos.json"
IMG_DIRS = [VEHIDE / "image" / "image", VEHIDE / "validation" / "validation"]

_DAMAGE_CLASSES = {
    "rach", "thung", "be_den", "vo_kinh", "mat_bo_phan",
    "mop_lom", "tray_son",
}

_SEVERITY_ORDER = {"none": 0, "minor": 1, "moderate": 2, "severe": 3}

_VISION_PROMPT = (
    "You are an automobile damage assessor. Look at this image and answer with JSON only: "
    '{"damage_present": bool, "severity": "none|minor|moderate|severe", '
    '"zones": ["damaged car parts in English"], '
    '"bbox": [x_min, y_min, x_max, y_max] normalized 0-1 around ALL visible damage, '
    '"description": "one sentence"}. '
    "Coordinates are fractions of image width/height."
)


def load_annotations() -> dict:
    return json.loads(VAL_ANNO.read_text())


def find_image(name: str) -> Path | None:
    for d in IMG_DIRS:
        p = d / name
        if p.exists():
            return p
    return None


def gt_severity(n_regions: int) -> str:
    if n_regions >= 5:
        return "severe"
    if n_regions >= 3:
        return "moderate"
    return "minor"


def gt_bbox(entry: dict, img_size) -> list | None:
    """Union bbox of all annotated damage polygons, normalized 0-1."""
    w, h = img_size
    xs, ys = [], []
    for r in entry.get("regions", []):
        xs += r.get("all_x", [])
        ys += r.get("all_y", [])
    if not xs or not ys or not w or not h:
        return None
    return [min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h]


def iou(a: list, b: list) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def image_size(path: Path):
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:
        return (None, None)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=30)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--delay", type=float, default=0.0)
    ap.add_argument("--models", default="",
                    help="comma-separated model rotation (free tier ~20 req/day/model)")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "results" / "vehide-eval.json"))
    args = ap.parse_args()

    if not VAL_ANNO.exists():
        print(f"annotations not found at {VAL_ANNO}; extract VehiDE first")
        return 1

    annos = load_annotations()
    names = sorted(annos.keys())
    rng = random.Random(args.seed)
    sample_names = rng.sample(names, min(args.sample, len(names)))

    done = set()
    if args.resume and Path(args.out).exists():
        try:
            prev = json.loads(Path(args.out).read_text())
            done = {r["image"] for r in prev.get("rows", [])
                    if r.get("pred_damage") is not None}
        except Exception:
            pass
    if done:
        print(f"resuming: {len(done)} images already evaluated")

    from vericlaim.agents import llm

    have_key = llm.gemini_available()
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    rows = []
    latencies = []
    call_idx = 0

    for name in sample_names:
        if name in done:
            continue
        entry = annos[name]
        regions = entry.get("regions", [])
        gt_damage = any(r.get("class") in _DAMAGE_CLASSES for r in regions)
        sev = gt_severity(len(regions)) if gt_damage else "none"
        img = find_image(name)

        row = {
            "image": name,
            "gt_damage": gt_damage,
            "gt_regions": len(regions),
            "gt_severity": sev,
            "image_found": bool(img),
        }
        if img and have_key:
            gbbox = gt_bbox(entry, image_size(img))
            row["gt_bbox"] = gbbox
            model = models[call_idx % len(models)] if models else None
            call_idx += 1
            t0 = time.perf_counter()
            raw = llm.analyze_image(str(img), _VISION_PROMPT, model=model)
            lat = time.perf_counter() - t0
            latencies.append(lat)
            if args.delay:
                time.sleep(args.delay)
            pred = None
            if raw:
                try:
                    s, e = raw.find("{"), raw.rfind("}")
                    pred = json.loads(raw[s:e + 1]) if s != -1 else None
                except (ValueError, json.JSONDecodeError):
                    pred = None
            row.update({
                "model": model or os.environ.get("GEMINI_MODEL", "default"),
                "pred_damage": bool(pred.get("damage_present")) if pred else None,
                "pred_severity": pred.get("severity") if pred else None,
                "pred_zones": pred.get("zones") if pred else None,
                "pred_bbox": pred.get("bbox") if pred else None,
                "latency_s": round(lat, 2),
                "raw": (raw or "")[:300],
            })
            row["damage_agreement"] = (
                row["pred_damage"] == gt_damage
                if row["pred_damage"] is not None else None
            )
            # severity agreement (ordinal)
            ps = row["pred_severity"]
            if ps in _SEVERITY_ORDER:
                row["severity_exact"] = (_SEVERITY_ORDER[ps] == _SEVERITY_ORDER.get(sev, -1))
                row["severity_within1"] = abs(
                    _SEVERITY_ORDER[ps] - _SEVERITY_ORDER.get(sev, -1)) <= 1
            # bbox IoU
            pb = row["pred_bbox"]
            if isinstance(pb, list) and len(pb) == 4 and gbbox:
                try:
                    pb = [float(x) for x in pb]
                    pb = [max(0.0, min(1.0, v)) for v in pb]
                    if pb[2] > pb[0] and pb[3] > pb[1]:
                        row["bbox_iou"] = round(iou(pb, gbbox), 3)
                except (TypeError, ValueError):
                    pass
        rows.append(row)

    # merge previously evaluated rows when resuming
    if args.resume and Path(args.out).exists():
        try:
            prev_rows = {
                r["image"]: r
                for r in json.loads(Path(args.out).read_text()).get("rows", [])
            }
            by_name = {r["image"]: r for r in rows}
            merged = []
            for n in sample_names:
                merged.append(by_name.get(n) or prev_rows.get(n))
            rows = [r for r in merged if r]
        except Exception:
            pass

    evaluated = [r for r in rows if r.get("pred_damage") is not None]
    n = len(evaluated)

    def rate(key):
        vals = [r[key] for r in evaluated if r.get(key) is not None]
        return round(sum(1 for v in vals if v) / len(vals), 3) if vals else None

    def mean(key):
        vals = [r[key] for r in evaluated if isinstance(r.get(key), (int, float))]
        return round(sum(vals) / len(vals), 3) if vals else None

    report = {
        "dataset": "VehiDE validation split",
        "annotations": str(VAL_ANNO),
        "sample_size": len(rows),
        "evaluated_with_vision": n,
        "gemini_available": have_key,
        "notes": [
            "VehiDE contains ONLY damaged vehicles: damage_present agreement "
            "is a sanity check, not accuracy (no true negatives).",
            "severity GT derived from annotated region count "
            "(1-2 minor, 3-4 moderate, >=5 severe).",
            "bbox_iou compares predicted damage bbox vs union of annotated "
            "damage polygons.",
        ],
        "metrics": {
            "damage_present_agreement_sanity": rate("damage_agreement"),
            "severity_exact_match": rate("severity_exact"),
            "severity_within_one_level": rate("severity_within1"),
            "mean_bbox_iou": mean("bbox_iou"),
            "bbox_iou_samples": sum(1 for r in evaluated if "bbox_iou" in r),
            "mean_latency_s": round(sum(latencies) / len(latencies), 2) if latencies else None,
            "estimated_cost_usd": round(n * 0.0001, 4) if n else None,
        },
        "rows": rows,
    }

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
