"""Local damage model (YOLO11s-seg trained on VehiDE) and its use by the image agent.

Quality checks run without the model. Tests that need the trained weights are
marked `damage_model` and skip when the weights are not on this machine.
"""
from pathlib import Path

import pytest
from PIL import Image

from vericlaim.agents import image_agent
from vericlaim.vision import damage_model as dm


def _noise(path: Path, size=(640, 480)):
    import random
    random.seed(1)
    img = Image.new("RGB", size)
    img.putdata([(random.randrange(256), random.randrange(256), random.randrange(256))
                 for _ in range(size[0] * size[1])])
    img.save(path)
    return path


def test_truncated_photo_is_unreadable(tmp_path):
    p = tmp_path / "cut.jpg"
    _noise(tmp_path / "full.jpg")
    p.write_bytes((tmp_path / "full.jpg").read_bytes()[:3000])
    a, _ = dm.check_quality(p)
    assert a.status == "unreadable"


def test_blank_and_tiny_photos_are_low_quality(tmp_path):
    Image.new("RGB", (640, 480), (90, 90, 90)).save(tmp_path / "blank.png")
    _noise(tmp_path / "tiny.png", (120, 90))
    assert dm.check_quality(tmp_path / "blank.png")[0].status == "low_quality"
    assert dm.check_quality(tmp_path / "tiny.png")[0].status == "low_quality"
    assert dm.check_quality(_noise(tmp_path / "ok.png"))[0] is None


def test_severity_rules():
    D = dm.Detection
    assert dm.severity([]) == "unknown"          # nothing found proves nothing
    assert dm.severity([D("scratch", 0.8, 1.0, (0, 0, .1, .1))]) == "minor"
    assert dm.severity([D("dent", 0.8, 1.0, (0, 0, .1, .1))]) == "moderate"
    assert dm.severity([D("missing_part", 0.8, 3.0, (0, 0, .1, .1))]) == "severe"
    assert dm.severity([D("scratch", 0.8, 30.0, (0, 0, .5, .5))]) == "severe"


def test_model_off_falls_back_to_not_analyzed(tmp_path, monkeypatch):
    monkeypatch.setenv("VERICLAIM_DAMAGE_MODEL", "off")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert not dm.available()
    ev = image_agent._analyze_raster(_noise(tmp_path / "p.jpg"), "p")
    assert ev.attributes["analysis"] == "unavailable"


needs_weights = pytest.mark.skipif(
    not any(p.exists() for p in dm._CANDIDATES), reason="trained damage model not on this machine")


@pytest.mark.damage_model
@needs_weights
def test_local_model_produces_cited_evidence(tmp_path):
    ev = image_agent._analyze_raster(_noise(tmp_path / "p.jpg"), "p")
    assert ev.attributes["analysis"] == "yolo-vehide"
    assert ev.source_ref == "p.jpg#yolo"
    assert ev.attributes["zone"] == "zone non precisee"   # a photo does not tell the car side
    for d in ev.attributes["detections"]:
        assert d["confidence"] >= dm.CONF and d["type"] in dm.LABELS_FR


@pytest.mark.damage_model
@needs_weights
def test_local_model_reports_bad_photos_instead_of_guessing(tmp_path):
    Image.new("RGB", (640, 480), (0, 0, 0)).save(tmp_path / "black.jpg")
    ev = image_agent._analyze_raster(tmp_path / "black.jpg", "black")
    assert ev.attributes["attachment_status"] == "low_quality"


@pytest.mark.damage_model
@needs_weights
def test_annotate_returns_an_image(tmp_path):
    out = dm.annotate(_noise(tmp_path / "p.jpg"))
    assert out.size[0] > 0 and out.mode == "RGB"


@pytest.mark.damage_model
@needs_weights
def test_web_serves_annotated_photo(tmp_path, monkeypatch):
    monkeypatch.setenv("VERICLAIM_WEB_DIR", str(tmp_path / "web"))
    from fastapi.testclient import TestClient
    from vericlaim.web.app import app
    est = tmp_path / "devis.txt"
    est.write_text("DEVIS\nZone: pare-chocs avant\nMontant total TTC: 900 EUR\nDate du devis: 2026-11-20\n",
                   encoding="utf-8")
    photo = _noise(tmp_path / "photo.jpg")
    with TestClient(app) as c:
        r = c.post("/api/claims", data={
            "policy_id": "POL-SYN-AUTO-001", "incident_date": "2026-11-18", "incident_type": "collision",
            "description": "Choc sur le pare-chocs avant.", "amount": "900"},
            files=[("photos", ("photo.jpg", photo.read_bytes(), "image/jpeg")),
                   ("estimate", ("devis.txt", est.read_bytes(), "text/plain"))])
        assert r.status_code == 200, r.text
        f = next(f for f in r.json()["ingest"]["files"] if f["name"] == "photo.jpg")
        assert f["preview"]["annotated"].endswith("/annotated")
        img = c.get(f["preview"]["annotated"])
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
