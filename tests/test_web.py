"""Web demo API: every demo claim runs end to end and only its own files are served."""

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from vericlaim.web.app import DEMOS, app  # noqa: E402

client = TestClient(app)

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
