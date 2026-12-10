"""VeriClaim web demo: follow a claim from its files to the decision.

Run with ``python -m vericlaim serve`` and open http://127.0.0.1:8000.
All demo claims are synthetic; the page states that it is not a real
insurance decision.
"""

from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import shutil
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..ingest import AUDIO_EXTS, IMAGE_EXTS, PDF_EXTS, TRANSCRIPT_EXTS
from .review import ACTIONS, ReviewQueue
from .trace import run_claim

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).resolve().parent / "static"
MAX_RUNS = 200
MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_FILES = 10
KEEP_UPLOADS = 50
INCIDENT_TYPES = {"collision", "accident", "mechanical_failure", "theft", "glass_breakage", "vandalism"}
PHOTO_EXTS = IMAGE_EXTS
ESTIMATE_EXTS = {".txt", ".md"} | PDF_EXTS
CALL_EXTS = TRANSCRIPT_EXTS | AUDIO_EXTS


def web_dir() -> Path:
    """Uploads and the review database (git-ignored). Overridable for tests."""
    return Path(os.environ.get("VERICLAIM_WEB_DIR") or ROOT / "results" / "web")


def queue() -> ReviewQueue:
    return ReviewQueue(web_dir() / "review.sqlite3")

_SYN = ("data/synthetic-dataset/claims.json", "data/synthetic-dataset/policies.json")
_HO = ("data/holdout-dataset/claims.json", "data/holdout-dataset/policies.json")
_AUD = ("data/audio-demo/claims.json", "data/audio-demo/policies.json")
_POLICY_FILES = [_SYN[1], _HO[1], "data/holdout-v2/policies.json", _AUD[1]]

# key -> (group, title, what to expect, (claims, policies), claim id)
DEMOS: "OrderedDict[str, tuple]" = OrderedDict([
    ("honest-call", ("Sinistres normaux", "Accident honnête, appel cohérent",
                     "Couvert · 900 € · automatique", _AUD, "CLM-AUD-01")),
    ("kit-covered", ("Sinistres normaux", "Cas du kit : collision couverte",
                     "Couvert · 1 550 € · automatique", _SYN, "CLM-SYN-001")),
    ("deductible", ("Sinistres normaux", "Franchise supérieure aux réparations",
                    "Couvert · 0 € à payer", _HO, "CLM-HO-07")),
    ("call-zone", ("Contradictions et fraude", "Au téléphone, l'assuré cite l'autre côté",
                   "Revue fraude (C-04)", _AUD, "CLM-AUD-02")),
    ("call-date", ("Contradictions et fraude", "Au téléphone, une autre date",
                   "Revue fraude (C-04)", _AUD, "CLM-AUD-03")),
    ("estimate-before", ("Contradictions et fraude", "Devis daté d'avant l'accident",
                         "Revue fraude (C-04)", _HO, "CLM-HO-20")),
    ("inflated", ("Contradictions et fraude", "Montant déclaré gonflé (×4)",
                  "Revue fraude (C-04)", _HO, "CLM-HO-24")),
    ("kit-fraud", ("Contradictions et fraude", "Cas du kit : signaux multiples",
                   "Revue fraude · score élevé", _SYN, "CLM-SYN-003")),
    ("mechanical", ("Refus", "Panne mécanique (exclue)",
                    "Non couvert (C-02)", _HO, "CLM-HO-09")),
    ("outside-period", ("Refus", "Accident hors période de la police",
                        "Non couvert (C-01)", _HO, "CLM-HO-11")),
    ("unreadable", ("Pièces manquantes ou illisibles", "Devis illisible",
                    "Revue humaine (C-03)", _HO, "CLM-HO-16")),
    ("missing-file", ("Pièces manquantes ou illisibles", "Devis annoncé mais absent du dossier",
                      "Revue humaine (C-03)", _HO, "CLM-HO-15")),
    ("not-transcribed", ("Pièces manquantes ou illisibles", "Enregistrement sans transcription",
                         "Couvert : l'enregistrement est ignoré, il ne bloque pas",
                         _AUD, "CLM-AUD-04")),
])

app = FastAPI(title="VeriClaim demo", docs_url=None, redoc_url=None)


