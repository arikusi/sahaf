"""Upload endpoint: filename sanitation, size limits, extension checks."""

import pytest
from fastapi.testclient import TestClient

from backend import api
from backend.config import UPLOAD_DIR
from backend.main import app


@pytest.fixture
def client():
    return TestClient(app)


def _upload(client, filename, content=b"%PDF-1.4 fake", ctype="application/pdf"):
    return client.post("/api/upload", files={"file": (filename, content, ctype)})


def test_upload_accepts_a_plain_name(client):
    resp = _upload(client, "kitap.pdf")
    assert resp.status_code == 200

    body = resp.json()
    assert body["filename"] == "kitap.pdf"
    assert (UPLOAD_DIR / body["task_id"] / "kitap.pdf").is_file()


def test_upload_strips_directory_components(client):
    resp = _upload(client, "../../escaped.pdf")
    assert resp.status_code == 200

    body = resp.json()
    assert body["filename"] == "escaped.pdf"
    assert (UPLOAD_DIR / body["task_id"] / "escaped.pdf").is_file()
    assert not (UPLOAD_DIR / "escaped.pdf").exists()
    assert not (UPLOAD_DIR.parent / "escaped.pdf").exists()


def test_upload_strips_windows_directory_components(client):
    resp = _upload(client, r"..\..\escaped_win.pdf")
    assert resp.status_code == 200

    body = resp.json()
    assert body["filename"] == "escaped_win.pdf"
    assert not (UPLOAD_DIR / "escaped_win.pdf").exists()


def test_upload_rejects_a_name_with_no_bare_part(client):
    assert _upload(client, "../").status_code == 400
    assert _upload(client, "..").status_code == 400


def test_upload_rejects_unknown_extension(client):
    resp = _upload(client, "notes.txt", b"hello", "text/plain")
    assert resp.status_code == 400
    assert ".txt" in resp.json()["detail"]


def test_upload_rejects_oversize_and_cleans_up(client, monkeypatch):
    monkeypatch.setattr(api, "MAX_FILE_SIZE_MB", 0.001)  # ~1 KB ceiling

    before = set(UPLOAD_DIR.iterdir())
    resp = _upload(client, "big.pdf", b"x" * 50_000)

    assert resp.status_code == 400
    assert "çok büyük" in resp.json()["detail"]
    # The half-written file and its task directory must not survive the refusal
    assert set(UPLOAD_DIR.iterdir()) == before
