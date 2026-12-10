"""VeriClaim web demo: follow a claim from its files to the decision.

Run with ``python -m vericlaim serve`` and open http://127.0.0.1:8000.
All demo claims are synthetic; the page states that it is not a real
insurance decision.
"""

from __future__ import annotations

import mimetypes
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .trace import run_claim

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).resolve().parent / "static"
MAX_RUNS = 200

_SYN = ("data/synthetic-dataset/claims.json", "data/synthetic-dataset/policies.json")
_HO = ("data/holdout-dataset/claims.json", "data/holdout-dataset/policies.json")
_AUD = ("data/audio-demo/claims.json", "data/audio-demo/policies.json")

# key -> (group, title, what to expect, (claims, policies), claim id)
DEMOS: "OrderedDict[str, tuple]" = OrderedDict([
    ("honest-call", ("Sinistres normaux", "Accident honnete, appel coherent",
                     "Couvert, 900 EUR, automatique", _AUD, "CLM-AUD-01")),
    ("kit-covered", ("Sinistres normaux", "Cas du kit : collision couverte",
                     "Couvert, 1 550 EUR, automatique", _SYN, "CLM-SYN-001")),
    ("deductible", ("Sinistres normaux", "Franchise superieure aux reparations",
                    "Couvert, 0 EUR a payer", _HO, "CLM-HO-07")),
    ("call-zone", ("Contradictions et fraude", "Au telephone, l'assure cite l'autre cote",
                   "Revue fraude (C-04)", _AUD, "CLM-AUD-02")),
    ("call-date", ("Contradictions et fraude", "Au telephone, une autre date",
                   "Revue fraude (C-04)", _AUD, "CLM-AUD-03")),
    ("estimate-before", ("Contradictions et fraude", "Devis date d'avant l'accident",
                         "Revue fraude (C-04)", _HO, "CLM-HO-20")),
    ("inflated", ("Contradictions et fraude", "Montant declare gonfle (x4)",
                  "Revue fraude (C-04)", _HO, "CLM-HO-24")),
    ("kit-fraud", ("Contradictions et fraude", "Cas du kit : signaux multiples",
                   "Revue fraude, score eleve", _SYN, "CLM-SYN-003")),
    ("mechanical", ("Refus", "Panne mecanique (exclue)",
                    "Non couvert (C-02)", _HO, "CLM-HO-09")),
    ("outside-period", ("Refus", "Accident hors periode de la police",
                        "Non couvert (C-01)", _HO, "CLM-HO-11")),
    ("unreadable", ("Pieces manquantes ou illisibles", "Devis illisible",
                    "Revue humaine (C-03)", _HO, "CLM-HO-16")),
    ("missing-file", ("Pieces manquantes ou illisibles", "Devis annonce mais absent du dossier",
                      "Revue humaine (C-03)", _HO, "CLM-HO-15")),
    ("not-transcribed", ("Pieces manquantes ou illisibles", "Enregistrement sans transcription",
                         "Couvert : l'enregistrement est ignore, il ne bloque pas",
                         _AUD, "CLM-AUD-04")),
])

app = FastAPI(title="VeriClaim demo", docs_url=None, redoc_url=None)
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


@app.post("/api/demos/{key}/run")
def run_demo(key: str) -> JSONResponse:
    if key not in DEMOS:
        raise HTTPException(404, "demo inconnue")
    _, _, _, (claims, policies), claim_id = DEMOS[key]
    run_id = uuid.uuid4().hex[:12]
    trace = run_claim(str(ROOT / claims), claim_id, str(ROOT / policies), run_id)
    _remember(run_id, trace.pop("_paths"))
    return JSONResponse(trace)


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