@app.on_event("startup")
def _warm_damage_model() -> None:
    """Load the damage model in the background so the first photo is fast."""
    if os.environ.get("VERICLAIM_DAMAGE_MODEL", "").lower() == "off":
        return
    import threading
    from .. import retrieval
    from ..vision import damage_model

    def warm() -> None:
        damage_model.warm_up()
        retrieval.warm_up()   # bge-m3 + reranker: ~30 s, once
    threading.Thread(target=warm, daemon=True).start()
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# run id -> files the page may display for that run (nothing else is served)
_RUNS: "OrderedDict[str, List[str]]" = OrderedDict()


def _remember(run_id: str, paths: List[str]) -> None:
    _RUNS[run_id] = paths
    while len(_RUNS) > MAX_RUNS:
        _RUNS.popitem(last=False)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/demos")
def demos() -> List[Dict[str, str]]:
    return [{"key": k, "group": g, "title": t, "expected": exp, "claim_id": cid}
            for k, (g, t, exp, _, cid) in DEMOS.items()]


def _finish(trace: Dict, title: str) -> JSONResponse:
    """Register the run's files, queue it if a human must look at it."""
    paths = trace.pop("_paths")
    _remember(trace["run_id"], paths)
    trace["review_id"] = queue().enqueue(title, trace, paths)
    return JSONResponse(trace)


@app.post("/api/demos/{key}/run")
def run_demo(key: str) -> JSONResponse:
    if key not in DEMOS:
        raise HTTPException(404, "démo inconnue")
    _, title, _, (claims, policies), claim_id = DEMOS[key]
    run_id = uuid.uuid4().hex[:12]
    trace = run_claim(str(ROOT / claims), claim_id, str(ROOT / policies), run_id)
    return _finish(trace, title)


# --- screen 1: the policyholder files a claim ------------------------------------

def _all_policies() -> List[Dict]:
    seen, out = set(), []
    for f in _POLICY_FILES:
        try:
            for p in json.loads((ROOT / f).read_text(encoding="utf-8")):
                if p.get("policy_id") not in seen:
                    seen.add(p["policy_id"])
                    out.append(p)
        except (OSError, ValueError):
            continue
    return out


@app.get("/api/policies")
def policies() -> List[Dict]:
    return [{"policy_id": p["policy_id"], "coverage": p.get("coverage", []),
             "deductible_eur": p.get("deductible_eur"),
             "effective_from": p.get("effective_from"), "effective_to": p.get("effective_to")}
            for p in _all_policies()]


def _safe_name(name: str, taken: set) -> str:
    stem, ext = os.path.splitext(os.path.basename(name or "fichier"))
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", stem).strip("-")[:60] or "fichier"
    ext = re.sub(r"[^A-Za-z0-9.]", "", ext.lower())[:8]
    candidate, n = f"{stem}{ext}", 2
    while candidate.lower() in taken:
        candidate, n = f"{stem}-{n}{ext}", n + 1
    taken.add(candidate.lower())
    return candidate


async def _save(upload: UploadFile, folder: Path, allowed: set, taken: set) -> str:
    ext = os.path.splitext(upload.filename or "")[1].lower()
    if ext not in allowed:
        raise HTTPException(400, f"Format non accepté : {upload.filename} (attendu : {', '.join(sorted(allowed))})")
    name = _safe_name(upload.filename, taken)
    size = 0
    with open(folder / name, "wb") as out:
        while chunk := await upload.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                raise HTTPException(413, f"Fichier trop volumineux : {upload.filename} (max 15 Mo)")
            out.write(chunk)
    return name


def _prune_uploads(root: Path) -> None:
    runs = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for old in runs[:-KEEP_UPLOADS]:
        shutil.rmtree(old, ignore_errors=True)


