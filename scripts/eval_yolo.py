"""Evaluate a trained YOLO segmentation model ONCE on the held-out VehiDE test split.

Usage (from the project root, with the project venv):
  .venv/Scripts/python scripts/eval_yolo.py --weights runs/vehide/s40/weights/best.pt

The test split (cars never seen in training or model selection, see
vehide_to_yolo.py) is meant to be scored a single time. The script refuses to
overwrite an existing report unless --force is given, so a second run is a
deliberate choice that shows up in git history.

Writes results/yolo-test-report.md (readable) and results/yolo-test-metrics.json.
Plots and the confusion matrix go to runs/vehide/<name>-test/ (git-ignored).
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "vehide" / "yolo" / "data.yaml"
LABELS = ROOT / "data" / "vehide" / "yolo" / "labels"
RESULTS = ROOT / "results"

FR = {
    "scratch": "rayure", "dent": "bosse", "crack": "fissure / déchirure",
    "missing_part": "pièce manquante", "broken_lamp": "phare / feu cassé",
    "puncture": "perforation", "broken_glass": "vitre brisée",
}


def split_counts(split: str) -> tuple[int, Counter]:
    """Number of photos and of damage outlines per class in a split."""
    files = list((LABELS / split).glob("*.txt"))
    c: Counter = Counter()
    for f in files:
        for line in f.read_text().splitlines():
            if line.strip():
                c[int(line.split()[0])] += 1
    return len(files), c


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--weights", required=True)
    p.add_argument("--imgsz", type=int, default=640)
    p.add_argument("--batch", type=int, default=16)
    p.add_argument("--force", action="store_true", help="overwrite an existing test report")
    args = p.parse_args()

    report = RESULTS / "yolo-test-report.md"
    metrics_path = RESULTS / "yolo-test-metrics.json"
    if report.exists() and not args.force:
        raise SystemExit(f"{report} exists: the test split has already been scored (use --force deliberately)")

    from ultralytics import YOLO

    weights = Path(args.weights)
    run_name = weights.parents[1].name
    model = YOLO(str(weights))
    names = model.names

    t0 = time.time()
    m = model.val(data=str(DATA), split="test", imgsz=args.imgsz, batch=args.batch,
                  project=str(ROOT / "runs" / "vehide"), name=f"{run_name}-test",
                  exist_ok=True, plots=True, verbose=False)
    wall = time.time() - t0

    n_photos, counts = split_counts("test")
    per_class = []
    idx = list(m.seg.ap_class_index)
    for k in sorted(names):
        if k in idx:
            i = idx.index(k)
            row = {
                "class": names[k], "label_fr": FR.get(names[k], names[k]), "instances": counts.get(k, 0),
                "mask_map50": float(m.seg.ap50[i]), "mask_map50_95": float(m.seg.ap[i]),
                "mask_precision": float(m.seg.p[i]), "mask_recall": float(m.seg.r[i]),
                "box_map50": float(m.box.ap50[i]), "box_map50_95": float(m.box.ap[i]),
            }
        else:
            row = {"class": names[k], "label_fr": FR.get(names[k], names[k]), "instances": counts.get(k, 0)}
        per_class.append(row)

    out = {
        "date_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "weights": str(weights.relative_to(ROOT)) if weights.is_absolute() else str(weights),
        "split": "test", "photos": n_photos, "instances": sum(counts.values()), "imgsz": args.imgsz,
        "overall": {
            "mask_map50": float(m.seg.map50), "mask_map50_95": float(m.seg.map),
            "mask_precision": float(m.seg.mp), "mask_recall": float(m.seg.mr),
            "box_map50": float(m.box.map50), "box_map50_95": float(m.box.map),
            "box_precision": float(m.box.mp), "box_recall": float(m.box.mr),
        },
        "speed_ms_per_photo": {k: round(float(v), 2) for k, v in m.speed.items()},
        "wall_seconds": round(wall, 1),
        "per_class": per_class,
        "confusion_matrix": m.confusion_matrix.matrix.tolist(),
        "confusion_labels": [names[k] for k in sorted(names)] + ["background"],
    }
    RESULTS.mkdir(exist_ok=True)
    metrics_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    o = out["overall"]
    sp = out["speed_ms_per_photo"]
    lines = [
        "# Modèle de dommages YOLO : mesure unique sur le jeu de test VehiDE",
        "",
        f"- **Date (UTC)** : `{out['date_utc']}`",
        f"- **Modèle** : YOLO11s-seg entraîné sur VehiDE (`{out['weights']}`), images {args.imgsz} px",
        f"- **Jeu de test** : {n_photos} photos, {out['instances']} dommages annotés, de voitures "
        "jamais vues à l'entraînement ni pour choisir le modèle (découpage par voiture, voir `scripts/vehide_to_yolo.py`)",
        "- **Mesuré une seule fois** : le script refuse de réécrire ce rapport sans `--force`.",
        "",
        "## Résultat global",
        "",
        "| Mesure | Contour (masque) | Boîte |",
        "| --- | ---: | ---: |",
        f"| mAP50 | **{o['mask_map50']:.3f}** | {o['box_map50']:.3f} |",
        f"| mAP50-95 | {o['mask_map50_95']:.3f} | {o['box_map50_95']:.3f} |",
        f"| Précision | {o['mask_precision']:.3f} | {o['box_precision']:.3f} |",
        f"| Rappel | {o['mask_recall']:.3f} | {o['box_recall']:.3f} |",
        "",
        f"Vitesse (GPU RTX 4060 portable, par photo) : préparation {sp.get('preprocess', 0)} ms, "
        f"modèle {sp.get('inference', 0)} ms, post-traitement {sp.get('postprocess', 0)} ms.",
        "",
        "## Par type de dommage",
        "",
        "| Type | Dommages dans le test | mAP50 contour | mAP50 boîte | Précision | Rappel |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in sorted(per_class, key=lambda r: -r.get("mask_map50", -1)):
        if "mask_map50" in r:
            lines.append(f"| {r['label_fr']} (`{r['class']}`) | {r['instances']} | **{r['mask_map50']:.3f}** | "
                         f"{r['box_map50']:.3f} | {r['mask_precision']:.3f} | {r['mask_recall']:.3f} |")
        else:
            lines.append(f"| {r['label_fr']} (`{r['class']}`) | {r['instances']} | n/a | n/a | n/a | n/a |")
    lines += [
        "",
        "## Lecture",
        "",
        "- **mAP50** : un dommage compte comme trouvé si le contour prédit recouvre au moins 50 % du contour annoté "
        "et que le type est juste ; 1 = parfait.",
        "- La matrice de confusion (types confondus entre eux, ou dommage manqué = `background`) est dans "
        "`yolo-test-metrics.json` et en image dans `runs/vehide/" + f"{run_name}-test/`.",
        "- Ce score mesure la **détection** sur des photos VehiDE. Il ne mesure ni la gravité ni le coût : "
        "dans VeriClaim, le modèle produit des preuves (type, zone, surface) que l'arbitre combine avec le devis et le contrat.",
    ]
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(report.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
