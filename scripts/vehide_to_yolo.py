"""Convert VehiDE (VIA polygons) into a YOLO segmentation dataset with a leak-free split.

Why our own split: VehiDE's official train/validation split puts photos of the
SAME car (taken seconds apart, same plate stamp) on both sides. A score measured
on it is optimistic. Here every photo is assigned to a "session" (one car):

  - "Thumbnail<name>" is a copy of "<name>"            -> same session
  - byte-identical files                                -> same session
  - DDMMYYYY_HHMMSSimage... / z<epoch ms>_...           -> timestamp; photos less
    than SESSION_GAP_MIN minutes apart are one session
  - <case id>_H_M_S_...                                 -> same case id, same session
  - plain hash names                                    -> one session each

Sessions (not photos) are split 80/10/10 into train / val / test with a fixed
seed. test is used once, for the final score.

The original photos are never modified: each one is hard-linked (no extra disk
space) into data/vehide/yolo/images/<split>/. Files without a JPEG end marker
are COPIED instead, because Ultralytics rewrites such files in place to repair
them.

Usage:  python scripts/vehide_to_yolo.py
Output: data/vehide/yolo/{images,labels}/{train,val,test}/, data.yaml, split.json
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "vehide" / "dataset"
OUT = ROOT / "data" / "vehide" / "yolo"
SOURCES = [
    (SRC / "0Train_via_annos.json", SRC / "image" / "image"),
    (SRC / "0Val_via_annos.json", SRC / "validation" / "validation"),
]

# VehiDE class code -> (YOLO id, English name). Order = YOLO class ids.
CLASSES = [
    ("tray_son", "scratch"),
    ("mop_lom", "dent"),
    ("rach", "crack"),
    ("mat_bo_phan", "missing_part"),
    ("be_den", "broken_lamp"),
    ("thung", "puncture"),
    ("vo_kinh", "broken_glass"),
]
CLASS_ID = {code: i for i, (code, _) in enumerate(CLASSES)}

SPLITS = {"train": 0.8, "val": 0.1, "test": 0.1}
SEED = 42
SESSION_GAP_MIN = 10

RE_DATE = re.compile(r"(\d{2})(\d{2})(\d{4})_(\d{2})(\d{2})(\d{2})image")
RE_EPOCH = re.compile(r"^z(\d{13})_")
RE_CASE = re.compile(r"^(\d{4,6})_\d{1,2}_\d{1,2}_\d{1,2}_")


def base_name(name: str) -> str:
    return name[len("Thumbnail"):] if name.startswith("Thumbnail") else name


def timestamp(name: str) -> datetime | None:
    n = base_name(name)
    m = RE_DATE.search(n)
    if m:
        d, mo, y, h, mi, s = map(int, m.groups())
        try:
            return datetime(y, mo, d, h, mi, s)
        except ValueError:
            return None
    m = RE_EPOCH.match(n)
    if m:
        return datetime.fromtimestamp(int(m.group(1)) / 1000)
    return None


def jpeg_complete(path: Path) -> bool:
    with open(path, "rb") as f:
        f.seek(-2, 2)
        return f.read() == b"\xff\xd9"


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class UnionFind:
    def __init__(self, items):
        self.parent = {i: i for i in items}

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def load_records():
    records = {}
    for anno, img_dir in SOURCES:
        data = json.loads(anno.read_text(encoding="utf-8"))
        for name, entry in data.items():
            if name in records:
                sys.exit(f"duplicate file name across annotation files: {name}")
            records[name] = {"path": img_dir / name, "regions": entry["regions"]}
    return records


def build_sessions(records):
    names = sorted(records)
    uf = UnionFind(names)

    # Thumbnail copies and same case id.
    by_key = defaultdict(list)
    for n in names:
        by_key[("base", base_name(n))].append(n)
        m = RE_CASE.match(base_name(n))
        if m:
            by_key[("case", m.group(1))].append(n)
    # Byte-identical files.
    for n in names:
        by_key[("md5", file_md5(records[n]["path"]))].append(n)
    for group in by_key.values():
        for other in group[1:]:
            uf.union(group[0], other)

    # Photos taken less than SESSION_GAP_MIN minutes apart.
    timed = sorted((t, n) for n in names if (t := timestamp(n)) is not None)
    for (t0, n0), (t1, n1) in zip(timed, timed[1:]):
        if (t1 - t0).total_seconds() <= SESSION_GAP_MIN * 60:
            uf.union(n0, n1)

    sessions = defaultdict(list)
    for n in names:
        sessions[uf.find(n)].append(n)
    return list(sessions.values())


def assign_splits(sessions, total):
    rng = random.Random(SEED)
    order = sorted(sessions, key=lambda s: s[0])
    rng.shuffle(order)
    split_of = {}
    targets = [("train", SPLITS["train"] * total), ("val", (SPLITS["train"] + SPLITS["val"]) * total)]
    done = 0
    for session in order:
        split = "test"
        for name, limit in targets:
            if done < limit:
                split = name
                break
        for n in session:
            split_of[n] = split
        done += len(session)
    return split_of


def yolo_lines(regions, width, height):
    lines, skipped = [], 0
    for r in regions:
        cls = CLASS_ID.get(r.get("class"))
        xs, ys = r.get("all_x") or [], r.get("all_y") or []
        if cls is None or len(xs) != len(ys):
            skipped += 1
            continue
        pts = []
        for x, y in zip(xs, ys):
            pt = (min(max(x / width, 0.0), 1.0), min(max(y / height, 0.0), 1.0))
            if not pts or pt != pts[-1]:
                pts.append(pt)
        if len(set(pts)) < 3:
            skipped += 1
            continue
        coords = " ".join(f"{v:.6f}" for p in pts for v in p)
        lines.append(f"{cls} {coords}")
    return lines, skipped


def main():
    records = load_records()
    print(f"photos: {len(records)}")
    sessions = build_sessions(records)
    split_of = assign_splits(sessions, len(records))
    print(f"sessions (cars): {len(sessions)}")

    if OUT.exists():
        shutil.rmtree(OUT)
    for split in SPLITS:
        (OUT / "images" / split).mkdir(parents=True)
        (OUT / "labels" / split).mkdir(parents=True)

    stats = {s: Counter() for s in SPLITS}
    copied = linked = skipped_regions = 0
    for name in sorted(records):
        rec, split = records[name], split_of[name]
        src = rec["path"]
        dst = OUT / "images" / split / name
        if jpeg_complete(src):
            os.link(src, dst)
            linked += 1
        else:
            shutil.copy2(src, dst)
            copied += 1
        with Image.open(src) as im:
            width, height = im.size
        lines, skipped = yolo_lines(rec["regions"], width, height)
        skipped_regions += skipped
        (OUT / "labels" / split / (Path(name).stem + ".txt")).write_text("\n".join(lines) + "\n", encoding="utf-8")
        stats[split]["photos"] += 1
        for line in lines:
            stats[split][CLASSES[int(line.split()[0])][1]] += 1

    data_yaml = [f"path: {OUT.as_posix()}", "train: images/train", "val: images/val", "test: images/test", "names:"]
    data_yaml += [f"  {i}: {eng}" for i, (_, eng) in enumerate(CLASSES)]
    (OUT / "data.yaml").write_text("\n".join(data_yaml) + "\n", encoding="utf-8")

    session_split = Counter(split_of[s[0]] for s in sessions)
    (OUT / "split.json").write_text(json.dumps({
        "seed": SEED, "session_gap_min": SESSION_GAP_MIN,
        "sessions_per_split": dict(session_split),
        "photos": {s: sorted(n for n in records if split_of[n] == s) for s in SPLITS},
    }, indent=1), encoding="utf-8")

    print(f"hard-linked: {linked} | copied (JPEG without end marker): {copied} | regions skipped: {skipped_regions}")
    print(f"sessions per split: {dict(session_split)}")
    names = ["photos"] + [eng for _, eng in CLASSES]
    print(f"{'':6}" + "".join(f"{n:>14}" for n in names))
    for s in SPLITS:
        print(f"{s:6}" + "".join(f"{stats[s][n]:>14}" for n in names))


if __name__ == "__main__":
    main()
