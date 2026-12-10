import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


import pytest


@pytest.fixture(autouse=True)
def _no_local_damage_model(monkeypatch, request):
    """Keep tests fast and deterministic: the local damage model is off unless a
    test is marked `damage_model` (those skip when the weights are missing)."""
    if request.node.get_closest_marker("damage_model") is None:
        monkeypatch.setenv("VERICLAIM_DAMAGE_MODEL", "off")
    # clause search: BM25 only unless a test is marked `retrieval_models`
    if request.node.get_closest_marker("retrieval_models") is None:
        monkeypatch.setenv("VERICLAIM_RETRIEVAL", "bm25")


def pytest_configure(config):
    config.addinivalue_line("markers", "damage_model: test uses the trained YOLO damage model")
    config.addinivalue_line("markers", "retrieval_models: test uses the bge-m3 and bge-reranker models")
