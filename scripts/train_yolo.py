"""Train a YOLO segmentation model on the VehiDE dataset built by vehide_to_yolo.py.

Usage (from the project root, with the project venv):
  .venv/Scripts/python scripts/train_yolo.py --model yolo11s-seg.pt --epochs 50 --name s50
  .venv/Scripts/python scripts/train_yolo.py --fraction 0.1 --epochs 1 --name speedtest   # timing test

Everything is written under runs/ (git-ignored): pretrained weights in
runs/pretrained/, training runs in runs/vehide/<name>/ (best.pt, results.csv, plots).
The test split is never used here; evaluate it once with scripts/eval_yolo.py.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "vehide" / "yolo" / "data.yaml"
RUNS = ROOT / "runs"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", default="yolo11s-seg.pt", help="pretrained checkpoint (downloaded on first use)")
    p.add_argument("--epochs", type=int, default=50)
    p.add_argument("--imgsz", type=int, default=640)
    p.add_argument("--batch", type=int, default=16)
    p.add_argument("--fraction", type=float, default=1.0, help="share of the train split to use")
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--patience", type=int, default=15, help="stop after this many epochs without improvement")
    p.add_argument("--name", required=True)
    p.add_argument("--resume", action="store_true", help="resume runs/vehide/<name>/weights/last.pt")
    args = p.parse_args()

    if not DATA.exists():
        raise SystemExit(f"{DATA} not found: run scripts/vehide_to_yolo.py first")

    # On Windows, keep the PC from going to sleep while this process trains
    # (released automatically when the process ends). Closing the lid still sleeps.
    if os.name == "nt":
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)

    # Ultralytics downloads helper weights (e.g. for its AMP check) into the
    # working directory: keep them in runs/pretrained, not in the project root.
    pretrained = RUNS / "pretrained"
    pretrained.mkdir(parents=True, exist_ok=True)
    os.chdir(pretrained)

    from ultralytics import YOLO

    if args.resume:
        model = YOLO(RUNS / "vehide" / args.name / "weights" / "last.pt")
        model.train(resume=True)
        return

    model = YOLO(args.model)
    model.train(
        data=str(DATA),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        fraction=args.fraction,
        workers=args.workers,
        patience=args.patience,
        project=str(RUNS / "vehide"),
        name=args.name,
        exist_ok=True,
        seed=0,
        deterministic=False,
        plots=True,
    )


if __name__ == "__main__":
    main()