@app.post("/api/claims")
async def submit_claim(
    policy_id: str = Form(...),
    incident_date: str = Form(...),
    incident_type: str = Form(...),
    description: str = Form(""),
    amount: Optional[float] = Form(None),
    photos: List[UploadFile] = File(default=[]),
    estimate: Optional[UploadFile] = File(default=None),
    call: Optional[UploadFile] = File(default=None),
) -> JSONResponse:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", incident_date):
        raise HTTPException(400, "Date de l'incident invalide (AAAA-MM-JJ).")
    if incident_type not in INCIDENT_TYPES:
        raise HTTPException(400, "Type de sinistre inconnu.")
    if amount is not None and not 0 <= amount <= 1_000_000:
        raise HTTPException(400, "Montant invalide.")
    photos = [p for p in photos if p and p.filename]
    estimate = estimate if estimate and estimate.filename else None
    call = call if call and call.filename else None
    if len(photos) + bool(estimate) + bool(call) > MAX_FILES:
        raise HTTPException(400, f"{MAX_FILES} fichiers au maximum.")

    run_id = uuid.uuid4().hex[:12]
    uploads = web_dir() / "uploads"
    folder = uploads / run_id
    folder.mkdir(parents=True, exist_ok=True)
    try:
        taken: set = {"claim.json", "policies.json"}
        attachments = []
        for p in photos:
            attachments.append({"type": "image", "path": await _save(p, folder, PHOTO_EXTS, taken)})
        if estimate:
            name = await _save(estimate, folder, ESTIMATE_EXTS, taken)
            attachments.append({"type": "pdf" if name.endswith(".pdf") else "document", "path": name})
        if call:
            attachments.append({"type": "audio", "path": await _save(call, folder, CALL_EXTS, taken)})
    except HTTPException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    claim = {
        "claim_id": f"CLM-WEB-{run_id[:6].upper()}",
        "policy_id": policy_id.strip()[:40],
        "declared_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "incident": {"date": incident_date, "type": incident_type,
                     "description": description.strip()[:2000]},
        "estimated_amount_eur": amount,
        "attachments": attachments,
        "reported_by": "policyholder",
    }
    (folder / "claim.json").write_text(json.dumps(claim, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "policies.json").write_text(json.dumps(_all_policies(), indent=2), encoding="utf-8")
    _prune_uploads(uploads)
    trace = run_claim(str(folder), None, str(folder / "policies.json"), run_id)
    return _finish(trace, "Déclaration en ligne")


# --- screen 3: the claims handler reviews what the system did not decide ----------

class ReviewAction(BaseModel):
    action: str
    note: str


@app.get("/api/review")
def review_list() -> List[Dict]:
    return queue().list()


@app.get("/api/review/{review_id}")
def review_open(review_id: int) -> JSONResponse:
    item = queue().get(review_id)
    if not item:
        raise HTTPException(404, "dossier inconnu")
    trace = item["trace"]
    _remember(trace["run_id"], item["paths"])
    trace["review_id"] = review_id
    trace["title"] = item["title"]
    return JSONResponse(trace)


@app.post("/api/review/{review_id}")
def review_decide(review_id: int, body: ReviewAction) -> Dict:
    if body.action not in ACTIONS:
        raise HTTPException(400, "action inconnue")
    note = body.note.strip()
    if len(note) < 3:
        raise HTTPException(400, "Un motif est obligatoire.")
    if not queue().decide(review_id, body.action, note[:1000]):
        raise HTTPException(409, "Dossier inconnu ou déjà traité.")
    return {"ok": True}


@app.delete("/api/review")
def review_clear() -> Dict:
    queue().clear()
    return {"ok": True}


_ANNOTATED: "OrderedDict[tuple, bytes]" = OrderedDict()


@app.get("/api/runs/{run_id}/files/{index}/annotated")
def run_file_annotated(run_id: str, index: int) -> Response:
    """The photo with the damage outlines drawn by the local model."""
    from ..vision import damage_model
    paths = _RUNS.get(run_id)
    if paths is None or not 0 <= index < len(paths):
        raise HTTPException(404, "fichier inconnu")
    path = Path(paths[index])
    if not path.is_file() or path.suffix.lower() == ".svg":
        raise HTTPException(404, "fichier absent")
    key = (run_id, index)
    if key not in _ANNOTATED:
        if not damage_model.available():
            raise HTTPException(404, "modèle de dommages indisponible")
        buf = io.BytesIO()
        damage_model.annotate(path).save(buf, format="JPEG", quality=88)
        _ANNOTATED[key] = buf.getvalue()
        while len(_ANNOTATED) > 40:
            _ANNOTATED.popitem(last=False)
    return Response(_ANNOTATED[key], media_type="image/jpeg",
                    headers={"Content-Security-Policy": "default-src 'none'", "X-Content-Type-Options": "nosniff"})


@app.get("/api/runs/{run_id}/files/{index}")
def run_file(run_id: str, index: int) -> FileResponse:
    paths = _RUNS.get(run_id)
    if paths is None or not 0 <= index < len(paths):
        raise HTTPException(404, "fichier inconnu")
    path = Path(paths[index])
    if not path.is_file():
        raise HTTPException(404, "fichier absent")
    media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if path.suffix.lower() == ".svg":
        media = "image/svg+xml"
    # files come from claims: never let one run script in the page's origin
    headers = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:",
               "X-Content-Type-Options": "nosniff"}
    return FileResponse(path, media_type=media, headers=headers)
