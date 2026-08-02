"""The packaged frontend must be reachable — this is what broke 0.2.1 on PyPI."""

import pytest
from fastapi.testclient import TestClient

from backend.config import FRONTEND_DIR, OUTPUT_DIR
from backend.main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_frontend_ships_inside_the_package():
    assert (FRONTEND_DIR / "index.html").is_file()
    assert (FRONTEND_DIR / "js" / "lang.js").is_file()
    assert (FRONTEND_DIR / "css" / "style.css").is_file()


def test_index_is_served_at_root(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "sahaf" in resp.text.lower()


def test_static_assets_are_served(client):
    assert client.get("/js/lang.js").status_code == 200
    assert client.get("/css/style.css").status_code == 200


def test_data_dir_is_not_inside_the_package():
    assert FRONTEND_DIR.parent not in OUTPUT_DIR.parents


def test_missing_image_is_not_a_traversal(client):
    resp = client.get("/api/images/nope/missing.png")
    assert resp.status_code == 404
