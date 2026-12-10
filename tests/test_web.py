"""Web demo API: every demo claim runs end to end and only its own files are served."""

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from vericlaim.web.app import DEMOS, app  # noqa: E402

client = TestClient(app)
ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _web_dir(tmp_path, monkeypatch):
    """Uploads and the review queue go to a temporary folder."""
    monkeypatch.setenv("VERICLAIM_WEB_DIR", str(tmp_path / "web"))

# what each demo must show (decision, route)
EXPECTED = {
    "honest-call": ("covered", "automatic"),
    "kit-covered": ("covered", "automatic"),
    "deductible": ("covered", "automatic"),
    "call-zone": ("undetermined", "fraud_review"),
    "call-date": ("undetermined", "fraud_review"),
    "estimate-before": ("undetermined", "fraud_review"),
    "inflated": ("undetermined", "fraud_review"),
    "kit-fraud": ("undetermined", "fraud_review"),
    "mechanical": ("not_covered", "automatic"),
    "outside-period": ("not_covered", "automatic"),
    "unreadable": ("undetermined", "human_review"),
    "missing-file": ("undetermined", "human_review"),
    "not-transcribed": ("covered", "automatic"),
}


def test_every_demo_is_listed_and_checked():
    keys = [d["key"] for d in client.get("/api/demos").json()]
    assert keys == list(DEMOS) and set(keys) == set(EXPECTED)


@pytest.mark.parametrize("key", list(EXPECTED))
def test_demo_runs_with_expected_outcome(key):
    r = client.post(f"/api/demos/{key}/run")
    assert r.status_code == 200
    t = r.json()
    assert (t["decision"]["decision"], t["decision"]["route"]) == EXPECTED[key]
    assert "_paths" not in t  # server paths never reach the page
    ids = {e["id"] for e in t["evidences"]}
    # every evidence the decision cites is shown in the EvidenceStore step
    assert all(c in ids or c in t["clauses"] for c in t["decision"]["citations"])
    assert [s["key"] for s in t["agents"]] == ["form", "document", "image", "audio", "policy"]


def test_unknown_demo_is_404():
    assert client.post("/api/demos/../../etc/run").status_code == 404
    assert client.post("/api/demos/nope/run").status_code == 404


def test_only_files_of_the_run_are_served():
    t = client.post("/api/demos/call-zone/run").json()
    run = t["run_id"]
    svg = client.get(f"/api/runs/{run}/files/0")
    assert svg.status_code == 200 and svg.headers["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'" in svg.headers["content-security-policy"]
    assert client.get(f"/api/runs/{run}/files/99").status_code == 404
    assert client.get(f"/api/runs/{run}/files/-1").status_code == 404
    assert client.get("/api/runs/unknown/files/0").status_code == 404


def test_call_lines_are_marked_used_or_ignored():
    t = client.post("/api/demos/call-zone/run").json()
    call = next(f for f in t["ingest"]["files"] if f["name"].endswith(".vtt"))
    lines = call["preview"]["lines"]
    assert {line["role"] for line in lines} == {"caller", "agent"}
    assert all(line["used"] == (line["role"] == "caller") for line in lines)


def test_unusable_file_is_shown_as_such():
    t = client.post("/api/demos/unreadable/run").json()
    status = {f["name"]: f["status"] for f in t["ingest"]["files"]}
    assert status["devis-ho-16.txt"] != "ok"
    files_check = next(c for c in t["checks"]["list"] if c["key"] == "files")
    assert not files_check["ok"]


def test_page_loads():
    r = client.get("/")
    assert r.status_code == 200 and "VeriClaim" in r.text
    assert client.get("/static/app.js").status_code == 200


# --- screen 1: filing a claim -------------------------------------------------

def _files(*names):
    out = []
    for field, rel in names:
        p = ROOT / rel
        out.append((field, (p.name, p.read_bytes())))
    return out


FORM = {"policy_id": "POL-AUD-001", "incident_date": "2026-11-16", "incident_type": "collision",
        "description": "Portiere avant gauche enfoncee sur un parking.", "amount": "1650"}


def test_filed_claim_is_processed_like_a_demo():
    r = client.post("/api/claims", data=FORM, files=_files(
        ("photos", "data/holdout-dataset/images/left-front-door.svg"),
        ("estimate", "data/audio-demo/estimates/devis-aud-02.txt")))
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["claim_id"].startswith("CLM-WEB-")
    assert (t["decision"]["decision"], t["decision"]["route"]) == ("covered", "automatic")
    assert t["decision"]["amount"] == 1350  # 1650 - 300
    assert t["review_id"] is None


def test_filed_claim_with_contradicting_call_goes_to_the_queue():
    r = client.post("/api/claims", data=FORM, files=_files(
        ("photos", "data/holdout-dataset/images/left-front-door.svg"),
        ("estimate", "data/audio-demo/estimates/devis-aud-02.txt"),
        ("call", "data/audio-demo/calls/appel-aud-02.vtt")))
    t = r.json()
    assert t["decision"]["route"] == "fraud_review" and t["review_id"]
    queue = client.get("/api/review").json()
    assert [q["claim_id"] for q in queue] == [t["claim_id"]]


@pytest.mark.parametrize("field,name", [("photos", "virus.exe"), ("estimate", "devis.html"),
                                        ("call", "appel.txt")])
def test_wrong_file_types_are_refused(field, name):
    r = client.post("/api/claims", data=FORM, files=[(field, (name, b"x"))])
    assert r.status_code == 400


def test_uploaded_names_cannot_escape_the_folder(tmp_path):
    r = client.post("/api/claims", data=FORM, files=[
        ("estimate", ("../../evil.txt", (ROOT / "data/audio-demo/estimates/devis-aud-02.txt").read_bytes()))])
    assert r.status_code == 200
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "web" / "evil.txt").exists()
    assert r.json()["ingest"]["files"][0]["name"] == "evil.txt"


@pytest.mark.parametrize("field,value", [("incident_date", "16/11/2026"), ("incident_type", "meteorite"),
                                         ("amount", "-5")])
def test_invalid_form_values_are_refused(field, value):
    assert client.post("/api/claims", data={**FORM, field: value}).status_code == 400


# --- screen 3: review queue ------------------------------------------------------

def test_review_flow():
    client.post("/api/demos/call-zone/run")
    client.post("/api/demos/call-zone/run")  # running it again does not duplicate it
    client.post("/api/demos/honest-call/run")  # decided automatically: not queued
    items = client.get("/api/review").json()
    assert len(items) == 1 and items[0]["status"] == "pending"
    rid = items[0]["id"]
    assert client.get(f"/api/review/{rid}").json()["decision"]["route"] == "fraud_review"
    assert client.post(f"/api/review/{rid}", json={"action": "approve", "note": ""}).status_code == 400
    assert client.post(f"/api/review/{rid}", json={"action": "pay", "note": "ok ok"}).status_code == 400
    ok = client.post(f"/api/review/{rid}", json={"action": "more_info", "note": "Appeler l'assure."})
    assert ok.status_code == 200
    assert client.post(f"/api/review/{rid}", json={"action": "refuse", "note": "trop tard"}).status_code == 409
    item = client.get("/api/review").json()[0]
    assert (item["status"], item["note"]) == ("more_info", "Appeler l'assure.")
    client.delete("/api/review")
    assert client.get("/api/review").json() == []
